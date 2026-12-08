"""Portable CLI entry point with optional, private legacy compatibility."""
import runpy
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
legacy = bool(sys.argv[1:]) and sys.argv[1] in {"build", "search"} and "--config" not in sys.argv[1:]
script = root / ("private/owner/scripts/search.py" if legacy else "scripts/portable_index.py")
if not script.is_file():
    sys.exit("Legacy local search implementation is not installed; use --config for the portable CLI.")
runpy.run_path(str(script), run_name="__main__")
