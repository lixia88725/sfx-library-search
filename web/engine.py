"""Local index, ranking, media lookup and shared HTTP helpers."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sqlite3
import sys
import uuid
from contextlib import closing
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from threading import Lock

import folder_browser as fb
import numpy as np
import open_clip
import torch
from config import cfg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from portable_index import MODEL, snapshot

STORE = Path(cfg["store"])
STORE.mkdir(parents=True, exist_ok=True, mode=0o700)
lock = Lock()
torch.set_num_threads(min(os.cpu_count() or 1, 4))


def db():
    return sqlite3.connect(STORE / "lists.db", timeout=10)


with closing(db()) as c, c:
    c.executescript(
        "create table if not exists lists(id text primary key,data text);create table if not exists clips(id text primary key,rel text,pos int,n int,sr int);"
    )

with np.load(cfg["index_path"], allow_pickle=False) as z:
    if str(z["model"]) != MODEL:
        raise ValueError("Index model differs from the supported CLAP2-S model")
    rows = json.loads(str(z["rows"]))
    V = z["vectors"]
    if not rows or V.shape != (len(rows), 512):
        raise ValueError("Index rows/vectors mismatch")
local = snapshot(Path(cfg["model_cache"]))
model, _ = open_clip.create_model_from_pretrained(local)
model.eval()
tok = open_clip.get_tokenizer(local)
# Only collapse exact audio copies after the existing file-level ranking.
import audio_fingerprints

audio_groups = audio_fingerprints.load(cfg, rows)


def _result_key(path):
    return audio_groups.get(path, path)


def _rank_files(scores, limit=64):
    # Include ties at the cutoff before stable sorting, so original window
    # order resolves equal scores just as in an exhaustive sort.
    loss = -scores
    size = min(256, len(loss))
    while size:
        if size == len(loss):
            order = np.argsort(loss, kind="stable")
        else:
            bound = np.partition(loss, size - 1)[size - 1]
            idx = np.flatnonzero(loss <= bound)
            order = idx[np.argsort(loss[idx], kind="stable")]
        found = {}
        for i in order:
            path = rows[i][0]
            found.setdefault(path, i)
            if len(found) == limit:
                break
        if len(found) == limit or size == len(loss):
            return list(found.items())
        size = min(2 * size, len(loss))
    return []


def _rank_variants(scores, limit):
    # Reciprocal rank fusion at file level. Keep the clip from the best rank.
    from itertools import zip_longest

    routes = [_rank_files(column, limit) for column in scores.T]
    totals = {}
    best = {}
    for rank, group in enumerate(zip_longest(*routes), 1):
        for hit in group:
            if hit is None:
                continue
            key, i = hit
            best.setdefault(key, i)
            totals[key] = totals.get(key, 0.0) + 1 / (60 + rank)
    return [best[key] for key in sorted(totals, key=totals.get, reverse=True)]


def _fuse_variants(scores):
    # Only widen the pool if copies exhaust all 64 candidates on each route.
    limit = 64
    kept = {}
    while True:
        ranked = _rank_variants(scores, limit)
        for i in ranked:
            kept.setdefault(_result_key(rows[i][0]), i)
            if len(kept) == 8:
                return list(kept.values())
        if len(ranked) < limit or limit >= len(scores):
            return list(kept.values())
        limit *= 2


class TranslationUnavailable(Exception):
    pass


def search(q, dirs=None, persist=True, *, variants=None):
    if dirs is None:
        if re.search("[\u3400-\u9fff]", q):
            from translate_query import translate

            try:
                dirs = [translate(q)]
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                raise TranslationUnavailable from None
        else:
            dirs = [q]
    if not dirs or any(not x.strip() or re.search("[\u3400-\u9fff]", x) for x in dirs):
        raise ValueError("查询翻译未完成，请试英文描述。")
    texts = dirs + variants if variants else dirs
    with lock, torch.inference_mode():
        scores = V @ model.encode_text(tok(texts), normalize=True).numpy().T
    if variants:
        ranked = [_fuse_variants(scores)]
    else:
        ranked = [np.argsort(-scores[:, j], kind="stable") for j in range(len(dirs))]
    used = set()
    result = []
    rec = []
    for rr in zip(*ranked):
        for i in rr:
            k, pos, n, sr = rows[i]
            key = _result_key(k)
            if key in used:
                continue
            used.add(key)
            cid = hashlib.sha256(
                json.dumps(rows[i], ensure_ascii=False).encode()
            ).hexdigest()[:32]
            result.append(
                dict(id=cid, name=Path(k).name, start=pos / sr, end=(pos + n) / sr)
            )
            rec.append((cid, k, pos, n, sr))
            if len(result) == 8:
                break
        if len(result) == 8:
            break
    lid = uuid.uuid4().hex
    obj = dict(id=lid, query=q, items=result)
    with db() as c:
        c.executemany("insert or ignore into clips values(?,?,?,?,?)", rec)
        if persist:
            c.execute(
                "insert into lists values(?,?)",
                (lid, json.dumps(obj, ensure_ascii=False)),
            )
    return obj


def source(rel):
    return fb.resolve_local_file(cfg, rel)


class H(BaseHTTPRequestHandler):
    def sendb(self, b, t="application/json; charset=utf-8", status=200):
        if not isinstance(b, bytes):
            b = json.dumps(b, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", t)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        if self.path != "/api/improve":
            return self.send_error(404)
        if self.headers.get_content_type() != "application/json":
            return self.send_error(415)
        try:
            n = int(self.headers.get("Content-Length", 0))
            if not 0 < n <= 30000:
                return self.send_error(413)
            data = json.loads(self.rfile.read(n))
            if not isinstance(data, dict):
                return self.send_error(400)
            return self.sendb(self.improve_query(data))
        except ValueError as e:
            return self.sendb(
                {
                    "error": str(e)
                    if not isinstance(e, json.JSONDecodeError)
                    else "数据格式错误"
                },
                status=400,
            )
        except Exception:
            return self.sendb({"error": "请求未完成，普通搜索仍可用。"}, status=503)

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/api/bundle":
            import tempfile
            import unicodedata
            import zipfile
            from urllib.parse import parse_qs, urlsplit

            ids = parse_qs(urlsplit(self.path).query).get("id", [])
            if (
                not 2 <= len(ids) <= 8
                or len(set(ids)) != len(ids)
                or not all(re.fullmatch("[0-9a-f]{32}", i) for i in ids)
            ):
                return self.send_error(400)
            try:
                with db() as c:
                    rows0 = [
                        c.execute("select rel from clips where id=?", (i,)).fetchone()
                        for i in ids
                    ]
                if not all(rows0):
                    return self.send_error(404)
                names = [Path(r[0]).name for r in rows0]
                keys = [unicodedata.normalize("NFC", n).casefold() for n in names]
                with tempfile.TemporaryFile(dir=STORE) as tmp:
                    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as z:
                        for i, (r, n, key) in enumerate(zip(rows0, names, keys), 1):
                            z.write(
                                source(r[0]),
                                (f"{i:02d}/" if keys.count(key) > 1 else "") + n,
                            )
                    length = tmp.tell()
                    tmp.seek(0)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(length))
                    self.send_header(
                        "Content-Disposition",
                        'attachment; filename="Sound Library.zip"',
                    )
                    self.end_headers()
                    if self.command != "HEAD":
                        shutil.copyfileobj(tmp, self.wfile)
                return
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:
                print("bundle error:", repr(e), flush=True)
                return self.send_error(503)

        if path == "/health":
            return self.sendb({"windows": len(rows), "ready": True})
        return self.send_error(404)
