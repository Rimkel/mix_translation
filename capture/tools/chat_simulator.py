"""Start the local video/chat test player; does not capture the desktop."""
from pathlib import Path
import sys

if not getattr(sys, "frozen", False):
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "src"))

from chat_capture.simulator_app import main

if __name__ == "__main__":
    raise SystemExit(main())
