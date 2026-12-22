"""Offline Chinese-to-English SFX search queries. Import translate(q), or use CLI."""

import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import cfg

ROOT = Path(__file__).resolve().parent
HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


def translate(q: str) -> str:
    """Return English unchanged; translate Han-containing text using local weights."""
    if not isinstance(q, str):
        raise TypeError("query must be a string")
    if not HAN.search(q):
        return q
    if len(q) > 2048:
        raise ValueError("Chinese search query exceeds 2048 characters")
    return _run(q)


@lru_cache(maxsize=128)
def _run(q):
    worker = Path(sys.executable)
    result = subprocess.run(
        [str(worker), "-I", "-X", "utf8", str(Path(__file__).resolve()), "--worker"],
        env={k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"},
        input=q,
        encoding="utf-8",
        capture_output=True,
        timeout=60,
    )
    if result.returncode or not result.stdout.strip():
        raise RuntimeError(
            "Local Chinese translation failed: " + result.stderr.strip()[-800:]
        )
    return result.stdout.strip()


def _infer(q):
    import ctranslate2
    import sentencepiece

    model = Path(cfg["translation_model"])
    sp = sentencepiece.SentencePieceProcessor(
        model_file=str(model / "sentencepiece.model")
    )
    engine = ctranslate2.Translator(
        str(model / "model"), device="cpu", compute_type="int8", intra_threads=3
    )
    parts = [s.strip() for s in re.split(r"(?<=[。！？!?])|\n+", q) if s.strip()]
    lines = [sp.encode(s, out_type=str) for s in parts]
    if any(len(line) > 256 for line in lines):
        raise ValueError("A query sentence exceeds 256 model tokens")
    results = engine.translate_batch(
        lines, beam_size=4, max_decoding_length=384, replace_unknowns=True
    )
    # Argos uses OpenNMT joiner tokens in its target vocabulary, not SP IDs.
    return " ".join("".join(r.hypotheses[0]).replace("▁", " ").strip() for r in results)


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        print(_infer(sys.stdin.read()))
    else:
        print(translate(" ".join(sys.argv[1:]) if sys.argv[1:] else sys.stdin.read()))
