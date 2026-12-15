"""Private stdin controls for a single, explicitly selected desktop session.

The manager sends a validated region on the first line. Thereafter it can only
pause or resume this same region. EOF is a stop request, even if the owner
crashed. stdout remains exclusively the v1 observation stream.
"""
import json
import os
import sys
from threading import Event, Thread

from .region import validate_region
from .visibility import BLOCKED


def _owner_pipe():
    # Don't hold a buffered stdin lock on a daemon thread during interpreter exit.
    return os.fdopen(os.dup(sys.stdin.fileno()), "rb", buffering=0)


def watch_picker():
    """Discard the in-memory screenshot if the desktop manager exits."""
    pipe = _owner_pipe()

    def watch():
        with pipe:
            pipe.read(1)
        os._exit(0)  # Private selector process, no files or pending events.

    Thread(target=watch, name="picker-owner", daemon=True).start()


class LiveControl:
    def __init__(self, stop):
        self.stop = stop
        self.paused = Event()
        self._status = None

    def connect(self):
        pipe = _owner_pipe()
        try:
            line = pipe.readline(8192)
            if not line.endswith(b"\n"):
                raise ValueError("Missing managed region")
            region = validate_region(json.loads(line))
            if "target_window" not in region:
                raise ValueError("Managed session requires a pinned window")
            Thread(target=self._watch, args=(pipe,), name="capture-owner", daemon=True).start()
            return region
        except BaseException:
            pipe.close()
            raise

    def _watch(self, pipe):
        try:
            with pipe:
                while True:
                    action = pipe.read(1)
                    if action == b"P":
                        self.paused.set()
                    elif action == b"R":
                        self.paused.clear()
                    else:
                        break
        finally:
            self.stop.request("owner_closed")

    def _report(self, status):
        if status != self._status:
            self._status = status
            print("MIX_CAPTURE:" + status, file=sys.stderr, flush=True)

    def grab(self, guard):
        # Acknowledge from the producer itself, between grabs. Never let the
        # picker open while a native grab for the old session is outstanding.
        if self.paused.is_set():
            guard.pause()
            self._report("paused")
            return BLOCKED
        frame = guard.grab()
        if frame is BLOCKED:
            self._report("blocked")
        elif frame is not None:
            self._report("capturing")
        return frame
