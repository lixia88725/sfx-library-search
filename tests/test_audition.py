"""Run with: python -m unittest discover -s tests -v."""

import json
import math
import os
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web"))
from audition import Audition, MediaMissing, MediaUnavailable

CLIP, FULL, DIRECT, SILENCE, MISSING, BROKEN = (str(i) * 32 for i in range(1, 7))
FFMPEG = os.environ.get("SFX_TEST_FFMPEG") or shutil.which("ffmpeg")


@unittest.skipUnless(FFMPEG, "set SFX_TEST_FFMPEG or put ffmpeg on PATH")
class AuditionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.library = Path(cls.tmp.name) / "library"
        cls.library.mkdir()
        for name, seconds, amplitude in [
            ("quiet.wav", 3, 80),
            ("silent.wav", 1, 0),
            ("long.wav", 302, 12000),
        ]:
            rate = 8000
            second = bytearray()
            for i in range(rate):
                v = round(amplitude * math.sin(2 * math.pi * 440 * i / rate))
                second.extend(struct.pack("<hh", v, -v))
            with wave.open(str(cls.library / name), "wb") as f:
                f.setparams((2, 2, rate, 0, "NONE", "not compressed"))
                f.writeframes(second * seconds)
        subprocess.run(
            [
                FFMPEG,
                "-v",
                "error",
                "-i",
                str(cls.library / "quiet.wav"),
                str(cls.library / "direct.mp3"),
            ],
            check=True,
            timeout=15,
        )
        (cls.library / "broken.wav").write_bytes(b"invalid media")

    def setUp(self):
        store = tempfile.TemporaryDirectory()
        self.addCleanup(store.cleanup)
        self.store = Path(store.name)
        self.sqlite = self.store / "clips.sqlite"
        with closing(sqlite3.connect(self.sqlite)) as db, db:
            db.execute(
                "create table clips(id text primary key,rel text,pos int,n int,sr int)"
            )
            db.executemany(
                "insert into clips values(?,?,?,?,?)",
                [
                    (CLIP, "quiet.wav", 8000, 4000, 8000),
                    (FULL, "long.wav", 0, 0, 0),
                    (DIRECT, "direct.mp3", 0, 0, 0),
                    (SILENCE, "silent.wav", 0, 0, 0),
                    (MISSING, "missing.wav", 0, 0, 0),
                    (BROKEN, "broken.wav", 8000, 4000, 8000),
                ],
            )
        self.module = Audition(
            self.store, FFMPEG, self.lookup, self.source, self.source
        )

    def lookup(self, key):
        with closing(sqlite3.connect(self.sqlite)) as db:
            return db.execute(
                "select rel,pos,n,sr from clips where id=?", (key,)
            ).fetchone()

    def source(self, rel):
        p = self.library / rel
        if not p.is_file():
            raise FileNotFoundError(rel)
        return p

    def get(self, operation, key):
        return self.module.get(f"/api/{operation}/{key}")

    def seconds(self, media):
        pcm = subprocess.check_output(
            [
                FFMPEG,
                "-v",
                "error",
                "-i",
                str(media.path),
                "-ac",
                "1",
                "-ar",
                "8000",
                "-f",
                "s16le",
                "-",
            ],
            timeout=25,
        )
        return len(pcm) / 16000

    def test_concurrent_clip_preview_and_wave_keep_pre_roll_and_boost(self):
        with ThreadPoolExecutor(8) as pool:
            futures = [
                pool.submit(self.get, op, CLIP) for op in ["wave", "preview"] * 4
            ]
            results = [f.result() for f in futures]
        media, wave_bytes = results[1], results[0]
        self.assertEqual(media.content_type, "audio/mpeg")
        self.assertAlmostEqual(self.seconds(media), 1.0, delta=0.025)
        self.assertEqual(results[::2], [wave_bytes] * 4)
        self.assertEqual(results[1::2], [media] * 4)
        data = json.loads(wave_bytes)
        self.assertEqual(
            (data["v"], data["scale"], len(data["peaks"])), (2, "fixed-sqrt-fs", 160)
        )
        self.assertEqual(data["level"], "low")
        self.assertGreater(data["boost_db"], 0)
        self.assertNotIn("duration", data)
        self.assertFalse(list(self.store.glob("*.part")))

    def test_full_caps_and_direct_mp3(self):
        data = json.loads(self.get("wave", FULL))
        self.assertEqual(
            (data["duration"], data["capped"], data["level"]), (180, True, "normal")
        )
        self.assertAlmostEqual(
            self.seconds(self.get("preview", FULL)), 300.0, delta=0.04
        )
        direct = self.get("preview", DIRECT)
        self.assertEqual(direct.path, self.library / "direct.mp3")
        self.assertFalse((self.store / f"{DIRECT}.mp3").exists())
        original = self.get("original", FULL)
        self.assertEqual(original.attachment_name, "long.wav")
        self.assertEqual(
            original.path.read_bytes(), (self.library / "long.wav").read_bytes()
        )

    def test_existing_caches_and_corrupt_wave_recovery(self):
        clip = self.get("wave", CLIP)
        preview = self.get("preview", CLIP)
        cache = self.store / f"{CLIP}.wave.v2.json"
        old = self.store / f"{CLIP}.peaks.json"
        old.write_bytes(b"legacy")
        times = (preview.path.stat().st_mtime_ns, cache.stat().st_mtime_ns)
        self.assertEqual(self.get("wave", CLIP), clip)
        self.assertEqual(
            (preview.path.stat().st_mtime_ns, cache.stat().st_mtime_ns), times
        )
        (self.store / f"{MISSING}.wave.v2.json").write_bytes(clip)
        self.assertEqual(
            self.get("wave", MISSING), clip
        )  # full-wave cache before source
        cache.write_bytes(b"not json")
        self.assertEqual(self.get("wave", CLIP), clip)
        self.assertEqual(old.read_bytes(), b"legacy")

    def test_silence_original_and_failure_states(self):
        data = json.loads(self.get("wave", SILENCE))
        self.assertEqual(
            (data["level"], data["boost_db"], data["peaks"]), ("silent", 0, [0.0] * 160)
        )
        self.assertIsNone(self.get("preview", "../quiet.wav"))
        self.assertIsNone(self.get("search", CLIP))
        for op, key in [
            ("preview", MISSING),
            ("wave", MISSING),
            ("original", "0" * 32),
        ]:
            with self.subTest(op=op, key=key), self.assertRaises(MediaMissing):
                self.get(op, key)
        for op, key in [("original", MISSING), ("preview", BROKEN), ("wave", BROKEN)]:
            with self.subTest(op=op, key=key), self.assertRaises(MediaUnavailable):
                self.get(op, key)
        self.assertFalse(list(self.store.glob("*.part")))
