"""Per-machine cross-list material basket backed by SQLite in Sound Library's store."""

import contextlib
import json
import re
import time
import uuid
from pathlib import Path

MAX_BASKET_ITEMS = 100
CLIP_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def ensure_tables(db_fn):
    with contextlib.closing(db_fn()) as c:
        with c:
            c.executescript(
                """
                create table if not exists baskets(
                    owner text primary key,
                    data text not null,
                    updated_at real not null
                );
                create table if not exists basket_snapshots(
                    id text primary key,
                    owner text not null,
                    data text not null,
                    created_at real not null
                );
                """
            )


def _normalize_item(raw):
    cid = raw.get("id", "")
    rel = raw.get("rel", "")
    name = raw.get("name") or Path(rel).name
    clip_ids = [
        x
        for x in raw.get("clip_ids", [])
        if isinstance(x, str) and CLIP_ID_RE.fullmatch(x)
    ]
    if cid and cid not in clip_ids:
        clip_ids.insert(0, cid)
    hits = raw.get("hits") if isinstance(raw.get("hits"), list) else []
    return {
        "id": cid,
        "name": name,
        "rel": rel,
        "folder": str(Path(rel).parent.as_posix()) if "/" in rel else "",
        "download_url": f"/api/original/{cid}",
        "preview_url": f"/api/preview/{cid}",
        "clip_ids": clip_ids,
        "hits": hits,
    }


def _load_items(conn, owner):
    row = conn.execute("select data from baskets where owner=?", (owner,)).fetchone()
    if not row:
        return []
    try:
        arr = json.loads(row[0])
        if isinstance(arr, list):
            return [
                _normalize_item(x)
                for x in arr
                if isinstance(x, dict) and x.get("id") and x.get("rel")
            ]
    except Exception:
        pass
    return []


def _save_items(conn, owner, items):
    now = time.time()
    conn.execute(
        "insert or replace into baskets(owner, data, updated_at) values(?, ?, ?)",
        (owner, json.dumps(items, ensure_ascii=False), now),
    )


def _payload(items):
    return {
        "count": len(items),
        "items": items,
    }


def get_basket(db_fn, owner):
    ensure_tables(db_fn)
    with contextlib.closing(db_fn()) as c:
        items = _load_items(c, owner)
    return _payload(items)


def add_clips(db_fn, owner, clip_ids, query=""):
    if not isinstance(clip_ids, list) or not clip_ids:
        raise ValueError("请提供有效的音频条目。")
    if len(clip_ids) > MAX_BASKET_ITEMS:
        raise ValueError(f"单次最多添加 {MAX_BASKET_ITEMS} 条音频。")
    clean_ids = []
    for cid in clip_ids:
        if not isinstance(cid, str) or not CLIP_ID_RE.fullmatch(cid):
            raise ValueError("音频 ID 格式无效。")
        if cid not in clean_ids:
            clean_ids.append(cid)
    if not isinstance(query, str):
        query = ""
    query = query.strip()[:200]

    ensure_tables(db_fn)
    with contextlib.closing(db_fn()) as c:
        with c:
            items = _load_items(c, owner)
            by_rel = {it["rel"]: it for it in items}
            for cid in clean_ids:
                row = c.execute(
                    "select rel, pos, n, sr from clips where id=?", (cid,)
                ).fetchone()
                if not row:
                    continue
                rel, pos, n, sr = row
                is_full = n <= 0 or sr <= 0
                hit = {
                    "id": cid,
                    "full": is_full,
                    "start": None if is_full else round(pos / sr, 3),
                    "end": None if is_full else round((pos + n) / sr, 3),
                }
                if query:
                    hit["query"] = query
                existing = by_rel.get(rel)
                if existing:
                    if cid not in existing["clip_ids"]:
                        existing["clip_ids"].append(cid)
                    if not any(h.get("id") == cid for h in existing["hits"]):
                        existing["hits"].append(hit)
                else:
                    if len(items) >= MAX_BASKET_ITEMS:
                        raise ValueError(f"素材栏最多暂存 {MAX_BASKET_ITEMS} 个原件。")
                    entry = _normalize_item(
                        {
                            "id": cid,
                            "name": Path(rel).name,
                            "rel": rel,
                            "clip_ids": [cid],
                            "hits": [hit],
                        }
                    )
                    items.append(entry)
                    by_rel[rel] = entry
            _save_items(c, owner, items)
    return _payload(items)


def remove_clips(db_fn, owner, clip_ids=None, rels=None):
    id_set = set()
    rel_set = set()
    if clip_ids is not None:
        if not isinstance(clip_ids, list):
            raise ValueError("ids 必须为数组。")
        for cid in clip_ids:
            if isinstance(cid, str) and CLIP_ID_RE.fullmatch(cid):
                id_set.add(cid)
    if rels is not None:
        if not isinstance(rels, list):
            raise ValueError("rels 必须为数组。")
        for r in rels:
            if isinstance(r, str) and r:
                rel_set.add(r)

    ensure_tables(db_fn)
    with contextlib.closing(db_fn()) as c:
        with c:
            items = _load_items(c, owner)
            if id_set:
                for cid in id_set:
                    row = c.execute(
                        "select rel from clips where id=?", (cid,)
                    ).fetchone()
                    if row and row[0]:
                        rel_set.add(row[0])
            kept = [
                it
                for it in items
                if it["rel"] not in rel_set
                and it["id"] not in id_set
                and not (set(it.get("clip_ids", ())) & id_set)
            ]
            _save_items(c, owner, kept)
    return _payload(kept)


def clear_basket(db_fn, owner):
    ensure_tables(db_fn)
    with contextlib.closing(db_fn()) as c:
        with c:
            _save_items(c, owner, [])
    return _payload([])


def create_snapshot(db_fn, owner):
    ensure_tables(db_fn)
    with contextlib.closing(db_fn()) as c:
        with c:
            items = _load_items(c, owner)
            if not items:
                raise ValueError("素材栏为空，请先勾选音频。")
            sid = uuid.uuid4().hex
            now = time.time()
            c.execute(
                "insert into basket_snapshots(id, owner, data, created_at) values(?, ?, ?, ?)",
                (sid, owner, json.dumps(items, ensure_ascii=False), now),
            )
    return {
        "id": sid,
        "count": len(items),
        "items": items,
        "api_url": f"/api/basket/{sid}",
    }


def get_snapshot(db_fn, sid):
    if not CLIP_ID_RE.fullmatch(sid or ""):
        return None
    ensure_tables(db_fn)
    with contextlib.closing(db_fn()) as c:
        row = c.execute(
            "select data, created_at from basket_snapshots where id=?", (sid,)
        ).fetchone()
    if not row:
        return None
    items = [_normalize_item(x) for x in json.loads(row[0])]
    return {
        "id": sid,
        "count": len(items),
        "items": items,
        "created_at": row[1],
    }
