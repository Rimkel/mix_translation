"""Single-slot raw capture buffer. Recognized events never enter this buffer."""
from contextlib import contextmanager
from threading import Condition, Event, Thread
from time import monotonic, perf_counter
import sys

from .change import ChangeDetector
from .live import FrameArchive, GracefulStop, TimingSummary, validate_options
from .protocol import timestamp
from .region import load_region, validate_region
from .sampling import SamplingGate
from .stdio import diagnostic_stdout, stdout_routing
from .visibility import BLOCKED, VISIBILITY_POLL_SECONDS, VisibleCapture


def build_gate(args):
    return SamplingGate(
        detector=ChangeDetector(pixel_threshold=getattr(args, "pixel_threshold", 18),
                                change_ratio=getattr(args, "change_ratio", 0.001),
                                tile_size=getattr(args, "tile_size", 16),
                                tile_ratio=getattr(args, "tile_ratio", 0.03)),
        refresh_seconds=getattr(args, "refresh_seconds", 2.0),
        min_interval=getattr(args, "ocr_interval", 0.1))


@contextmanager
def _capture_apartment(enabled):
    """Create/release native COM objects in their owning capture thread."""
    if not enabled or sys.platform != "win32":
        yield
        return
    import comtypes
    comtypes.CoInitialize()
    try:
        yield
    finally:
        comtypes.CoUninitialize()


