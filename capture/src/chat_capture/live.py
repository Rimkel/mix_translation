"""Synchronous live frames: capture -> OCR/export, with no event-dropping queue."""
from contextlib import contextmanager
from pathlib import Path
import json
import math
import signal
import sys
from threading import Event, current_thread, main_thread
from time import monotonic, perf_counter

from .protocol import timestamp, write_jsonl
from .visibility import BLOCKED, VISIBILITY_POLL_SECONDS, VisibleCapture


class GracefulStop:
    def __init__(self):
        self._event = Event()
        self.reason = None

    @property
    def requested(self):
        return self._event.is_set()

    def request(self, reason="requested"):
        self.reason = self.reason or reason
        self._event.set()

    def wait(self, seconds):
        self._event.wait(max(0, seconds))

    @contextmanager
    def signals(self):
        if current_thread() is not main_thread():
            yield self
            return
        previous = signal.getsignal(signal.SIGINT)

        def request_stop(signum, frame):
            self.request("ctrl_c")
            print("Stop requested; finishing OCR and exporting the current frame.", file=sys.stderr)

        signal.signal(signal.SIGINT, request_stop)
        try:
            yield self
        finally:
            signal.signal(signal.SIGINT, previous)


def validate_options(args):
    if not math.isfinite(args.fps) or not 0.1 <= args.fps <= 60:
        raise ValueError("fps must be finite and between 0.1 and 60")
    if not math.isfinite(args.duration) or args.duration < 0:
        raise ValueError("duration must be finite and nonnegative (0 = unlimited)")
    if isinstance(args.max_frames, bool) or not isinstance(args.max_frames, int) or args.max_frames < 0:
        raise ValueError("max-frames must be a nonnegative integer (0 = unlimited)")
    if not math.isfinite(args.capture_timeout) or args.capture_timeout <= 0:
        raise ValueError("capture-timeout must be positive and finite")


class TimingSummary:
    """Constant-memory timing aggregates, including unlimited live sessions."""
    def __init__(self):
        self.count = 0
        self.values = {}

    def add(self, timing):
        self.count += 1
        for key, value in timing.items():
            entry = self.values.setdefault(key, {"sum": 0.0, "max": 0.0})
            entry["sum"] += value
            entry["max"] = max(entry["max"], value)

    def summary(self):
        return {key: {**value, "mean": value["sum"]/self.count} for key, value in self.values.items()}


class FrameArchive:
    """Append-only frame list plus PNGs, directly replayable via manifest.json."""
    def __init__(self, path, region, output_info):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=False)
        self.frames = (self.path / "frames.jsonl").open("x", encoding="utf-8", newline="\n")
        try:
            manifest = {"frame_list": "frames.jsonl", "source": "live_dxcam",
                        "started_at": timestamp(), "capture_region": region, "output_info": output_info}
            (self.path / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        except BaseException:
            self.frames.close()
            raise

    def append(self, index, image, captured_at, capture):
        import cv2
        name = f"frame_{index:08d}.png"
        path = self.path / name
        ok, encoded = cv2.imencode(".png", image)
        if not ok:
            raise RuntimeError("cannot encode captured frame")
        with path.open("xb") as stream:
            stream.write(encoded.tobytes())
        write_jsonl(self.frames, {"image": name, "captured_at": captured_at, "capture": capture})
        return path.resolve()

    def close(self):
        self.frames.close()


class LiveFrames:
    """One real grab for each frame processed; no capture background thread.

    Limits are soft: current-frame OCR/export completes before stop is observed.
    source_factory/clock/wait are dependency seams for pipeline-only tests.
    """
    def __init__(self, args, stop=None, source_factory=None, clock=None, wait=None):
        validate_options(args)
        self.args = args
        self.stop = stop or GracefulStop()
        self.source_factory = source_factory
        self.clock = clock or monotonic
        self.wait = wait or self.stop.wait
        self.summary = {"captured_frames": 0, "empty_polls": 0, "stop_reason": None,
                        "capture_mode": "synchronous", "target_fps": args.fps}

    def __iter__(self):
        from .region import load_region, validate_region
        from .screen import DXcamSource
        region = load_region(self.args.region)
        factory = self.source_factory or DXcamSource
        archive = None
        started = self.clock()
        last_success, next_due = started, started
        try:
            with factory(device_idx=region["device_idx"], output_idx=region["output_idx"]) as source:
                region = validate_region(region, source.info)
                capture_area = VisibleCapture(source, region, self.summary)
                self.summary["output_info"] = source.info
                if self.args.save_frames:
                    archive = FrameArchive(self.args.save_frames, capture_area.region, source.info)
                while True:
                    if self.stop.requested:
                        self.summary["stop_reason"] = self.stop.reason
                        break
                    if self.args.max_frames and self.summary["captured_frames"] >= self.args.max_frames:
                        self.summary["stop_reason"] = "max_frames"
                        break
                    now = self.clock()
                    if self.args.duration and now-started >= self.args.duration:
                        self.summary["stop_reason"] = "duration"
                        break
                    if now < next_due:
                        delay = next_due-now
                        if self.args.duration:
                            delay = min(delay, max(0, self.args.duration-(now-started)))
                        self.wait(delay)
                        continue
                    capture_start = perf_counter()
                    image = capture_area.grab()
                    captured_at = timestamp()
                    capture_ms = (perf_counter()-capture_start)*1000
                    now = self.clock()
                    if image is BLOCKED:
                        next_due = now + VISIBILITY_POLL_SECONDS
                        last_success = None
                        continue
                    if image is None:
                        if last_success is None:
                            last_success = now
                        self.summary["empty_polls"] += 1
                        if now-last_success >= self.args.capture_timeout:
                            raise RuntimeError("No DXcam frame within capture-timeout; check unlocked desktop/display access")
                        self.wait(min(0.05, 1/self.args.fps))
                        continue
                    last_success = now
                    capture = capture_area.metadata("synchronous")
                    image_path, archive_ms = None, 0.0
                    if archive:
                        archive_start = perf_counter()
                        image_path = archive.append(self.summary["captured_frames"], image, captured_at, capture)
                        archive_ms = (perf_counter()-archive_start)*1000
                    self.summary["captured_frames"] += 1
                    next_due = now+1/self.args.fps
                    yield {"image": image_path, "_pixels": image, "captured_at": captured_at,
                           "capture_ms": capture_ms, "archive_ms": archive_ms, "capture": capture}
        except GeneratorExit:
            self.summary["stop_reason"] = self.summary["stop_reason"] or "consumer_closed"
            raise
        except BaseException:
            self.summary["stop_reason"] = "error"
            raise
        finally:
            if archive:
                archive.close()
            self.summary["elapsed_seconds"] = self.clock()-started
