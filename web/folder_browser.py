"""Directory browsing, folder-backed lists, and local path resolution."""

import hashlib
import json
import os
import re
import uuid
from pathlib import Path

AUDIO_EXTS = {
    ".wav",
    ".mp3",
    ".wma",
    ".aif",
    ".aiff",
    ".flac",
    ".ogg",
    ".m4a",
    ".aac",
    ".opus",
}
SKIP_NAMES = {
    "$recycle.bin",
    "system volume information",
    "@eadir",
    "__macosx",
    ".ds_store",
    "thumbs.db",
    "desktop.ini",
}


def _nat_key(name: str):
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", name)]


def _should_skip(name: str) -> bool:
    if not name or name.startswith("."):
        return True
    return name.casefold() in SKIP_NAMES


def normalize_rel(raw: str) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("路径格式无效。")
    if "\x00" in raw or ":" in raw:
        raise ValueError("路径包含非法字符。")
    s = raw.replace("\\", "/").strip().strip("/")
    if not s or s == ".":
        return ""
    parts = [p for p in s.split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise ValueError("路径不能包含上级目录引用。")
    return "/".join(parts)


def folder_of_rel(rel: str) -> str:
    norm = normalize_rel(rel)
    if "/" not in norm:
        return ""
    return norm.rsplit("/", 1)[0]


def clip_id_for_full(rel_posix: str) -> str:
    return hashlib.sha256(
        json.dumps(["full", rel_posix], ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:32]


def _resolve_under_root(source_root: Path, rel_posix: str) -> Path:
    root = Path(source_root).resolve()
    target = (root / rel_posix).resolve() if rel_posix else root
    if not target.is_relative_to(root):
        raise ValueError("路径超出素材库范围。")
    return target


def resolve_local_file(cfg: dict, rel: str) -> Path:
    norm = normalize_rel(rel)
    if not norm:
        raise ValueError("缺少文件路径。")
    target = _resolve_under_root(Path(cfg["source_root"]), norm)
    if not target.is_file():
        raise FileNotFoundError(norm)
    return target


def browse_dir(source_root: Path, raw_path: str = "") -> dict:
    rel = normalize_rel(raw_path)
    target = _resolve_under_root(source_root, rel)
    if not target.exists() or not target.is_dir():
        raise FileNotFoundError(rel or "/")

    dirs = []
    files = []
    with os.scandir(target) as it:
        for entry in it:
            name = entry.name
            if _should_skip(name):
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = not is_dir and entry.is_file(follow_symlinks=False)
            except OSError:
                continue
            child_rel = f"{rel}/{name}" if rel else name
            if is_dir:
                dirs.append({"name": name, "path": child_rel})
            elif is_file:
                ext = Path(name).suffix.lower()
                if ext in AUDIO_EXTS:
                    try:
                        size = entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        size = 0
                    if size <= 0:
                        continue
                    files.append(
                        {
                            "id": clip_id_for_full(child_rel),
                            "name": name,
                            "rel": child_rel,
                            "size": size,
                        }
                    )

    dirs.sort(key=lambda d: _nat_key(d["name"]))
    files.sort(key=lambda f: _nat_key(f["name"]))

    segs = rel.split("/") if rel else []
    parts = [
        {"name": seg, "path": "/".join(segs[: i + 1])} for i, seg in enumerate(segs)
    ]
    return {
        "path": rel,
        "parts": parts,
        "dirs": dirs,
        "files": files,
        "totalDirs": len(dirs),
        "totalFiles": len(files),
    }


def _folder_display_title(rel: str) -> str:
    if not rel:
        return "素材根目录"
    segs = rel.split("/")
    if len(segs) == 1:
        return segs[0]
    return f"{segs[-2]} / {segs[-1]}"


def open_folder_list(
    db_fn, source_root: Path, raw_path: str, focus: str = "", *, persist=True
) -> dict:
    info = browse_dir(source_root, raw_path)
    folder = info["path"]
    files = info["files"]
    if not files:
        raise ValueError("这个目录里没有可播放的音频文件。")

    query = _folder_display_title(folder)
    items = [
        {
            "id": f["id"],
            "name": f["name"],
            "rel": f["rel"],
            "folder": folder,
            "full": True,
            "size": f["size"],
        }
        for f in files
    ]
    rec = [(f["id"], f["rel"], 0, -1, 0) for f in files]

    focus_id = None
    if focus:
        try:
            focus_norm = normalize_rel(focus)
        except ValueError:
            focus_norm = ""
        for f in files:
            if f["id"] == focus or (focus_norm and f["rel"] == focus_norm):
                focus_id = f["id"]
                break

    with db_fn() as c:
        c.executemany("insert or ignore into clips values(?,?,?,?,?)", rec)
        lid = uuid.uuid4().hex
        obj = {
            "id": lid,
            "kind": "folder",
            "folder": folder,
            "query": query,
            "items": items,
        }
        if persist:
            c.execute(
                "insert into lists values(?,?)",
                (lid, json.dumps(obj, ensure_ascii=False)),
            )

    out = dict(obj)
    if focus_id:
        out["focusId"] = focus_id
    return out


def enrich_list_obj(db_fn, obj: dict) -> dict:
    if not isinstance(obj, dict):
        return obj
    items = obj.get("items")
    if not isinstance(items, list):
        return obj
    missing_ids = [
        it["id"]
        for it in items
        if isinstance(it, dict)
        and it.get("id")
        and ("rel" not in it or "folder" not in it)
    ]
    rel_map = {}
    if missing_ids:
        with db_fn() as c:
            for start in range(0, len(missing_ids), 400):
                chunk = missing_ids[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                for cid, rel in c.execute(
                    f"select id, rel from clips where id in ({placeholders})",
                    chunk,
                ):
                    rel_map[cid] = rel

    enriched_items = []
    for it in items:
        if not isinstance(it, dict):
            enriched_items.append(it)
            continue
        copy_it = dict(it)
        rel = copy_it.get("rel") or rel_map.get(copy_it.get("id"))
        if rel:
            try:
                norm_rel = normalize_rel(rel)
            except ValueError:
                norm_rel = rel.replace("\\", "/")
            copy_it["rel"] = norm_rel
            copy_it["folder"] = folder_of_rel(norm_rel)
        enriched_items.append(copy_it)

    out = dict(obj)
    out["kind"] = obj.get("kind", "search")
    if "folder" not in out:
        out["folder"] = ""
    out["items"] = enriched_items
    return out
