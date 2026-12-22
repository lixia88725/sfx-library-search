"""Offline CLAP2-S window index builder and semantic search CLI."""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

REPO = "laion/clap2-small-audioxl-s1B"
REV = "c36ea6e8f98edc0e2ae847c6cf534f72655337d0"
MODEL = "hf-hub:" + REPO
EXTENSIONS = {".wav", ".flac", ".aif", ".aiff", ".ogg"}


def read_config(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return {
        k: (path.resolve().parent / Path(data[k]).expanduser()).resolve()
        for k in ("library_root", "index_path", "model_cache")
    }


def snapshot(cache, download=False):
    from huggingface_hub import snapshot_download

    # Accept either a Hub cache or an HF_HOME containing hub/.
    if (cache / "hub").is_dir():
        cache = cache / "hub"
    return "local-dir:" + str(
        snapshot_download(
            REPO,
            revision=REV,
            cache_dir=str(cache),
            allow_patterns=[
                "open_clip_config.json",
                "open_clip_model.safetensors",
                "open_clip_tiktoken/*",
                "README.md",
            ],
            local_files_only=not download,
        )
    )


def clips(n, rate, window, stride):
    width = max(1, round(rate * window))
    step = max(1, round(rate * stride))
    last = max(0, n - width)
    for start in range(0, last + 1, step):
        yield start, min(width, n)
    if last % step:
        yield last, width


def build(args, root, idx, model, processor, torch):
    if not root.is_dir() or idx.is_relative_to(root):
        raise ValueError("Use an existing library and an index outside it")
    if idx.exists():
        raise FileExistsError("Index already exists; choose a new index_path")
    if not 0 < args.stride <= args.window <= 30:
        raise ValueError("Require 0 < stride <= window <= 30 seconds")
    rows, vectors = [], []
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() not in EXTENSIONS or not path.is_file():
            continue
        path.resolve(strict=True).relative_to(root)
        key = path.relative_to(root).as_posix()
        with sf.SoundFile(path) as src:
            if not len(src):
                raise ValueError(f"Empty audio: {key}")
            rate = src.samplerate
            for pos, n in clips(len(src), rate, args.window, args.stride):
                src.seek(pos)
                audio = src.read(n, dtype="float32", always_2d=True)
                if len(audio) != n:
                    raise ValueError(f"Short read: {key}")
                batch = processor((torch.from_numpy(audio.T.copy()), rate))
                vector = model.encode_audio(
                    {k: t[None] for k, t in batch.items()}, normalize=True
                ).numpy()[0]
                if vector.shape != (512,) or not np.isfinite(vector).all():
                    raise ValueError(f"Invalid embedding: {key}")
                rows.append([key, pos, n, rate])
                vectors.append(vector.astype("float32"))
    if not rows:
        raise ValueError("No supported audio found")
    idx.parent.mkdir(parents=True, exist_ok=True)
    # Publish only a complete index; link refuses a competing writer's target.
    with tempfile.NamedTemporaryFile(
        dir=idx.parent, suffix=".tmp", delete_on_close=False
    ) as tmp:
        np.savez(tmp, rows=json.dumps(rows), model=MODEL, vectors=np.stack(vectors))
        tmp.flush()
        tmp.close()
        os.link(tmp.name, idx)
    return {"indexed_windows": len(rows), "indexed_files": len({r[0] for r in rows})}


def search(args, root, idx, model, tokenizer):
    if not args.query.strip() or args.limit < 1:
        raise ValueError("Use a nonempty query and a positive limit")
    with np.load(idx, allow_pickle=False) as db:
        if str(db["model"]) != MODEL:
            raise ValueError("Index model mismatch")
        rows = json.loads(str(db["rows"]))
        vectors = db["vectors"]
    if vectors.shape != (len(rows), 512):
        raise ValueError("Index rows/vectors mismatch")
    scores = (
        vectors @ model.encode_text(tokenizer([args.query]), normalize=True).numpy()[0]
    )
    selected, seen = [], set()
    for i in np.argsort(-scores, kind="stable"):
        key, pos, n, rate = rows[i]
        if key in seen:
            continue
        path = Path(key)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Index paths must be relative")
        (root / path).resolve(strict=True).relative_to(root)
        seen.add(key)
        selected.append(
            dict(
                path=key, start=pos / rate, end=(pos + n) / rate, score=float(scores[i])
            )
        )
        if len(selected) == args.limit:
            break
    return {"windows": len(rows), "results": selected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch-model", help="Explicit network-enabled model download")
    b = sub.add_parser("build")
    b.add_argument("--window", type=float, default=8.0)
    b.add_argument("--stride", type=float, default=6.0)
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    cfg = read_config(args.config)
    if args.command == "fetch-model":
        print(snapshot(cfg["model_cache"], download=True))
        return
    os.environ["HF_HUB_OFFLINE"] = "1"
    import open_clip
    import torch

    torch.set_num_threads(min(4, os.cpu_count() or 1))
    local = snapshot(cfg["model_cache"])
    model, factory = open_clip.create_model_from_pretrained(local)
    model.eval()
    with torch.inference_mode():
        base = (args, cfg["library_root"], cfg["index_path"], model)
        answer = (
            build(*base, factory(), torch)
            if args.command == "build"
            else search(*base, open_clip.get_tokenizer(local))
        )
    print(json.dumps(answer, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f"Error: {exc}")
