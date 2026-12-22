"""Build a reusable exact-audio inventory. No edits to source files or vectors."""

import hashlib
import json
from pathlib import Path

VERSION = 1


def signature(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def duplicate_groups(root, members, report):
    """Keep only current files. Unknown, replaced and missing files stay distinct."""
    if report.get("version") != VERSION or Path(report["root"]) != root:
        raise ValueError("Unexpected audio inventory version or library root")
    groups = {}
    for key, copies in report["groups"].items():
        valid = []
        for rel, size, stamp in copies:
            if rel not in members:
                continue
            try:
                if signature(root / rel) == (size, stamp):
                    valid.append(rel)
            except OSError:
                continue
        if len(valid) > 1:
            groups.update(dict.fromkeys(valid, key))
    return groups


def load(cfg, rows):
    if not cfg.get("index_path") or cfg.get("ssh_host"):
        return {}
    path = Path(cfg.get("audio_fingerprints", str(cfg["index_path"]) + ".pcm.json"))
    if not path.exists():
        return {}
    report = json.loads(path.read_text(encoding="utf-8"))
    return duplicate_groups(
        Path(cfg["source_root"]).resolve(), {r[0] for r in rows}, report
    )


def digest_stream(stream):
    # FFmpeg's bitexact WAV output contains just fmt and data. Parse the
    # header in memory: wave seeks across WAVE_FORMAT_EXTENSIBLE on Windows.
    import io
    import wave

    header = stream.read(20)
    size = int.from_bytes(header[16:20], "little")
    if header[12:16] != b"fmt " or size not in (16, 40):
        raise ValueError("unexpected format chunk")
    header += stream.read(size + 8)
    # Some muxers insert optional chunks even with metadata forwarding off.
    while len(header) >= 8 and header[-8:-4] in (b"LIST", b"JUNK", b"fact"):
        skip = int.from_bytes(header[-4:], "little")
        if skip > 16777216:
            raise ValueError("oversized ancillary chunk")
        stream.read(skip + (skip & 1))
        header = header[:-8] + stream.read(8)
    if header[-8:-4] != b"data":
        raise ValueError("missing PCM data")
    with wave.open(io.BytesIO(header), "rb") as source:
        if source.getsampwidth() != 4:
            raise ValueError("expected 32 bit PCM")
        rate, channels = source.getframerate(), source.getnchannels()
    h = hashlib.sha256()
    length = 0
    while data := stream.read(256 * 1024):
        h.update(data)
        length += len(data)
    if not length or length % (4 * channels):
        raise ValueError("empty or incomplete PCM")
    return f"{rate}:{channels}:s32:{h.hexdigest()}"


def decode(path, ffmpeg):
    import subprocess

    import soundfile as sf

    if path.suffix.lower() in (".wav", ".aiff", ".aif", ".caf", ".flac"):
        try:
            with (
                path.open("rb", buffering=1024 * 1024) as raw,
                sf.SoundFile(raw) as src,
            ):
                if src.subtype.startswith("PCM_") or src.subtype in ("FLOAT", "DOUBLE"):
                    # Do not quantize float samples or clip values outside [-1,1].
                    floating = not src.subtype.startswith("PCM_")
                    kind = "f64" if floating else "s32"
                    dtype = "float64" if floating else "int32"
                    h = hashlib.sha256()
                    count = 0
                    for block in src.blocks(
                        blocksize=65536, dtype=dtype, always_2d=True
                    ):
                        count += len(block)
                        h.update(block.astype("<f8" if floating else "<i4", copy=False))
                    if count and count == src.frames:
                        return f"{src.samplerate}:{src.channels}:{kind}:{h.hexdigest()}"
        except (RuntimeError, ValueError):
            pass
    # Some WMA packets have non-monotonic timestamps. Derive timestamps from
    # sample counts for the temporary pipe, without resampling or dropping frames.
    command = [
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-threads",
        "1",
        "-i",
        str(path),
        "-map_metadata",
        "-1",
        "-map",
        "0:a:0",
        "-af",
        "asetpts=N/SR/TB",
        "-c:a",
        "pcm_s32le",
        "-bitexact",
        "-f",
        "wav",
        "pipe:1",
    ]
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as proc:
        try:
            key = digest_stream(proc.stdout)
        finally:
            proc.stdout.close()
        if proc.wait():
            raise UnverifiedAudio("ffmpeg decode failed")
        return key


class UnverifiedAudio(ValueError):
    """The file exists but decoding could not establish exact equivalence."""


def build(config, cache, output, jobs, keep_unverified=False):
    import sqlite3
    import time
    from collections import Counter, defaultdict
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing

    import numpy as np

    cfg = json.loads(config.read_text(encoding="utf-8-sig"))
    if cfg.get("ssh_host"):
        raise ValueError("Local source library required")
    root = (
        (config.parent / Path(cfg["library_root"]).expanduser())
        if "library_root" in cfg
        else Path(cfg["source_root"])
    ).resolve(strict=True)
    index = (config.parent / Path(cfg["index_path"]).expanduser()).resolve(strict=True)
    if any(p.resolve().is_relative_to(root) for p in (output, cache)):
        raise ValueError("Choose output paths outside library")
    if output.exists():
        raise FileExistsError(output)
    start = time.monotonic()
    version = signature(index)
    with np.load(index, allow_pickle=False) as z:
        paths = sorted({row[0] for row in json.loads(str(z["rows"]))})
    print("indexed originals", len(paths), "threads", jobs, flush=True)
    groups = defaultdict(list)
    errors = {}
    unverified = {}
    reused = 0
    with closing(sqlite3.connect(cache)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS pcm_v1 (root TEXT, path TEXT, bytes INTEGER, stamp INTEGER, key TEXT, PRIMARY KEY(root,path))"
        )
        previous = {
            r[0]: r[1:]
            for r in db.execute(
                "SELECT path,bytes,stamp,key FROM pcm_v1 WHERE root=?", (str(root),)
            )
        }

        def inspect(rel):
            try:
                path = root / rel
                if not path.resolve(strict=True).is_relative_to(root):
                    raise ValueError("outside library")
                sig = signature(path)
                prior = previous.get(rel)
                if prior and prior[:2] == sig:
                    return rel, sig, prior[2], True
                try:
                    key = decode(path, cfg.get("ffmpeg", "ffmpeg"))
                except UnverifiedAudio:
                    if not keep_unverified or signature(path) != sig:
                        raise
                    # Never reuse or merge a partial decode. Recheck on next build.
                    return rel, sig, None, False
                if signature(path) != sig:
                    raise ValueError("file changed while reading")
                return rel, sig, key, False
            except Exception as exc:
                return rel, None, str(exc)[:200], False

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            for off in range(0, len(paths), 1000):
                batch = paths[off : off + 1000]
                updates = []
                for rel, sig, key, hit in pool.map(inspect, batch):
                    if sig is None:
                        if len(errors) < 5:
                            print("failed", Path(rel).suffix, key[:140], flush=True)
                        errors[rel] = key
                        continue
                    if key is None:
                        unverified[rel] = sig
                        continue
                    groups[key].append((rel, *sig))
                    if hit:
                        reused += 1
                    else:
                        updates.append((str(root), rel, *sig, key))
                with db:
                    db.executemany(
                        "INSERT OR REPLACE INTO pcm_v1 VALUES (?,?,?,?,?)", updates
                    )
                done = off + len(batch)
                if done % 2000 == 0 or done == len(paths) or done == 1000:
                    print(
                        "scanned",
                        done,
                        "seconds",
                        round(time.monotonic() - start, 1),
                        "reused",
                        reused,
                        "errors",
                        len(errors),
                        flush=True,
                    )
    if signature(index) != version:
        raise RuntimeError("Index changed during scan")
    if errors:
        output.with_suffix(".errors.json").write_text(
            json.dumps(errors, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        raise RuntimeError(
            f"{len(errors)} files unresolved. Check error log and resume."
        )
    duplicate = {k: v for k, v in groups.items() if len(v) > 1}
    if len(paths) != sum(map(len, groups.values())) + len(unverified):
        raise RuntimeError("Inventory mismatch")
    info = dict(
        version=VERSION,
        root=str(root),
        files=len(paths),
        unique=len(groups),
        unverified=unverified,
        groups=duplicate,
    )
    with output.open("x", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False)
    print(
        "unique",
        len(groups),
        "groups",
        len(duplicate),
        "unverified",
        len(unverified),
        "extra",
        len(paths) - len(unverified) - len(groups),
        "group sizes",
        dict(Counter(map(len, duplicate.values()))),
        flush=True,
    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--jobs", type=int, default=6)
    p.add_argument(
        "--keep-unverified",
        action="store_true",
        help="Keep strict decode failures separate, report and retry them next time",
    )
    args = p.parse_args()
    build(args.config, args.cache, args.output, args.jobs, args.keep_unverified)
