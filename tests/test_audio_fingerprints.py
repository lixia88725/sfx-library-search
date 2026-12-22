"""Run via unittest discover -s tests."""

import hashlib
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web"))
import audio_fingerprints as af


class FingerprintTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "audio"
        self.source.mkdir()
        self.index = self.root / "mini.npz"
        self.cfg = dict(
            index_path=str(self.index), source_root=str(self.source), ffmpeg="unused"
        )
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps(self.cfg), encoding="utf-8")
        self.cache = self.root / "cache.sqlite"
        self.output = Path(str(self.index) + ".pcm.json")
        self.rows = []

    def write_audio(self, name, rate=44100, channels=1, sample=5, comment=b""):
        path = self.source / name
        path.parent.mkdir(exist_ok=True)
        with wave.open(str(path), "wb") as f:
            f.setparams((channels, 2, rate, 0, "NONE", ""))
            f.writeframes(sample.to_bytes(2, "little") * 1024)
        if comment:
            body = (
                path.read_bytes()
                + b"JUNK"
                + len(comment).to_bytes(4, "little")
                + comment
            )
            path.write_bytes(
                body[:4] + (len(body) - 8).to_bytes(4, "little") + body[8:]
            )
        self.rows.append([name, 0, 1024 // channels, rate])
        return path

    def build(self):
        np.savez(self.index, rows=json.dumps(self.rows))
        af.build(self.config, self.cache, self.output, 2)
        return af.load(self.cfg, self.rows)

    def test_decoded_data_and_format(self):
        a = self.write_audio("a.wav")
        b = self.write_audio("b.wav", comment=b"test")
        self.write_audio("other/a.wav", sample=6)
        self.write_audio("slow.wav", rate=22050)
        self.write_audio("stereo.wav", channels=2)
        self.assertNotEqual(a.read_bytes(), b.read_bytes())
        groups = self.build()
        self.assertEqual(set(groups), {"a.wav", "b.wav"})
        self.assertEqual(groups["a.wav"], groups["b.wav"])
        expected = hashlib.sha256(bytes([0, 0, 5, 0]) * 1024).hexdigest()
        self.assertEqual(groups["a.wav"], "44100:1:s32:" + expected)

    def test_incremental_and_replaced(self):
        self.write_audio("a.wav")
        self.write_audio("b.wav")
        self.assertFalse(af.load(self.cfg, self.rows))
        self.assertEqual(len(self.build()), 2)
        self.write_audio("b.wav", sample=7, comment=b"edit")
        self.assertFalse(af.load(self.cfg, self.rows))
        self.write_audio("c.wav", sample=7)
        self.output.unlink()
        with patch.object(af, "decode", wraps=af.decode) as decode:
            self.assertEqual(set(self.build()), {"b.wav", "c.wav"})
            self.assertEqual(decode.call_count, 2)

    def test_failure_resume_and_retired(self):
        self.write_audio("a.wav")
        self.rows.append(["b.wav", 0, 1024, 44100])
        with self.assertRaises(RuntimeError):
            self.build()
        self.assertFalse(self.output.exists())
        self.write_audio("b.wav")
        with patch.object(af, "decode", wraps=af.decode) as decode:
            self.assertEqual(len(self.build()), 2)
            self.assertEqual(decode.call_count, 1)
        self.assertFalse(af.load(self.cfg, self.rows[:1]))
        (self.source / "a.wav").unlink()
        self.assertFalse(af.load(self.cfg, self.rows))

    def test_pipe_without_seek_and_with_metadata(self):
        import io
        import struct

        class Pipe:
            def __init__(self, b):
                self.read = io.BytesIO(b).read

        fmt = struct.pack("<HHIIHH", 1, 2, 44100, 352800, 8, 32)
        head = (
            b"RIFF"
            + bytes([255]) * 4
            + b"WAVEfmt "
            + len(fmt).to_bytes(4, "little")
            + fmt
        )
        audio = bytes(range(8)) * 16
        data = b"data" + bytes([255]) * 4 + audio
        expected = "44100:2:s32:" + hashlib.sha256(audio).hexdigest()
        self.assertEqual(af.digest_stream(Pipe(head + data)), expected)
        self.assertEqual(
            af.digest_stream(
                Pipe(head + b"LIST" + bytes([3, 0, 0, 0]) + b"ID3 " + data)
            ),
            expected,
        )
        with self.assertRaises(ValueError):
            af.digest_stream(Pipe(head + data[:-1]))

    def test_unverified_never_collapses_or_poison_cache(self):
        self.write_audio("a.wav")
        self.write_audio("b.wav")
        np.savez(self.index, rows=json.dumps(self.rows))
        with patch.object(af, "decode", side_effect=af.UnverifiedAudio("decode")):
            af.build(self.config, self.cache, self.output, 2, keep_unverified=True)
        report = json.loads(self.output.read_text())
        self.assertEqual(len(report["unverified"]), 2)
        self.assertEqual(report["groups"], {})
        self.output.unlink()
        self.assertEqual(len(self.build()), 2)
