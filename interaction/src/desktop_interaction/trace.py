"""Opt-in local diagnostic log. This is NOT the public event protocol."""
from datetime import datetime, timezone
import json
from pathlib import Path
import time


class TraceLog:
    def __init__(self, path):
        self.path = Path(path)
        self.sequence = 0

    def write(self, kind, data, snapshot):
        self.sequence += 1
        record = {"trace_version": 1, "sequence": self.sequence,
                  "created_at": datetime.now(timezone.utc).isoformat(),
                  "monotonic": time.monotonic(), "kind": kind,
                  "data": data, "snapshot": snapshot}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as output:
            output.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
