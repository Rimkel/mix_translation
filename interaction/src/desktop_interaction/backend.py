"""Replaceable transports and deterministic, single-threaded offline backends."""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Callable, Iterable, Protocol

from .protocol import ProtocolError, new_event, validate_event

EventCallback = Callable[[dict], None]


class BackendClient(Protocol):
    def submit(self, request: dict, callback: EventCallback) -> None: ...
    def poll(self, now: float | None = None) -> None: ...
    def cancel(self, request_id: str) -> None: ...


def append_jsonl(path: str | Path, event: dict) -> None:
    """Append one validated UTF-8 JSON line, refusing an already corrupt boundary."""
    validate_event(event)
    encoded = (json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_size:
        with target.open("rb") as current:
            _start = current.read(3)
            if _start == b"\xef\xbb\xbf":
                raise ProtocolError("JSONL must not contain a BOM")
            current.seek(-1, 2)
            if current.read(1) != b"\n":
                raise ProtocolError("Existing JSONL must end with a newline before appending")
    with target.open("ab") as output:
        output.write(encoded)


def read_jsonl(path: str | Path) -> list[dict]:
    """Read all lines atomically: invalid lines prevent any partial replay."""
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise ProtocolError("JSONL must not contain a BOM")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtocolError("JSONL must be UTF-8") from exc
    events = []
    # splitlines would incorrectly split literal U+2028/U+2029 inside JSON strings.
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    for number, line in enumerate(lines, 1):
        try:
            if not line.strip():
                raise ProtocolError("Blank JSONL line")
            def reject_constant(value: str) -> None:
                raise ProtocolError(f"Non-JSON constant {value}")
            event = json.loads(line, parse_constant=reject_constant)
            events.append(validate_event(event))
        except (json.JSONDecodeError, ProtocolError) as exc:
            raise ProtocolError(f"JSONL line {number}: {exc}") from exc
    return events


class MockBackend:
    """Poll-driven backend; callbacks run on the caller's UI thread.

    out_of_order and stale intentionally keep cancelled responses in flight, as a
    real transport may. The local controller must reject their authority.
    """

    MODES = ("fixed", "delay", "fail", "ambiguous", "out_of_order", "stale", "hash_mismatch")

    def __init__(self, mode: str = "fixed", translated_text: str = "Hello, everyone!",
                 delay: float = 0.0, clock: Callable[[], float] = time.monotonic,
                 retain_cancelled: bool = False):
        if mode not in self.MODES:
            raise ValueError(f"Unknown mock mode: {mode}")
        if delay < 0:
            raise ValueError("delay must be nonnegative")
        self.mode = mode
        self.translated_text = translated_text
        self.delay = delay
        self.clock = clock
        self.retain_cancelled = retain_cancelled
        self._sequence = 0
        self._pending: list[tuple[float, int, str, dict, EventCallback]] = []

    def submit(self, request: dict, callback: EventCallback) -> None:
        validate_event(request)
        if request["type"] != "draft.requested":
            raise ProtocolError("Backend accepts only draft.requested")
        p = request["payload"]
        explicit = p["explicit_target"] or {}
        target = {"message_id": explicit.get("message_id"), "author_hint": None,
                  "language": explicit.get("language") or "en"}
        proposal = {
            "draft_id": p["draft_id"], "draft_version": p["draft_version"],
            "original_text_sha256": p["original_text_sha256"], "status": "ready",
            "translated_text": self.translated_text.replace("{draft_version}", str(p["draft_version"])).replace("{original_text}", p["original_text"]), "target": target,
            "evidence_message_ids": [], "context_version": "mock-1",
        }
        if self.mode == "fail":
            proposal.update(status="failed", target=None, translated_text=None,
                            error={"code": "mock_failure", "message": "Simulated backend failure"})
        elif self.mode == "ambiguous" and not explicit.get("language"):
            proposal.update(status="needs_selection", target=None, candidates=[
                {"message_id": "mock-en", "author_hint": "Alex", "language": "en"},
                {"message_id": "mock-ja", "author_hint": "Hana", "language": "ja"},
            ])
        elif self.mode == "stale":
            proposal["draft_version"] += 1
        elif self.mode == "hash_mismatch":
            proposal["original_text_sha256"] = "0" * 64
        response = new_event("draft.proposed", request["session_id"], request["request_id"], proposal)
        self._sequence += 1
        wait = self.delay
        if self.mode == "out_of_order":
            wait = max(self.delay, 0.1) * (2 if self._sequence % 2 else 1)
        self._pending.append((self.clock() + wait, self._sequence, request["request_id"], response, callback))

    def poll(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        due = sorted((item for item in self._pending if item[0] <= now), key=lambda v: (v[0], v[1]))
        self._pending = [item for item in self._pending if item[0] > now]
        for _, _, _, response, callback in due:
            callback(copy.deepcopy(response))

    def cancel(self, request_id: str) -> None:
        if not self.retain_cancelled and self.mode not in ("out_of_order", "stale"):
            self._pending = [item for item in self._pending if item[2] != request_id]


class ReplayBackend:
    """Deliver recorded inbound events exactly as recorded; never rebind IDs.

    Submit starts the replay once. An old recording should be rejected by the
    controller; use a matching live request to test an actual accepted proposal.
    """

    def __init__(self, events: Iterable[dict], delay: float = 0.0,
                 clock: Callable[[], float] = time.monotonic):
        validated = [validate_event(event) for event in events]
        self.events = [copy.deepcopy(event) for event in validated
                       if event["type"] in ("draft.proposed", "chat.translated")]
        if delay < 0:
            raise ValueError("delay must be nonnegative")
        self.delay = delay
        self.clock = clock
        self._pending: list[tuple[float, dict, EventCallback]] = []
        self._started = False

    def submit(self, request: dict, callback: EventCallback) -> None:
        validate_event(request)
        if request["type"] != "draft.requested":
            raise ProtocolError("Backend accepts only draft.requested")
        if not self._started:
            self._started = True
            self._pending = [(self.clock() + self.delay * (i + 1), event, callback)
                             for i, event in enumerate(self.events)]

    def poll(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        due = [item for item in self._pending if item[0] <= now]
        self._pending = [item for item in self._pending if item[0] > now]
        for _, event, callback in due:
            callback(copy.deepcopy(event))

    def cancel(self, request_id: str) -> None:
        # Deliberately retain recorded events to exercise stale-response guards.
        pass
