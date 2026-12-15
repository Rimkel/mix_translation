"""Consume the capture process's anonymous stdout pipe, never a result file.

Production Java integration should normally use capture's --post-url directly.
This example demonstrates an alternative process boundary with one callback per
event. Replace on_event with an application's observation/context queue.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys


def on_event(wire: dict) -> None:
    """The downstream receives the whole v1 event, including ID and revision."""
    if wire.get("type") != "chat.observed" or wire.get("schema_version") != "1.0":
        raise ValueError("expected a v1 chat.observed event")
    if not isinstance(wire.get("payload", {}).get("raw_text"), str):
        raise ValueError("event payload.raw_text must be a string")
    # For a model's textual input: wire["payload"]["raw_text"]. Preserve the
    # envelope in the context store so corrections replace the right revision.
    print(json.dumps(wire, ensure_ascii=False, allow_nan=False), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture-python", type=Path, default=Path(sys.executable))
    parser.add_argument("capture_args", nargs=argparse.REMAINDER,
                        help="after --, supply capture/run.py arguments such as fixture ... or live ...")
    args = parser.parse_args(argv)
    forwarded = args.capture_args
    if forwarded[:1] == ["--"]:
        forwarded = forwarded[1:]
    if not forwarded:
        parser.error("supply a capture command after --")
    root = Path(__file__).resolve().parents[1]
    command = [str(args.capture_python), "-u", str(root/"run.py"), *forwarded]
    producer = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=None,
                                text=True, encoding="utf-8", errors="strict", bufsize=1)
    try:
        assert producer.stdout is not None
        for line in producer.stdout:
            if not line.strip():
                raise ValueError("capture stdout must not contain blank lines")
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError("capture stdout line must be a JSON object")
            on_event(value)
        code = producer.wait()
        if code:
            raise RuntimeError(f"capture process failed with exit code {code}; see stderr")
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"consumer error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Consumer interrupted; closing its own capture process. Use a finite --duration or SDK stop for graceful delivery.",
              file=sys.stderr)
        return 130
    finally:
        if producer.stdout is not None:
            producer.stdout.close()
        # This only cleans up the process started above. It does not search for
        # or terminate other captures, players, or desktop helper processes.
        if producer.poll() is None:
            producer.terminate()
            try:
                producer.wait(timeout=5)
            except subprocess.TimeoutExpired:
                producer.kill()
                producer.wait(timeout=5)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="strict")
    raise SystemExit(main())