class AdaptiveLiveFrames:
    """Producer owns DXcam; consumer gates the newest raw frame after ACK.

    ack(frame) must follow complete OCR/event export. External stop discards only
    pending raw frames; natural max_frames/duration drains the newest pending
    frame. A producer error is delivered after that last successful frame.
    """
    def __init__(self, args, stop=None, source_factory=None):
        validate_options(args)
        self.args, self.stop, self.source_factory = args, stop or GracefulStop(), source_factory
        self.gate = build_gate(args)
        self._condition = Condition()
        self._shutdown = Event()
        self._finished = Event()
        self._worker = None
        self._pending = self._inflight = None
        self._error = None
        self._closed = False
        self._capture_timings = TimingSummary()
        self._detector_timings = TimingSummary()
        self.summary = {"capture_mode": "adaptive_latest", "target_fps": args.fps,
                        "captured_frames": 0, "processed_frames": 0, "empty_polls": 0,
                        "overwritten_frames": 0, "skipped_frames": 0, "discarded_on_stop": 0,
                        "pending_peak": 0, "stop_reason": None, "worker_alive": False}

    @property
    def worker_alive(self):
        return self._worker is not None and self._worker.is_alive()

    def wait_finished(self, timeout=None):
        return self._finished.wait(timeout)

    def _wait(self, seconds):
        deadline = monotonic()+max(0, seconds)
        while not self._shutdown.is_set() and not self.stop.requested:
            remaining = deadline-monotonic()
            if remaining <= 0:
                break
            self._shutdown.wait(min(remaining, 0.05))

    def _produce(self):
        from .screen import DXcamSource
        import numpy as np
        started = last_success = next_due = monotonic()
        archive = None
        try:
            with diagnostic_stdout(), _capture_apartment(self.source_factory is None):
                region = load_region(self.args.region)
                factory = self.source_factory or DXcamSource
                with factory(device_idx=region["device_idx"], output_idx=region["output_idx"]) as source:
                    region = validate_region(region, source.info)
                    capture_area = VisibleCapture(source, region, self.summary)
                    control = getattr(self.args, "control", None)
                    self.summary["output_info"] = source.info
                    if self.args.save_frames:
                        archive = FrameArchive(self.args.save_frames, capture_area.region, source.info)
                    while not self._shutdown.is_set() and not self.stop.requested:
                        now = monotonic()
                        if self.args.max_frames and self.summary["captured_frames"] >= self.args.max_frames:
                            self.summary["stop_reason"] = "max_frames"
                            break
                        if self.args.duration and now-started >= self.args.duration:
                            self.summary["stop_reason"] = "duration"
                            break
                        if now < next_due:
                            delay = next_due-now
                            if self.args.duration:
                                delay = min(delay, self.args.duration-(now-started))
                            self._wait(delay)
                            continue
                        begin = perf_counter()
                        image = control.grab(capture_area) if control else capture_area.grab()
                        captured_at = timestamp()
                        capture_ms = (perf_counter()-begin)*1000
                        now = monotonic()
                        if image is BLOCKED:
                            next_due = now + VISIBILITY_POLL_SECONDS
                            last_success = None
                            continue
                        if image is None:
                            if last_success is None:
                                last_success = now
                            self._capture_timings.add({"capture_ms": capture_ms, "archive_ms": 0.0})
                            self.summary["empty_polls"] += 1
                            if now-last_success >= self.args.capture_timeout:
                                raise RuntimeError("No DXcam frame within capture-timeout; check unlocked desktop/display access")
                            self._wait(0.05)
                            continue
                        last_success = now
                        # Own the pending pixels even if a test/alternate backend
                        # reuses its own array on the next call.
                        image = np.array(image, copy=True, order="C")
                        capture = capture_area.metadata("adaptive_latest")
                        index = self.summary["captured_frames"]
                        path, archive_ms = None, 0.0
                        if archive:
                            begin = perf_counter()
                            path = archive.append(index, image, captured_at, capture)
                            archive_ms = (perf_counter()-begin)*1000
                        frame = {"image": path, "_pixels": image, "captured_at": captured_at,
                                 "capture_ms": capture_ms, "archive_ms": archive_ms, "capture": capture,
                                 "capture_index": index, "_published_at": monotonic()}
                        self._capture_timings.add({"capture_ms": capture_ms, "archive_ms": archive_ms})
                        with self._condition:
                            if self._pending is not None:
                                self.summary["overwritten_frames"] += 1
                            self._pending = frame
                            self.summary["captured_frames"] += 1
                            self.summary["pending_peak"] = 1
                            self._condition.notify_all()
                        next_due = now+1/self.args.fps
        except BaseException as exc:
            self._error = exc
            self.summary["stop_reason"] = "error"
        finally:
            try:
                if archive:
                    archive.close()
            finally:
                self.summary["elapsed_seconds"] = monotonic()-started
                self._finished.set()
                with self._condition:
                    self._condition.notify_all()

    def ack(self, frame, *, confirm=False):
        if self._inflight is not frame:
            raise ValueError("ack must reference the current unacknowledged OCR frame")
        self.gate.ack(frame["_pixels"], monotonic(), confirm=confirm)
        self.summary["processed_frames"] += 1
        self._inflight = None

    def __iter__(self):
        if self._worker is not None or self._closed:
            raise RuntimeError("adaptive frame stream can only be consumed once")
        with stdout_routing():
            self._worker = Thread(target=self._produce, name="chat-capture-producer", daemon=True)
            self._worker.start()
            self.summary["worker_alive"] = True
            try:
                while True:
                    if self._inflight is not None:
                        raise RuntimeError("finish OCR/export and ack the current frame before requesting another")
                    if self.stop.requested or self._shutdown.is_set():
                        self.summary["stop_reason"] = self.stop.reason or "consumer_closed"
                        break
                    with self._condition:
                        while self._pending is None and not self._finished.is_set() and not self.stop.requested:
                            self._condition.wait(0.05)
                        frame, self._pending = self._pending, None
                    if self.stop.requested:
                        if frame is not None:
                            self.summary["discarded_on_stop"] += 1
                        continue
                    if frame is None:
                        if self._finished.is_set():
                            if self._error is not None:
                                raise RuntimeError(f"capture producer failed: {self._error}") from self._error
                            break
                        continue
                    begin = perf_counter()
                    decision = self.gate.decide(frame["_pixels"], monotonic())
                    detector_ms = (perf_counter()-begin)*1000
                    self._detector_timings.add({"detector_ms": detector_ms})
                    if not decision["process"]:
                        if decision["reason"] == "rate_limit":
                            # Keep the newest raw candidate through cooldown,
                            # including natural end; future grabs can replace it.
                            with self._condition:
                                if self._pending is None:
                                    self._pending = frame
                                else:
                                    self.summary["overwritten_frames"] += 1
                            self._wait(min(0.05, max(0.001, self.gate.min_interval)))
                            continue
                        self.summary["skipped_frames"] += 1
                        continue
                    frame["sampling"] = {**decision, "capture_index": frame["capture_index"],
                                         "detector_ms": detector_ms,
                                         "queue_age_ms": (monotonic()-frame["_published_at"])*1000}
                    self._inflight = frame
                    yield frame
            finally:
                self.close()

    def close(self):
        self._shutdown.set()
        with self._condition:
            self._condition.notify_all()
        if self._worker is not None:
            self._worker.join(timeout=5)
        self.summary["worker_alive"] = self.worker_alive
        if self.worker_alive:
            raise RuntimeError("capture worker did not stop within 5 seconds; desktop driver may be blocked")
        if not self._closed:
            with self._condition:
                if self._pending is not None:
                    self.summary["discarded_on_stop"] += 1
                    self._pending = None
            self.summary["sampling"] = dict(self.gate.stats)
            self.summary["capture_timings_ms"] = self._capture_timings.summary()
            self.summary["detector_timings_ms"] = self._detector_timings.summary()
            self.summary["stop_reason"] = self.summary["stop_reason"] or self.stop.reason or "consumer_closed"
            self._closed = True
