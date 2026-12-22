import json
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web"))
import workstation_lists as wl


class Workstations(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = lambda: sqlite3.connect(Path(self.temp.name) / "test.db")
        self.old = uuid.uuid4().hex
        with closing(self.db()) as c, c:
            c.execute("CREATE TABLE lists(id TEXT PRIMARY KEY, data TEXT)")
            c.execute(
                "INSERT INTO lists VALUES (?,?)",
                (self.old, json.dumps(dict(id=self.old, query="old", items=[]))),
            )
        wl.init(self.db)

    def add(self, text, ip="a", directions=None, **extra):
        obj = dict(id=uuid.uuid4().hex, query=text, items=[])
        obj.update(extra)
        wl.save(self.db, ip, obj, directions)
        return obj["id"]

    def ids(self, key="mine", ip="a"):
        return [row["id"] for row in wl.snapshot(self.db, ip, True)[key]]

    def change(self, action, lid=None, ip="a", **extra):
        return wl.change(self.db, ip, dict(action=action, id=lid, **extra))

    def test_isolation(self):
        self.assertEqual(self.ids(), [])
        self.assertEqual(self.ids("public"), [])
        a = self.add("rain")
        b = self.add("wind", "b")
        self.assertFalse(self.change("touch", b))
        self.assertFalse(self.change("remove", b))
        self.assertEqual(self.ids(), [a])
        self.change("pin", b)
        self.change("pin", self.old)
        self.change("order", ids=[b, self.old])
        wl.init(self.db)
        self.assertEqual(self.ids("pins"), [b, self.old])
        self.assertEqual(self.ids("pins", "b"), [])
        self.assertEqual(self.ids("mine", "b"), [b])
        self.change("remove", a)
        self.assertFalse(self.change("touch", a))
        self.assertEqual(self.ids(), [])
        self.assertEqual(self.ids("public"), [b])
        self.assertEqual(self.ids("public", "b"), [])
        with self.assertRaises(ValueError):
            self.change("order", ids=[a, self.old])

    def test_versions(self):
        first = self.add("rain")
        self.change("pin", first)
        last = self.add("rain")
        other = self.add("rain", directions=["downpour"])
        self.assertEqual(self.ids("pins"), [first])
        self.assertEqual(self.ids(), [other])
        self.change("unpin", first)
        self.assertEqual(self.ids(), [other, last])
        self.change("touch", last)
        self.assertEqual(self.ids(), [last, other])
        folder = dict(kind="folder", folder="dir")
        a = self.add("dir", **folder)
        self.assertEqual(a, self.add("dir", "b", **folder))
        b = self.add("dir", items=[{"name": "test"}], **folder)
        self.assertNotEqual(a, b)
        self.assertEqual(self.ids("mine", "b"), [a])
        self.assertEqual(self.ids(), [b, last, other])
        with closing(self.db()) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM lists").fetchone()[0], 6)

    def test_discovery(self):
        first = self.add("rain")
        second = self.add("rain", directions=["on glass"])
        third = self.add("rain", "b")
        self.assertEqual(self.ids(), [second, first])
        self.assertEqual(self.ids("public"), [third])
        self.assertEqual(self.ids("public", "b"), [second])
        self.assertEqual(self.ids("public", "c"), [third])
        self.change("touch", first)
        self.assertEqual(self.ids("public", "b"), [second])
        self.change("pin", second, "c")
        self.assertFalse(self.change("remove", second, "c"))
        self.change("remove", third, "b")
        self.assertEqual(self.ids("public", "c"), [second])
        self.change("remove", second)
        self.assertEqual(self.ids("public", "c"), [first])
        self.change("remove", first)
        wl.init(self.db)
        self.assertEqual(self.ids("public", "c"), [])
        self.assertEqual(self.ids("public", "b"), [])
        self.assertEqual(self.ids("pins", "c"), [second])
        with closing(self.db()) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM lists").fetchone()[0], 4)

    def test_replaced_versions_do_not_reappear(self):
        old = self.add("rain")
        new = self.add("rain")
        self.assertEqual(self.ids("public", "b"), [new])
        self.change("remove", new)
        self.assertEqual(self.ids("public", "b"), [])
        self.assertTrue(self.change("pin", old, "b"))

    def test_preview_deduplicates_before_limiting(self):
        ids = [self.add(str(i)) for i in range(5)]
        for i in range(8):
            latest = self.add("4", directions=[str(i)])
        self.add("own", "b")
        preview = wl.snapshot(self.db, "b")
        self.assertFalse(preview["hasMore"])
        self.assertEqual([r["id"] for r in preview["public"]], [latest] + ids[3::-1])
        self.add("six")
        preview = wl.snapshot(self.db, "b")
        self.assertTrue(preview["hasMore"])
        self.assertEqual(
            preview["public"], wl.snapshot(self.db, "b", True)["public"][:5]
        )

    def test_shared_folder(self):
        a = self.add("rain", kind="folder", folder="one/rain")
        self.assertEqual(self.add("rain", "b", kind="folder", folder="one/rain"), a)
        b = self.add("rain", "b", kind="folder", folder="two/rain")
        q = self.add("rain", "b")
        self.assertEqual(self.ids("public"), [q, b, a])
        self.change("remove", a, "b")
        self.assertEqual(self.ids("public"), [q, b])
        self.assertEqual(self.ids("public", "c"), [q, b, a])

    def test_limits(self):
        ids = [self.add(str(i)) for i in range(510)]
        for lid in ids[-30:]:
            self.change("pin", lid)
        with self.assertRaises(ValueError):
            self.change("pin", ids[0])
        self.assertEqual(self.ids("pins"), ids[-30:][::-1])
        self.assertEqual(self.ids(), ids[-130:-30][::-1])
        self.assertEqual(self.ids("public"), [])
        self.assertEqual(self.ids("public", "b"), ids[-500:][::-1])
        self.assertEqual(len(wl.snapshot(self.db, "b")["public"]), 5)
        with closing(self.db()) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM lists").fetchone()[0], 511)


if __name__ == "__main__":
    unittest.main()
