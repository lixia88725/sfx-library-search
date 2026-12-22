"""Workstation history. Original lists are immutable and remain shareable."""

import hashlib
import json
import time
import uuid
from contextlib import closing

PIN_LIMIT = 30
HISTORY_LIMIT = 100
PUBLIC_LIMIT = 500


def station(c, ip):
    row = c.execute("SELECT id FROM desks WHERE ip=?", (ip,)).fetchone()
    if row:
        return row[0]
    c.execute("INSERT OR IGNORE INTO desks VALUES (?,?)", (ip, uuid.uuid4().hex))
    return c.execute("SELECT id FROM desks WHERE ip=?", (ip,)).fetchone()[0]


def describe(c, obj, key, ts):
    c.execute(
        "INSERT INTO list_info VALUES(?,?,?,?,?,?,?)",
        (
            obj["id"],
            key,
            ts,
            obj.get("kind", "search"),
            obj["query"],
            obj.get("folder", ""),
            len(obj.get("items", [])),
        ),
    )


def init(db):
    with closing(db()) as c, c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS desks(ip TEXT PRIMARY KEY,id TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS list_info(id TEXT PRIMARY KEY, signature TEXT,
            created INTEGER, kind TEXT, title TEXT, folder TEXT, n INTEGER);
        CREATE INDEX IF NOT EXISTS info_date ON list_info(created);
        CREATE INDEX IF NOT EXISTS info_key ON list_info(signature,created);
        CREATE TABLE IF NOT EXISTS desk_history(desk TEXT, signature TEXT,
            id TEXT, used INTEGER, PRIMARY KEY(desk,signature));
        CREATE INDEX IF NOT EXISTS desk_date ON desk_history(desk,used);
        CREATE TABLE IF NOT EXISTS desk_pins(desk TEXT,id TEXT,pos INTEGER,
            PRIMARY KEY(desk,id));
        """)
        c.execute("BEGIN IMMEDIATE")
        for lid, raw in (
            c.execute("""SELECT id,data FROM lists WHERE NOT EXISTS
                (SELECT 1 FROM list_info WHERE list_info.id=lists.id) ORDER BY rowid""")
        ):
            # No reliable author, date or search directions in legacy rows.
            describe(c, json.loads(raw), "legacy:" + lid, 0)


def save(db, ip, result, directions=None):
    folder = result.get("kind") == "folder"
    identity = (
        ["folder", result["folder"]]
        if folder
        else ["search", result["query"], directions]
    )
    key = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    obj = dict(result)
    obj.pop("focusId", None)
    with closing(db()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        desk = station(c, ip)
        ts = time.time_ns()
        # Unchanged folders can share their snapshot. Never overwrite an old link.
        old = None
        if folder:
            old = c.execute(
                """SELECT l.id,l.data FROM list_info i JOIN lists l ON i.id=l.id
                WHERE i.signature=? ORDER BY i.created DESC LIMIT 1""",
                (key,),
            ).fetchone()
        if old and json.loads(old[1]) == dict(obj, id=old[0]):
            result["id"] = old[0]
            c.execute("UPDATE list_info SET created=? WHERE id=?", (ts, old[0]))
        else:
            c.execute(
                "INSERT INTO lists VALUES (?,?)",
                (obj["id"], json.dumps(obj, ensure_ascii=False)),
            )
            describe(c, obj, key, ts)
        c.execute(
            "INSERT OR REPLACE INTO desk_history VALUES (?,?,?,?)",
            (desk, key, result["id"], ts),
        )


def snapshot(db, ip, full=False):
    with closing(db()) as c, c:
        desk = station(c, ip)
        c.commit()
        c.execute("BEGIN")

        def rows(sql, params):
            return [
                dict(id=i, query=q, kind=k, folder=f, count=n, at=ts // 1000000)
                for i, q, k, f, n, ts in c.execute(sql, params)
            ]

        fields = "SELECT i.id,i.title,i.kind,i.folder,i.n,"
        pins = rows(
            fields
            + """i.created FROM desk_pins p JOIN list_info i ON p.id=i.id
            WHERE p.desk=? ORDER BY p.pos""",
            (desk,),
        )
        mine = rows(
            fields
            + """h.used FROM desk_history h JOIN list_info i ON h.id=i.id
            WHERE h.desk=? AND NOT EXISTS (SELECT 1 FROM desk_pins p
            JOIN list_info j ON p.id=j.id WHERE p.desk=h.desk AND j.signature=h.signature)
            ORDER BY h.used DESC LIMIT ?""",
            (desk, HISTORY_LIMIT),
        )
        # Only active history contributes. Pins, removed versions and legacy
        # links without a known workstation must not publish a list.
        # Rank after excluding this desk, before applying either display limit.
        limit = PUBLIC_LIMIT if full else 5
        public = rows(
            """
            WITH eligible AS (
                SELECT i.id, i.title, i.kind, i.folder, i.n, i.rowid AS seq,
                       CASE WHEN i.kind='folder' THEN h.used ELSE i.created END AS at
                FROM desk_history h JOIN list_info i ON i.id=h.id
                WHERE h.desk<>?
            ), ranked AS (
                SELECT *, row_number() OVER (
                    PARTITION BY kind, CASE WHEN kind='folder' THEN folder ELSE title END
                    ORDER BY at DESC, seq DESC
                ) AS rank
                FROM eligible
            )
            SELECT id,title,kind,folder,n,at FROM ranked
            WHERE rank=1 ORDER BY at DESC,seq DESC LIMIT ?
        """,
            (desk, limit + 1),
        )
        return dict(
            pins=pins,
            mine=mine,
            public=public[:limit],
            hasMore=not full and len(public) > limit,
        )


def change(db, ip, data):
    action = data.get("action")
    lid = data.get("id")
    with closing(db()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        desk = station(c, ip)
        if action in ("order", "pin"):
            pins = [
                r[0]
                for r in c.execute(
                    "SELECT id FROM desk_pins WHERE desk=? ORDER BY pos", (desk,)
                )
            ]
        if action == "order":
            ids = data.get("ids")
            if (
                not isinstance(ids, list)
                or not all(isinstance(i, str) for i in ids)
                or sorted(ids) != sorted(pins)
            ):
                raise ValueError("固定清单已变化，请重新排序。")
            c.executemany(
                "UPDATE desk_pins SET pos=? WHERE desk=? AND id=?",
                ((pos, desk, i) for pos, i in enumerate(ids)),
            )
            return True
        if not isinstance(lid, str) or len(lid) != 32:
            raise ValueError("清单编号无效。")
        if action == "pin":
            if lid in pins:
                return False
            if len(pins) >= PIN_LIMIT:
                raise ValueError("最多固定 30 条，请先取消一条。")
            if not c.execute("SELECT 1 FROM list_info WHERE id=?", (lid,)).fetchone():
                raise ValueError("清单不存在。")
            c.execute("UPDATE desk_pins SET pos=pos+1 WHERE desk=?", (desk,))
            c.execute("INSERT INTO desk_pins VALUES(?,?,0)", (desk, lid))
        elif action == "unpin":
            c.execute("DELETE FROM desk_pins WHERE desk=? AND id=?", (desk, lid))
        elif action == "remove":
            c.execute("DELETE FROM desk_history WHERE desk=? AND id=?", (desk, lid))
        elif action == "touch":
            # Opening someone else's link must not claim it, or undo a removal.
            c.execute(
                "UPDATE desk_history SET used=? WHERE desk=? AND id=?",
                (time.time_ns(), desk, lid),
            )
        else:
            raise ValueError("未知的清单操作。")
        return c.execute("SELECT changes()").fetchone()[0] > 0
