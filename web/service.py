import ipaddress
import json
import os
import re
import sys
import threading
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

p = Path(__file__).resolve().parent

os.environ["HF_HUB_OFFLINE"] = "1"
sys.path.insert(0, str(p))
from config import cfg, network

import engine as svc
import folder_browser as fb
import material_basket as mb
import workstation_lists as wl
from audition import Audition, MediaFile, MediaMissing, MediaUnavailable
import query_ai

wl.init(svc.db)


def read_deepseek_key():
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise ValueError("未配置 DeepSeek，请按原文搜索。")
    return key


agent_available = bool(os.environ.get("DEEPSEEK_API_KEY", "").strip())
page = (
    (p / "index.html")
    .read_bytes()
    .replace(b"__AGENT_AVAILABLE__", b"yes" if agent_available else b"no")
)
gate = threading.BoundedSemaphore(2)
SOURCE_ROOT = Path(svc.cfg["source_root"])
SSE_HEARTBEAT_SEC = float(os.environ.get("SFX_SSE_HEARTBEAT", "20"))
SSE_MAX_CLIENTS = int(os.environ.get("SFX_SSE_MAX_CLIENTS", "128"))


def lookup_clip(key):
    with svc.db() as c:
        return c.execute("select rel,pos,n,sr from clips where id=?", (key,)).fetchone()


audition = Audition(svc.STORE, svc.cfg["ffmpeg"], lookup_clip, svc.source, svc.source)


class ListsHub:
    def __init__(self, max_clients=128):
        self._cond = threading.Condition()
        self._boot = uuid.uuid4().hex[:8]
        self._seq = 0
        self._last = {"seq": 0, "ver": f"{self._boot}:0", "action": "init", "id": ""}
        self._clients = 0
        self._max_clients = max_clients

    def token(self):
        with self._cond:
            return self._last["ver"]

    def snapshot(self):
        with self._cond:
            return dict(self._last)

    def notify(self, action, list_id=""):
        with self._cond:
            self._seq += 1
            self._last = {
                "seq": self._seq,
                "ver": f"{self._boot}:{self._seq}",
                "action": action,
                "id": list_id,
            }
            self._cond.notify_all()
            return self._last["ver"]

    def acquire(self):
        with self._cond:
            if self._clients >= self._max_clients:
                return False
            self._clients += 1
            return True

    def release(self):
        with self._cond:
            self._clients = max(0, self._clients - 1)

    def wait_next(self, seen_seq, timeout=20.0):
        with self._cond:
            if self._seq == seen_seq:
                self._cond.wait(timeout=timeout)
            return dict(self._last)


lists_hub = ListsHub(SSE_MAX_CLIENTS)


