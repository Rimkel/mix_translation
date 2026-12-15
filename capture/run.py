"""Run without an editable install: python capture/run.py --help."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from chat_capture.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
