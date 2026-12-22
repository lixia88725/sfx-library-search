"""Create a private config, synthesize example sounds or add offline translation."""

import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / "private"
URL = "https://argos-net.com/v1/translate-zh_en-1_9.argosmodel"
DIGEST = "62e7af5a3a48b530e47b7b3e5c78c2de79073ecd815750d2bf3ab35b4a67da2d"


def translation(archive=None):
    dest = PRIVATE / "translation"
    if dest.exists():
        raise FileExistsError("private/translation 已存在，未覆盖。")
    with tempfile.TemporaryDirectory(dir=PRIVATE) as folder:
        tmp = Path(folder)
        if archive is None:
            archive = tmp / "zh.zip"
            print("Downloading Argos Chinese → English 1.9", flush=True)
            with urlopen(URL, timeout=120) as src, archive.open("xb") as out:
                shutil.copyfileobj(src, out)
        if sha256(archive.read_bytes()).hexdigest() != DIGEST:
            raise ValueError("翻译模型校验失败。请核对来源和版本。")
        outdir = tmp / "translation"
        (outdir / "model").mkdir(parents=True)
        files = [
            "README.md",
            "metadata.json",
            "sentencepiece.model",
            "model/config.json",
            "model/model.bin",
            "model/shared_vocabulary.json",
        ]
        with ZipFile(archive) as z:
            for name in files:
                with (
                    z.open("translate-zh_en-1_9/" + name) as src,
                    (outdir / name).open("xb") as out,
                ):
                    shutil.copyfileobj(src, out)
        outdir.rename(dest)
        print("Ready: private/translation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "demo", "translation"])
    parser.add_argument(
        "--archive",
        type=Path,
        help="Use a previously downloaded Argos Chinese to English 1.9 archive",
    )
    args = parser.parse_args()
    PRIVATE.mkdir(exist_ok=True, mode=0o700)
    if args.action == "translation":
        translation(args.archive)
        return
    config = PRIVATE / "config.json"
    if config.exists():
        sys.exit("private/config.json 已存在，未覆盖。")
    if args.action == "demo":
        sys.path.insert(0, str(ROOT / "scripts"))
        from make_smoke_assets import generate

        generate(PRIVATE / "library")
    with config.open("xb") as out:
        out.write((ROOT / "config.example.json").read_bytes())
    print("Ready: private/config.json")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
