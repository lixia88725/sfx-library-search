"""CLI for the local sound library."""

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(
        str(Path(__file__).with_name("portable_index.py")), run_name="__main__"
    )
