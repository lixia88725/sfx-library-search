"""Generate three original PCM WAVs without external assets or dependencies."""

import argparse
import math
import random
import struct
import wave
from pathlib import Path


def generate(root):
    root.mkdir(parents=True, exist_ok=False)
    rng = random.Random(2026)
    rate = 22050
    for kind, name in enumerate(
        ("low hum.wav", "bell strikes.wav", "noise bursts.wav")
    ):
        samples = bytearray()
        for i in range(rate * 10):
            t = i / rate
            beat = t % 1.25
            if kind == 0:
                x = 0.3 * math.sin(2 * math.pi * 70 * t)
            elif kind == 1:
                x = math.exp(-beat * 6) * sum(
                    a * math.sin(2 * math.pi * f * beat)
                    for a, f in ((0.35, 860), (0.16, 2070))
                )
            else:
                x = rng.uniform(-0.55, 0.55) * math.exp(-beat * 12)
            fade = min(1, t * 100, (10 - t) * 100)
            samples.extend(struct.pack("<h", round(32767 * fade * x)))
        with wave.open(str(root / name), "wb") as out:
            out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
            out.writeframes(samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "library", type=Path, help="New directory; refuses to overwrite"
    )
    generate(parser.parse_args().library)
