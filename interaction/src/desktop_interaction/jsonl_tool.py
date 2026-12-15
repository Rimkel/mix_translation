"""Small offline protocol utility; never accesses a window or sends keystrokes."""
from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

from .backend import MockBackend, append_jsonl, read_jsonl
from .protocol import ProtocolError


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Validate JSONL or propose for its latest draft request")
    commands = result.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="Validate every event without replaying it")
    validate.add_argument("path", type=Path)
    propose = commands.add_parser("propose", help="Append a matching mock proposal for the latest request")
    propose.add_argument("--requests", required=True, type=Path)
    propose.add_argument("--output", required=True, type=Path)
    propose.add_argument("--translation", required=True)
    propose.add_argument("--wait", default=0.0, type=float,
                         help="Wait before reading the latest request; return to the host and press its hotkey")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "validate":
            events = read_jsonl(args.path)
            print(f"Valid JSONL: {len(events)} events")
            return 0
        if not math.isfinite(args.wait) or args.wait < 0:
            raise ProtocolError("--wait must be a finite nonnegative number of seconds")
        if args.requests.resolve() == args.output.resolve():
            raise ProtocolError("--output must differ from --requests")
        if args.wait:
            print(f"Waiting {args.wait:g} seconds before reading the latest request; return to the host now.", flush=True)
            time.sleep(args.wait)
        events = read_jsonl(args.requests)
        requests = [event for event in events if event["type"] == "draft.requested"]
        if not requests:
            raise ProtocolError("No draft.requested event in --requests")
        current = requests[-1]
        received = []
        backend = MockBackend(translated_text=args.translation)
        backend.submit(current, received.append)
        backend.poll()
        append_jsonl(args.output, received[0])
        print(f"Appended draft.proposed for request {current['request_id']} / version {current['payload']['draft_version']}")
        return 0
    except (OSError, ProtocolError, ValueError) as exc:
        print(f"JSONL error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