class H(svc.H):
    @property
    def authority(self):
        return "%s:%d" % self.server.server_address

    @property
    def origin(self):
        return f"http://{self.authority}"

    def guard(self):
        return (
            ipaddress.ip_address(self.client_address[0]) in network
            and self.headers.get("Host") == self.authority
            and self.headers.get("Origin", self.origin) == self.origin
        )

    def skill(self, file):
        text = (
            (p.parent / file)
            .read_text(encoding="utf-8")
            .replace("http://127.0.0.1:18763", self.origin)
        )
        return self.sendb(text.encode(), "text/markdown; charset=utf-8")

    def improve_query(self, data):
        if set(data) - {"query", "prompt"}:
            raise ValueError("改写请求包含无效字段。")
        return query_ai.improve_with_prompt(
            data, data.get("prompt", query_ai.DEFAULT), read_deepseek_key
        )

    def _write_sse(self, snap, retry_ms=None):
        payload = json.dumps(
            {"ver": snap["ver"], "action": snap["action"], "id": snap["id"]},
            ensure_ascii=False,
        )
        lines = []
        if retry_ms is not None:
            lines.append(f"retry: {retry_ms}")
        lines.append(f"id: {snap['ver']}")
        lines.append("event: lists")
        lines.append(f"data: {payload}")
        self.wfile.write(("\n".join(lines) + "\n\n").encode("utf-8"))
        self.wfile.flush()

    def _serve_events(self):
        if self.command == "HEAD":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            return
        if not lists_hub.acquire():
            return self.sendb({"error": "实时连接已满，请稍后重试。"}, status=503)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True
            snap = lists_hub.snapshot()
            self._write_sse(snap, retry_ms=3000)
            seen = snap["seq"]
            while not getattr(self.server, "stopping", False):
                nxt = lists_hub.wait_next(seen, timeout=SSE_HEARTBEAT_SEC)
                if getattr(self.server, "stopping", False):
                    break
                if nxt["seq"] != seen:
                    self._write_sse(nxt)
                    seen = nxt["seq"]
                else:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return
        finally:
            lists_hub.release()

    def _send_media_file(self, media):
        with media.path.open("rb") as f:
            size = os.fstat(f.fileno()).st_size
            start, end = 0, size - 1
            r = self.headers.get("Range")
            if r:
                mm = re.fullmatch(r"bytes=(\d*)-(\d*)", r)
                if not mm or not any(mm.groups()):
                    return self.send_error(416)
                a, b = mm.groups()
                start = int(a) if a else max(0, size - int(b))
                end = min(size - 1, int(b)) if a and b else size - 1
                if not 0 <= start <= end < size:
                    return self.send_error(416)
            self.send_response(206 if r else 200)
            self.send_header("Content-Type", media.content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if r:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if media.attachment_name is not None:
                self.send_header(
                    "Content-Disposition",
                    "attachment; filename*=UTF-8''"
                    + quote(media.attachment_name, safe=""),
                )
            self.end_headers()
            if self.command == "HEAD":
                return
            f.seek(start)
            remaining = end - start + 1
            while remaining:
                chunk = f.read(min(262144, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def do_GET(self):
        if not self.guard():
            return self.send_error(403)
        parts = urlsplit(self.path)
        path = parts.path
        if path == "/api/rewrite-prompt":
            return self.sendb({"defaultPrompt": query_ai.DEFAULT})
        if path == "/api/ai-settings":
            return self.sendb({"error": "接口已关闭。"}, status=404)
        if path == "/agent/install/SKILL.md":
            return self.skill("SKILL.md")
        if path == "/agent/SKILL.md":
            return self.skill("references/agent.md")
        if path == "/" or re.fullmatch(r"/s/[0-9a-f]{32}", path):
            return self.sendb(page, "text/html; charset=utf-8")
        if path in ("/api/recent", "/api/workstation"):
            ver = lists_hub.token()
            data = wl.snapshot(svc.db, self.client_address[0], parts.query == "full=1")
            if path == "/api/recent":
                data = data["mine"]
            b = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Lists-Version", ver)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(b)
            return
        if path == "/api/events":
            return self._serve_events()
        if path == "/api/basket":
            return self.sendb(mb.get_basket(svc.db, self.client_address[0]))
        m_bsnap = re.fullmatch(r"/api/basket/([0-9a-f]{32})", path)
        if m_bsnap:
            snap = mb.get_snapshot(svc.db, m_bsnap.group(1))
            return self.sendb(snap) if snap else self.send_error(404)
        if path == "/api/folder/browse":
            raw_dir = (parse_qs(parts.query).get("path") or [""])[0]
            try:
                return self.sendb(fb.browse_dir(SOURCE_ROOT, raw_dir))
            except ValueError as e:
                return self.sendb({"error": str(e)}, status=400)
            except FileNotFoundError:
                return self.sendb({"error": "目录不存在或已移动。"}, status=404)
            except Exception as e:
                print("folder browse error:", repr(e), flush=True)
                return self.sendb({"error": "暂时无法读取目录。"}, status=503)
        m_list = re.fullmatch(r"/api/list/([0-9a-f]{32})", path)
        if m_list:
            k = m_list.group(1)
            with svc.db() as c:
                row = c.execute("select data from lists where id=?", (k,)).fetchone()
            if not row:
                return self.send_error(404)
            return self.sendb(fb.enrich_list_obj(svc.db, json.loads(row[0])))
        try:
            media = audition.get(path)
            if isinstance(media, MediaFile):
                return self._send_media_file(media)
            if media is not None:
                return self.sendb(media)
        except (BrokenPipeError, ConnectionResetError):
            return
        except MediaMissing:
            return self.send_error(404)
        except MediaUnavailable as e:
            print("media error:", repr(e.__cause__), flush=True)
            return self.sendb({"error": str(e)}, status=503)
        except OSError as e:
            print("media delivery error:", repr(e), flush=True)
            return self.sendb(
                {"error": "素材暂不可读，请检查素材目录和读取权限"}, status=503
            )
        return super().do_GET()

    def do_POST(self):
        if not self.guard() or self.headers.get("Origin") != self.origin:
            return self.send_error(403)
        if self.path == "/api/ai-settings":
            return self.sendb({"error": "接口已关闭。"}, status=404)
        if self.path == "/api/workstation":
            try:
                n = int(self.headers.get("Content-Length", 0))
                if not 0 < n <= 4096:
                    return self.send_error(413)
                data = json.loads(self.rfile.read(n))
                if not isinstance(data, dict):
                    return self.send_error(400)
                if wl.change(svc.db, self.client_address[0], data):
                    lists_hub.notify("refresh")
                return self.sendb({"ok": True})
            except ValueError as e:
                return self.sendb({"error": str(e)}, status=400)
            except Exception as e:
                print("workstation error:", type(e).__name__, flush=True)
                return self.sendb({"error": "清单更新失败，请重试。"}, status=503)
        if self.path in (
            "/api/basket/add",
            "/api/basket/remove",
            "/api/basket/clear",
            "/api/basket/snapshot",
        ):
            try:
                n = int(self.headers.get("Content-Length", 0))
                if n > 32000:
                    return self.send_error(413)
                obj = json.loads(self.rfile.read(n)) if n > 0 else {}
                if not isinstance(obj, dict):
                    return self.send_error(400)
                owner = self.client_address[0]
                if self.path == "/api/basket/add":
                    return self.sendb(
                        mb.add_clips(
                            svc.db, owner, obj.get("ids"), obj.get("query", "")
                        )
                    )
                if self.path == "/api/basket/remove":
                    return self.sendb(
                        mb.remove_clips(svc.db, owner, obj.get("ids"), obj.get("rels"))
                    )
                if self.path == "/api/basket/clear":
                    return self.sendb(mb.clear_basket(svc.db, owner))
                return self.sendb(mb.create_snapshot(svc.db, owner))
            except ValueError as e:
                return self.sendb(
                    {
                        "error": str(e)
                        if not isinstance(e, json.JSONDecodeError)
                        else "数据格式错误"
                    },
                    status=400,
                )
            except Exception as e:
                print("basket error:", repr(e), flush=True)
                return self.sendb({"error": "素材栏操作失败，请重试。"}, status=503)
        if self.path == "/api/folder/open":
            try:
                n = int(self.headers.get("Content-Length", 0))
                if not 0 < n <= 16000:
                    return self.send_error(413)
                obj = json.loads(self.rfile.read(n))
                if not isinstance(obj, dict):
                    return self.send_error(400)
                raw_dir = obj.get("path", "")
                focus = obj.get("focus", "")
                if not isinstance(raw_dir, str) or not isinstance(focus, str):
                    raise ValueError("目录参数格式错误。")
                res = fb.open_folder_list(
                    svc.db, SOURCE_ROOT, raw_dir, focus, persist=False
                )
                wl.save(svc.db, self.client_address[0], res)
                lists_hub.notify("folder", res.get("id", ""))
                return self.sendb(res)
            except ValueError as e:
                return self.sendb(
                    {
                        "error": str(e)
                        if not isinstance(e, json.JSONDecodeError)
                        else "数据格式错误"
                    },
                    status=400,
                )
            except FileNotFoundError:
                return self.sendb({"error": "目录不存在或已移动。"}, status=404)
            except Exception as e:
                print("folder open error:", repr(e), flush=True)
                return self.sendb({"error": "无法打开此目录，请稍后重试。"}, status=503)
        if not gate.acquire(False):
            return self.send_error(429)
        try:
            if self.path == "/api/search":
                try:
                    n = int(self.headers.get("Content-Length", 0))
                    if not 0 < n < 8000:
                        return self.send_error(413)
                    obj = json.loads(self.rfile.read(n))
                    q = obj["query"]
                    if not isinstance(q, str) or not 0 < len(q.strip()) <= 500:
                        raise ValueError
                    dirs = obj.get("directions")
                    if dirs is not None and not (
                        isinstance(dirs, list)
                        and 0 < len(dirs) <= 4
                        and all(isinstance(x, str) and 0 < len(x) <= 500 for x in dirs)
                    ):
                        raise ValueError
                    # Keep standalone Agent directions and saved list identity unchanged.
                    variants = obj.get("variants", [])
                    if not isinstance(variants, list) or len(variants) > 2:
                        raise ValueError("invalid variants")
                    if variants:
                        if (
                            not dirs
                            or len(dirs) != 1
                            or not all(query_ai.english(v) for v in dirs + variants)
                        ):
                            raise ValueError("variants require one English direction")
                        variants = query_ai.unique_variants(dirs[0], variants)
                    res = svc.search(q.strip(), dirs, persist=False, variants=variants)
                    wl.save(svc.db, self.client_address[0], res, dirs)
                    lists_hub.notify("search", res.get("id", ""))
                    return self.sendb(fb.enrich_list_obj(svc.db, res))
                except svc.TranslationUnavailable:
                    return self.sendb(
                        {
                            "error": "本地中译英不可用，请输入英文描述或配置中文翻译模型。"
                        },
                        status=503,
                    )
                except (ValueError, KeyError, TypeError):
                    return self.sendb(
                        {"error": "请填写有效的声音描述，或换一句再试。"}, status=400
                    )
                except Exception as e:
                    print("search error:", repr(e), flush=True)
                    return self.sendb(
                        {"error": "检索暂不可用，请稍后重试。"}, status=503
                    )
            return super().do_POST()
        finally:
            gate.release()

    def do_DELETE(self):
        if not self.guard() or self.headers.get("Origin") != self.origin:
            return self.send_error(403)
        if self.path == "/api/basket":
            return self.sendb(mb.clear_basket(svc.db, self.client_address[0]))
        m = re.fullmatch(r"/api/list/([0-9a-f]{32})", self.path)
        if not m:
            return self.send_error(404)
        # Old browser tabs must not invalidate shared URLs.
        if wl.change(
            svc.db, self.client_address[0], {"action": "remove", "id": m.group(1)}
        ):
            lists_hub.notify("refresh")
        self.sendb({"ok": True})


if __name__ == "__main__":
    with ThreadingHTTPServer((cfg["host"], cfg["port"]), H) as server:
        print(
            "Sound Library ready at http://%s:%d/" % server.server_address, flush=True
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.stopping = True
