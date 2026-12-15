"""In-memory capture API. Events are returned/pushed directly, never via files.

Each session owns OCR and bounded tracking state. Use one ordered producer per
session; callback/HTTP delivery is separate from the text recognition module.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
import json
import math
from numbers import Real
from pathlib import Path
from threading import RLock
from time import perf_counter
from types import SimpleNamespace

from .layout import group_messages
from .models import OCRBox
from .ocr_models import normalize_languages
from .protocol import event, timestamp, validate_timestamp
from .stability import ObservationGate
from .tracking import MessageTracker


def live_ocr_mode(fps, min_interval=0.0):
    # At low sampling rates a second read may miss the 3 s confirmation window.
    return "balanced" if fps >= 1 and min_interval <= 1 else "full"


@dataclass(frozen=True)
class CaptureConfig:
    session_id: str = "demo-001"
    ocr_languages: tuple[str, ...] = ("base",)
    scale: float = 2.0
    preprocess: str = "none"
    model_dir: Path | None = None
    max_missed_frames: int = 3
    max_gap_seconds: float = 10.0
    ocr_mode: str = "full"
    confirm_weak: bool = True

    def __post_init__(self):
        if not isinstance(self.session_id, str) or not self.session_id.strip():
            raise ValueError("session_id must be a nonempty string")
        try:
            self.session_id.encode("utf-8")
        except UnicodeError as exc:
            raise ValueError("session_id must contain valid UTF-8 text") from exc
        object.__setattr__(self, "ocr_languages", normalize_languages(self.ocr_languages))
        if self.ocr_mode not in ("full", "balanced"):
            raise ValueError("ocr_mode must be full or balanced")
        if not isinstance(self.confirm_weak, bool):
            raise ValueError("confirm_weak must be a boolean")
        if isinstance(self.scale, bool) or not isinstance(self.scale, Real) or not math.isfinite(self.scale) or not 0.5 <= self.scale <= 4:
            raise ValueError("scale must be finite and between 0.5 and 4")
        if isinstance(self.max_gap_seconds, bool) or not isinstance(self.max_gap_seconds, Real):
            raise ValueError("max_gap_seconds must be a finite positive number")
        if self.preprocess not in {"none", "clahe"}:
            raise ValueError("preprocess must be none or clahe")
        if self.model_dir is not None:
            object.__setattr__(self, "model_dir", Path(self.model_dir))
        # Reuse tracking option validation without loading OCR or accessing disk.
        MessageTracker(self.session_id, self.max_missed_frames, self.max_gap_seconds)


@dataclass(frozen=True)
class FrameResult:
    events: tuple[dict, ...]
    boxes: tuple[OCRBox, ...]
    observations: tuple
    timings_ms: dict
    tracking: dict
    ocr_reused: bool = False


@dataclass(frozen=True)
class _FrameCache:
    recognized_at: datetime
    geometry: tuple
    pixels: object
    boxes: tuple[OCRBox, ...]


def _capture_origin(metadata):
    capture = metadata.get("capture") if isinstance(metadata, dict) else None
    origin = capture.get("region") if isinstance(capture, dict) else None
    if isinstance(origin, dict):
        return tuple(origin.get(k) for k in ("device_idx", "output_idx", "output_name", "left", "top",
                                              "width", "height"))


def _cache_input(image, region, frame_top, metadata):
    """Compare only the raw pixels passed to OCR, never a hash or resized proxy."""
    pixels = image
    crop = None
    if region:
        x, y, w, h = crop = tuple(region[k] for k in ("left", "top", "width", "height"))
        # Leave invalid crops for preprocess() to reject; slicing alone clips them.
        if min(x, y) < 0 or min(w, h) <= 0 or x+w > image.shape[1] or y+h > image.shape[0]:
            return None, None
        pixels = image[y:y+h, x:x+w]
    # In live mode the image is already cropped. Distinguish identical pixels
    # from different displays or desktop positions even when local boxes match.
    return pixels, (image.shape, crop, frame_top, _capture_origin(metadata))


class EventEmissionError(RuntimeError):
    """The current and remaining frame events were not accepted by the sink."""
    def __init__(self, pending_events, cause):
        self.pending_events = tuple(deepcopy(tuple(pending_events)))
        self.cause = cause
        self.cleanup_error = None
        super().__init__(f"event callback failed ({type(cause).__name__}); "
                         f"{len(self.pending_events)} frame events remain unsubmitted")


def emit_events(events, on_event):
    """Call a sink in order. Return means accepted, not necessarily HTTP-ACKed."""
    if not callable(on_event):
        raise TypeError("on_event must be callable")
    events = tuple(events)
    for index, item in enumerate(events):
        try:
            on_event(deepcopy(item))
        except Exception as exc:
            raise EventEmissionError(events[index:], exc) from exc
    return len(events)


def _captured_at(value):
    if value is None:
        return timestamp()
    if not isinstance(value, str):
        raise ValueError("captured_at must be a timezone ISO 8601 string or None")
    return validate_timestamp(value)


def _json_metadata(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("metadata must be a JSON object")
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("metadata must contain UTF-8 JSON values without NaN or infinity") from exc
    return deepcopy(value)


class CaptureSession:
    _MAX_CACHE_BYTES = 4 * 1024 * 1024
    _REFRESH_SECONDS = 10.0

    def __init__(self, config=None):
        self.config = config or CaptureConfig()
        if not isinstance(self.config, CaptureConfig):
            raise TypeError("config must be CaptureConfig")
        self.tracker = MessageTracker(self.config.session_id, self.config.max_missed_frames,
                                      self.config.max_gap_seconds)
        self._engine = None
        self._frame_cache = None
        self._ocr_stats = {}
        self._stability = ObservationGate(self.config.max_gap_seconds)
        self._last_geometry = None
        self._visibility_epoch = 0
        self._lock = RLock()
        self.closed = False

    @property
    def confirmation_pending(self):
        return self._stability.pending

    @property
    def stability_stats(self):
        return dict(self._stability.stats)

    @property
    def ocr_stats(self):
        return deepcopy(self._ocr_stats)

    def _check_open(self):
        if self.closed:
            raise RuntimeError("capture session is closed")

    def process_boxes(self, boxes, captured_at=None, *, source="fixture", frame_width=None,
                      frame_top=0.0, metadata=None):
        """Observe existing boxes. Default fixture is pipeline-only validation."""
        return self._process_boxes(boxes, captured_at, source=source, frame_width=frame_width,
                                   frame_top=frame_top, metadata=metadata, geometry=None)

    def _process_boxes(self, boxes, captured_at, *, source, frame_width, frame_top, metadata, geometry):
        with self._lock:
            self._check_open()
            # Explicit calls interrupt image continuity. process_frame() commits
            # its own next cache only after layout and tracking have succeeded.
            self._frame_cache = None
            self._ocr_stats = {}
            captured_at = _captured_at(captured_at)
            # Reject untransportable caller values before advancing tracking.
            extra = _json_metadata(metadata)
            if frame_width is not None:
                if isinstance(frame_width, bool) or not isinstance(frame_width, Real):
                    raise ValueError("frame_width must be a positive finite right edge or null")
                frame_width = float(frame_width)
            if isinstance(frame_top, bool) or not isinstance(frame_top, Real):
                raise ValueError("frame_top must be finite")
            frame_top = float(frame_top)
            boxes = deepcopy(tuple(boxes))
            for box in boxes:
                if (not isinstance(box, OCRBox) or not isinstance(box.text, str) or len(box.bbox) != 4
                        or not all(isinstance(v, Real) and not isinstance(v, bool) and math.isfinite(v) for v in box.bbox)
                        or box.bbox[2] <= box.bbox[0] or box.bbox[3] <= box.bbox[1]):
                    raise ValueError("boxes must contain OCRBox with finite positive geometry and text")
                if box.confidence is not None and (isinstance(box.confidence, bool)
                        or not isinstance(box.confidence, Real)
                        or not math.isfinite(box.confidence) or not 0 <= box.confidence <= 1):
                    raise ValueError("OCR confidence must be in [0,1] or null")
                box.text.encode("utf-8")
                box.metadata = _json_metadata(box.metadata)
                box.bbox = tuple(float(v) for v in box.bbox)
                if box.confidence is not None:
                    box.confidence = float(box.confidence)
            begin = perf_counter()
            observations = group_messages(list(boxes), frame_width=frame_width)
            for observation in observations:
                observation.metadata.update(deepcopy(extra))
                observation.metadata["bbox"] = list(observation.bbox)
                if isinstance(extra.get("capture"), dict):
                    rect = extra["capture"]["region"]
                    observation.metadata["coordinate_space"] = "capture_region_pixels"
                    observation.metadata["output_bbox"] = [observation.bbox[0]+rect["left"],
                                                           observation.bbox[1]+rect["top"],
                                                           observation.bbox[2]+rect["left"],
                                                           observation.bbox[3]+rect["top"]]
                _json_metadata(observation.metadata)
            laid_out = perf_counter()
            reset_region = False
            if self.config.ocr_mode == "balanced":
                self.tracker.validate_frame(captured_at, source, frame_top)
                if geometry is None:
                    geometry = (frame_width, frame_top, _capture_origin(extra))
                reset_region = self._last_geometry is not None and self._last_geometry != geometry
                if reset_region or source != "ocr":
                    self._stability.clear()
                self._last_geometry = geometry
                if source == "ocr" and self.config.confirm_weak:
                    observations = self._stability.filter(observations, captured_at)
            capture = extra.get("capture")
            epoch = capture.get("visibility_epoch", 0) if isinstance(capture, dict) else 0
            resumed = source == "ocr" and type(epoch) is int and epoch > self._visibility_epoch
            payloads = self.tracker.observe(observations, captured_at, source, frame_top=frame_top,
                                            reset_region=reset_region, resumed=resumed)
            self._visibility_epoch = epoch if type(epoch) is int and epoch >= 0 else 0
            tracked = perf_counter()
            events = tuple(event(payload, self.config.session_id) for payload in payloads)
            finished = perf_counter()
            return deepcopy(FrameResult(events, boxes, tuple(self.tracker.current_observations),
                                         {"layout_ms": (laid_out-begin)*1000,
                                          "tracking_ms": (tracked-laid_out)*1000,
                                          "event_ms": (finished-tracked)*1000}, dict(self.tracker.frame_info)))

    def process_frame(self, image, captured_at=None, *, region=None, metadata=None, frame_top=0.0):
        """Recognize a caller-owned uint8 image; return v1 events immediately.

        No image/result file is read or written. OCR weights may be loaded from
        their model cache; prepare them before production to avoid downloading.
        """
        from .ocr import RapidCPU, preprocess
        with self._lock:
            self._check_open()
            previous, self._frame_cache = self._frame_cache, None
            self._ocr_stats = {}
            captured_at = _captured_at(captured_at)
            begin = perf_counter()
            pixels, geometry, reused = None, None, False
            if self.config.ocr_mode == "balanced":
                import numpy as np
                now = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
                pixels, geometry = _cache_input(image, region, frame_top, metadata)
                reused = (previous is not None and pixels is not None and not self.confirmation_pending
                          and previous.geometry == geometry
                          and 0 <= (now-previous.recognized_at).total_seconds() < self._REFRESH_SECONDS
                          and previous.pixels.shape == pixels.shape and previous.pixels.dtype == pixels.dtype
                          and np.array_equal(previous.pixels, pixels))
            init_ms = 0.0
            if reused:
                boxes = previous.boxes
                processed = recognized = perf_counter()
            else:
                previous = None
                prepared, scales, offset = preprocess(image, self.config.scale, self.config.preprocess, region)
                processed = perf_counter()
                if self._engine is None:
                    options = {"balanced": True} if self.config.ocr_mode == "balanced" else {}
                    self._engine = RapidCPU(self.config.model_dir, languages=self.config.ocr_languages, **options)
                    init_ms = (perf_counter()-processed)*1000
                boxes = self._engine.recognize(prepared, scales, offset)
                recognized = perf_counter()
            width = region["left"]+region["width"] if region else image.shape[1]
            top = region["top"] if region else frame_top
            result = self._process_boxes(boxes, captured_at, source="ocr", frame_width=width,
                                         frame_top=top, metadata=metadata, geometry=geometry)
            if reused:
                # Do not reset the refresh deadline on a hit.
                self._frame_cache = previous
                result = replace(result, ocr_reused=True)
            else:
                stats = getattr(self._engine, "last_stats", None)
                self._ocr_stats = deepcopy(stats) if isinstance(stats, dict) else {}
                if pixels is not None and pixels.nbytes <= self._MAX_CACHE_BYTES and not self.confirmation_pending:
                    owned = np.array(pixels, copy=True, order="C")
                    owned.setflags(write=False)
                    self._frame_cache = _FrameCache(now, geometry, owned, deepcopy(result.boxes))
            result.timings_ms.update({"preprocess_ms": (processed-begin)*1000,
                                      "ocr_ms": (recognized-processed)*1000,
                                      "engine_init_ms": init_ms,
                                      "total_ms": (perf_counter()-begin)*1000})
            return result

    def close(self):
        with self._lock:
            self._engine = None
            self._frame_cache = None
            self._last_geometry = None
            self._ocr_stats = {}
            self._stability.clear()
            self.closed = True

    def __enter__(self):
        self._check_open()
        return self

    def __exit__(self, *args):
        self.close()


def run_live(region, on_event, *, config=None, stop=None, fps=2.0, duration=0.0,
             max_frames=0, sampling="adaptive", refresh_seconds=2.0, ocr_interval=0.1,
             capture_timeout=5.0, on_frame=None, source_factory=None):
    """Blocking callback API; accept an in-memory region and never create files.

    To decouple slow HTTP/translation, pass an OrderedEventDispatcher as on_event.
    Caller owns that dispatcher's flush/close and the host's signal handlers.
    """
    from .adaptive import AdaptiveLiveFrames, build_gate
    from .live import GracefulStop, LiveFrames, validate_options
    from .region import validate_region
    if not callable(on_event) or (on_frame is not None and not callable(on_frame)):
        raise TypeError("on_event and optional on_frame must be callable")
    if sampling not in {"all", "adaptive"}:
        raise ValueError("sampling must be all or adaptive")
    region = validate_region(deepcopy(region))
    stop = stop or GracefulStop()
    args = SimpleNamespace(region=region, fps=fps, duration=duration, max_frames=max_frames,
                           capture_timeout=capture_timeout, save_frames=None,
                           refresh_seconds=refresh_seconds, ocr_interval=ocr_interval)
    validate_options(args)
    if sampling == "adaptive":
        build_gate(args)
    frames = (AdaptiveLiveFrames if sampling == "adaptive" else LiveFrames)(
        args, stop=stop, source_factory=source_factory)
    iterator = iter(frames)
    count, submitted = 0, 0
    default = live_ocr_mode(fps, ocr_interval if sampling == "adaptive" else 0)
    if config is None:
        config = CaptureConfig(ocr_mode=default)
    elif isinstance(config, CaptureConfig) and default == "full":
        config = replace(config, confirm_weak=False)
    with CaptureSession(config) as session:
        failure = None
        try:
            for index, frame in enumerate(iterator):
                metadata = {"frame_index": index, "image": None,
                            "coordinate_space": "capture_region_pixels", "capture": frame["capture"]}
                if "sampling" in frame:
                    metadata["sampling"] = frame["sampling"]
                result = session.process_frame(frame["_pixels"], frame["captured_at"], metadata=metadata)
                submitted += emit_events(result.events, on_event)
                count += 1
                if on_frame is not None:
                    on_frame(result)
                if hasattr(frames, "ack"):
                    frames.ack(frame, confirm=session.confirmation_pending)
        except BaseException as exc:
            failure = exc
            raise
        finally:
            try:
                iterator.close()
            except Exception as cleanup_error:
                if failure is None:
                    raise
                # A device cleanup error must not hide the recognized events
                # retained by EventEmissionError or the original failure.
                failure.cleanup_error = cleanup_error
                failure.add_note(f"Capture cleanup also failed ({type(cleanup_error).__name__})")
    return {"processed_frames": count, "submitted_events": submitted,
            "live": deepcopy(frames.summary), "tracking": dict(session.tracker.stats),
            "ocr_mode": session.config.ocr_mode, "stability": session.stability_stats}
