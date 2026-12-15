"""CLI routing: HTTP production delivery, optional debug mirror, no journal."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys

from .api import EventEmissionError, emit_events
from .delivery import DeliveryError, HttpEventSink, OrderedEventDispatcher
from .protocol import write_jsonl


class DeliveryRoute:
    def __init__(self, args):
        self.url = getattr(args, "post_url", None)
        explicit_output = getattr(args, "output", None)
        self.output_path = explicit_output if explicit_output is not None else (None if self.url is not None else Path("-"))
        self.stdout_mirror = self.output_path is not None and str(self.output_path) == "-"
        self.dispatcher = None
        self._frame_pending = ()
        self._stdout_usable = True
        if self.url is not None:
            sink = HttpEventSink(self.url, timeout=args.http_timeout)
            try:
                self.dispatcher = OrderedEventDispatcher(sink, max_pending=args.event_queue_size,
                                                         drain_timeout=args.drain_timeout)
            except BaseException:
                sink.close()
                raise

    @property
    def stats(self):
        return self.dispatcher.stats if self.dispatcher is not None else {"mode": "jsonl_stream"}

    def emit(self, events, debug_output):
        events = tuple(events)
        self._frame_pending = events
        # A mirror is an observation stream, not a delivery receipt. Mirroring
        # the entire recognized frame first makes stdout failure recovery
        # unambiguous: never print these same events twice on that stream.
        if debug_output is not None:
            try:
                for item in events:
                    write_jsonl(debug_output, item)
            except (OSError, ValueError):
                if debug_output is sys.stdout:
                    self._stdout_usable = False
                raise
        if self.dispatcher is not None:
            try:
                emit_events(events, self.dispatcher)
            except EventEmissionError as exc:
                self._frame_pending = exc.pending_events
                raise
        self._frame_pending = ()

    def finish(self):
        if self.dispatcher is not None:
            self.dispatcher.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        failure = exc
        close_failure = None
        try:
            self.finish()
        except Exception as close_error:
            close_failure = close_error
            failure = failure or close_error
        if failure is None:
            return False
        if self.dispatcher is None:
            return False
        pending, seen = [], set()
        for item in (*self.dispatcher.pending_events, *self._frame_pending):
            key = (item.get("session_id"), item.get("event_id"))
            if key not in seen:
                pending.append(deepcopy(item))
                seen.add(key)
        # A command-line process has no durable in-memory owner after exit.
        # Return unresolved original envelopes on its machine-readable pipe;
        # callers may retain/retry them without a mandatory disk journal.
        if pending and not self.stdout_mirror:
            try:
                for item in pending:
                    write_jsonl(sys.stdout, item)
            except (OSError, ValueError):
                self._stdout_usable = False
                print("Pending event stdout is unavailable; use the in-process API to retain pending events.", file=sys.stderr)
        uncertain = getattr(failure, "delivery_uncertain", False)
        if isinstance(failure, EventEmissionError):
            uncertain = getattr(failure.cause, "delivery_uncertain", uncertain)
        uncertain = uncertain or getattr(close_failure, "delivery_uncertain", False)
        if pending:
            handoff = ("handed to stdout (or its explicit mirror)" if self._stdout_usable
                       else "kept in the exception only; stdout is unavailable")
            error = DeliveryError(f"Real-time delivery failed; {len(pending)} unconfirmed events {handoff}; "
                                  "automatic retry is disabled",
                                  pending_events=pending, delivery_uncertain=uncertain)
            raise error from failure
        if failure is not exc:
            raise failure
        return False
