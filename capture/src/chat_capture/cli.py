"""Live capture and replay CLI. stdout is JSON; diagnostics use stderr."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime
from importlib.metadata import version, PackageNotFoundError
import json
import math
from pathlib import Path
import platform
import sys
from time import perf_counter

from .evaluation import evaluate_frame, evaluate_tracking, summarize_events
from .models import OCRBox
from .protocol import timestamp, validate_timestamp, write_jsonl
from .live import GracefulStop, LiveFrames, TimingSummary, validate_options
from .adaptive import AdaptiveLiveFrames, build_gate
from .ocr_models import normalize_languages
from .api import CaptureConfig, CaptureSession, live_ocr_mode
from .cli_delivery import DeliveryRoute


def load_json(path):
    with Path(path).open(encoding="utf-8") as f:
        return json.load(f)


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as f:
        for line_number, line in enumerate(f, 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except ValueError as exc:
                    raise ValueError(f"{path}:{line_number}: {exc}") from exc


def _frames(args):
    if args.command == "fixture":
        for frame in read_jsonl(args.path):
            yield {**frame, "image": None}
    elif args.command == "replay":
        manifest = load_json(args.path)
        if "frame_list" in manifest:
            frames = read_jsonl(args.path.parent / manifest["frame_list"])
        elif manifest.get("frames"):
            frames = manifest["frames"]
        else:
            raise ValueError("manifest.frames must be a non-empty array")
        for frame in frames:
            yield {**frame, "image": (args.path.parent / frame["image"]).resolve()}
    else:
        for path in args.images:
            yield {"image": path}


def _open_output(stack, path):
    if str(path) == "-":
        return sys.stdout
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Avoid accidental overwrite of replay inputs, annotations or earlier runs.
    return stack.enter_context(path.open("x", encoding="utf-8", newline="\n"))


def _fixture_boxes(frame):
    boxes = []
    for box in frame["boxes"]:
        bbox = tuple(float(x) for x in box["bbox"])
        score = box.get("confidence")
        if len(bbox) != 4 or not all(math.isfinite(x) for x in bbox) or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
            raise ValueError("fixture bbox must be finite left,top,right,bottom")
        if score is not None and (not math.isfinite(score) or not 0 <= score <= 1):
            raise ValueError("fixture confidence must be in [0,1] or null")
        boxes.append(OCRBox(box["text"], bbox, score))
    return boxes


def run(args, stop=None):
    with DeliveryRoute(args) as route:
        return _run_pipeline(args, stop, route)


def _run_pipeline(args, stop, route):
    mode = getattr(args, "sampling", "all") or "all"
    interval = getattr(args, "ocr_interval", 0.1) if mode == "adaptive" else 0
    default_mode = live_ocr_mode(getattr(args, "fps", 2), interval) if args.command == "live" else "full"
    ocr_mode = getattr(args, "ocr_mode", None) or default_mode
    session = CaptureSession(CaptureConfig(session_id=args.session_id,
                                          ocr_mode=ocr_mode,
                                          confirm_weak=interval <= 1 and (args.command != "live" or default_mode == "balanced"),
                                          ocr_languages=getattr(args, "ocr_languages", ("base",)),
                                          scale=args.scale, preprocess=args.preprocess, model_dir=args.model_dir,
                                          max_missed_frames=args.max_missed_frames, max_gap_seconds=args.max_gap_seconds))
    tracker = session.tracker
    init_ms = 0.0
    ocr_calls = reused_frames = 0
    timings = TimingSummary()
    skipped_timings = TimingSummary()
    source = "fixture" if args.command == "fixture" else "ocr"
    region = load_json(args.region) if args.region and args.command != "live" else None
    if mode == "adaptive" and args.command == "fixture":
        raise ValueError("adaptive sampling requires pixels; use image, replay or live")
    gate = build_gate(args) if mode == "adaptive" and args.command != "live" else None
    if args.command == "live":
        frame_stream = (AdaptiveLiveFrames if mode == "adaptive" else LiveFrames)(args, stop=stop)
    else:
        frame_stream = _frames(args)
    with ExitStack() as stack:
        stack.callback(session.close)
        output = _open_output(stack, route.output_path) if route.output_path is not None else None
        metrics = _open_output(stack, args.metrics) if args.metrics else None
        trace = _open_output(stack, args.trace) if args.trace else None
        frame_iterator = iter(frame_stream)
        stack.callback(frame_iterator.close)
        for index, frame in enumerate(frame_iterator):
            start = perf_counter()
            captured_at = validate_timestamp(frame.get("captured_at") or timestamp())
            if source == "ocr":
                from .ocr import read_image
                image = frame["_pixels"] if "_pixels" in frame else read_image(Path(frame["image"]))
                loaded = perf_counter()
                if gate is not None:
                    begin_detect = perf_counter()
                    sample_time = datetime.fromisoformat(captured_at.replace("Z", "+00:00")).timestamp()
                    sample = image
                    if region or image.ndim != 3 or image.shape[2] != 3:
                        from .ocr import preprocess
                        sample, _, _ = preprocess(image, scale=1, region=region)
                    decision = gate.decide(sample, sample_time)
                    frame["sampling"] = {**decision, "capture_index": index,
                                         "detector_ms": (perf_counter()-begin_detect)*1000}
                    if not decision["process"]:
                        skipped_timing = {"capture_ms": (loaded-start)*1000,
                                          "detector_ms": frame["sampling"]["detector_ms"],
                                          "total_ms": (perf_counter()-start)*1000}
                        skipped_timings.add(skipped_timing)
                        skipped = {"record_type": "sample", "frame_index": index, "source": source,
                                   "captured_at": captured_at, "image": str(frame["image"]),
                                   "sampling": frame["sampling"], "ocr_calls": 0, "exported_events": 0,
                                   "timings_ms": skipped_timing}
                        if metrics:
                            write_jsonl(metrics, skipped)
                        if trace:
                            write_jsonl(trace, skipped)
                        continue
            else:
                boxes = _fixture_boxes(frame)
                loaded = perf_counter()
            frame_right = ((region["left"]+region["width"] if region else image.shape[1])
                           if source == "ocr" else frame.get("frame_width"))
            extra = {"frame_index": index, "image": str(frame["image"]) if frame["image"] else None,
                     "coordinate_space": "source_image_pixels"}
            for key in ("sampling", "capture"):
                if key in frame:
                    extra[key] = frame[key]
            frame_top = region["top"] if source == "ocr" and region else frame.get("frame_top", 0.0)
            if source == "ocr":
                result = session.process_frame(image, captured_at, region=region, frame_top=frame_top, metadata=extra)
                boxes = result.boxes
                init_ms += result.timings_ms["engine_init_ms"]
                reused_frames += int(result.ocr_reused)
                ocr_calls += int(not result.ocr_reused)
            else:
                result = session.process_boxes(boxes, captured_at, source=source, frame_width=frame_right,
                                               frame_top=frame_top, metadata=extra)
            observations = result.observations
            tracked = perf_counter()
            # Flush every recognized event. Failure returns non-zero; completed
            # events remain in the output, and are never silently discarded.
            route.emit(result.events, output)
            exported = perf_counter()
            timing = {
                "capture_ms": frame.get("capture_ms", (loaded-start)*1000),
                "preprocess_ms": result.timings_ms.get("preprocess_ms", 0),
                "ocr_ms": result.timings_ms.get("ocr_ms", 0),
                "layout_ms": result.timings_ms["layout_ms"],
                "tracking_ms": result.timings_ms["tracking_ms"],
                "event_ms": result.timings_ms["event_ms"],
                "export_ms": (exported-tracked)*1000,
                "total_ms": (exported-start)*1000 + frame.get("capture_ms", 0) + frame.get("archive_ms", 0)
                            + (frame.get("sampling", {}).get("detector_ms", 0) if args.command == "live" else 0),
            }
            if args.command == "live":
                timing["archive_ms"] = frame.get("archive_ms", 0)
            if "sampling" in frame:
                timing["detector_ms"] = frame["sampling"]["detector_ms"]
            timings.add(timing)
            record = {
                "record_type": "frame", "frame_index": index, "source": source,
                "captured_at": captured_at, "image": str(frame["image"]) if frame["image"] else None,
                "boxes": len(boxes), "observed_messages": len(observations),
                "exported_events": len(result.events), "timings_ms": timing,
                "tracking": dict(tracker.frame_info),
                "ocr_calls": int(source == "ocr" and not result.ocr_reused),
                "frame_width": frame_right,
                "frame_top": frame_top,
            }
            if source == "ocr":
                record["ocr_languages"] = list(session.config.ocr_languages)
                record["ocr_mode"] = ocr_mode
                record["ocr_reused"] = result.ocr_reused
                record["confirmation_pending"] = session.confirmation_pending
                details = session.ocr_stats
                if details:
                    record["ocr_models"] = details
            if "sampling" in frame:
                record["sampling"] = frame["sampling"]
            if "capture" in frame:
                record["capture"] = frame["capture"]
            if "messages" in frame:
                record["evaluation"] = evaluate_frame(observations, frame["messages"])
            if metrics:
                write_jsonl(metrics, record)
            if trace:
                write_jsonl(trace, {**record, "ocr_boxes": [asdict(box) for box in boxes],
                                   "observations": [asdict(item) for item in observations],
                                   "tracking_records": tracker.snapshot()})
            print(f"frame={index} source={source} boxes={len(boxes)} messages={len(observations)} events={len(result.events)} total_ms={timing['total_ms']:.1f}", file=sys.stderr)
            if gate is not None:
                gate.ack(sample, sample_time, confirm=session.confirmation_pending)
            if args.command == "live" and hasattr(frame_stream, "ack"):
                if session.confirmation_pending:
                    frame_stream.ack(frame, confirm=True)
                else:
                    frame_stream.ack(frame)
        route.finish()
        summary = {
            "record_type": "summary", "source": source,
            "engine_init_ms": init_ms,
            "first_ocr_includes_model_loading": source == "ocr",
            "tracking": tracker.stats,
            "timings_ms": timings.summary(),
            "delivery": route.stats,
        }
        if source == "ocr":
            summary["ocr_calls"] = ocr_calls
            summary["reused_frames"] = reused_frames
            summary["ocr_languages"] = list(session.config.ocr_languages)
            summary["ocr_mode"] = ocr_mode
            summary["confirm_weak"] = ocr_mode == "balanced" and session.config.confirm_weak
            summary["stability"] = session.stability_stats
            summary["confirmation_pending"] = session.confirmation_pending
        if args.command == "live":
            summary["live"] = frame_stream.summary
        if gate is not None:
            summary["sampling"] = {"mode": "adaptive_replay", **gate.stats,
                                   "skipped_timings_ms": skipped_timings.summary()}
        if metrics:
            write_jsonl(metrics, summary)
        print(json.dumps(summary, ensure_ascii=False, allow_nan=False), file=sys.stderr)
    return 0


def doctor():
    packages = {}
    for name in ("rapidocr", "onnxruntime", "numpy", "opencv-python-headless", "Pillow", "dxcam", "PySide6", "PySide6-Essentials"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    return {"python": sys.version, "platform": platform.platform(), "packages": packages,
            "ocr_backend": "RapidOCR / ONNX Runtime CPU", "live_capture_implemented": True,
            "screen_access_tested_by_doctor": False,
            "available_ocr_profiles": {"base": "PP-OCRv6 small (Chinese/English/Japanese/Latin)",
                                       "ko": "PP-OCRv5 mobile Korean", "ru": "PP-OCRv5 mobile Cyrillic"},
            "default_ocr_languages": ["base"]}


def select_region(args):
    from time import monotonic, sleep
    from .screen import DXcamSource
    from .selector import choose_region
    from .region import save_region
    from .visibility import visible_target
    managed = getattr(args, "managed", False)
    if managed:
        from .managed import watch_picker
        watch_picker()
    elif args.output.exists() and not args.overwrite:
        raise FileExistsError(f"region file exists; use --overwrite to replace it: {args.output}")
    with DXcamSource(device_idx=args.device_idx, output_idx=args.output_idx) as source:
        deadline = monotonic()+5
        while True:
            image = source.grab()
            if image is not None:
                break
            if monotonic() >= deadline:
                raise RuntimeError("No screenshot for selection; check unlocked desktop/display access")
            sleep(0.05)
        info = source.info
        # Capture z order before creating the picker. It covers the preview
        # later and must never become the target window.
        windows = tuple(source.window_snapshot())
    selected = choose_region(image, info)
    if selected is None:
        print("Selection cancelled; no region file written.", file=sys.stderr)
        return 0
    selected["target_window"] = visible_target(windows, selected)
    if selected["target_window"] is None:
        raise ValueError("选区跨窗口或被遮挡，请将聊天窗口完整露出并重新框选")
    if not managed:
        save_region(args.output, selected, overwrite=args.overwrite)
    write_jsonl(sys.stdout, selected)
    if not managed:
        print(f"Region saved: {args.output}", file=sys.stderr)
    return 0


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--session-id", default="demo-001")
    common.add_argument("--output", "-o", type=Path,
                        help="optional debug UTF-8 JSONL file or - mirror; default stdout without HTTP, disabled with HTTP")
    common.add_argument("--post-url", help="push v1 events directly to an HTTP endpoint; no event file required")
    common.add_argument("--http-timeout", type=float, default=45, help="per-request HTTP timeout in seconds")
    common.add_argument("--event-queue-size", type=int, default=32, help="bounded unacknowledged HTTP event queue")
    common.add_argument("--drain-timeout", type=float, default=30, help="maximum graceful HTTP drain wait in seconds")
    common.add_argument("--metrics", type=Path, help="new per-frame timing/evaluation JSONL file")
    common.add_argument("--trace", type=Path, help="new raw OCR boxes and grouped observations JSONL file")
    common.add_argument("--scale", type=float, default=2.0)
    common.add_argument("--preprocess", choices=("none", "clahe"), default="none")
    common.add_argument("--region", type=Path, help="saved screen region (required for live); image commands accept crop JSON")
    common.add_argument("--model-dir", type=Path, help="optional RapidOCR model cache override")
    common.add_argument("--ocr-mode", choices=("full", "balanced"),
                        help="balanced for live at >=1 fps. Full for images, replays and slower capture")
    common.add_argument("--ocr-languages", default="base",
                        help="comma-separated OCR profiles: base,ko,ru; base includes Chinese/English/Japanese")
    common.add_argument("--max-missed-frames", type=int, default=3, help="keep unseen records for this many absent frames (0..120)")
    common.add_argument("--max-gap-seconds", type=float, default=10.0, help="maximum seconds since a track was last observed")
    common.add_argument("--sampling", choices=("all", "adaptive"), help="default adaptive for live; all for replay/image")
    common.add_argument("--refresh-seconds", type=float, default=2.0,
                        help="force a frame check after this interval. Balanced can reuse identical pixels for <10 s")
    common.add_argument("--ocr-interval", type=float, default=0.1, help="minimum delay after completed OCR/export")
    common.add_argument("--pixel-threshold", type=int, default=18)
    common.add_argument("--change-ratio", type=float, default=0.001)
    common.add_argument("--tile-size", type=int, default=16)
    common.add_argument("--tile-ratio", type=float, default=0.03)
    image = sub.add_parser("image", parents=[common], help="OCR one or more images, in supplied temporal order")
    image.add_argument("images", nargs="+", type=Path)
    replay = sub.add_parser("replay", parents=[common], help="real OCR on annotated image manifest")
    replay.add_argument("path", type=Path)
    fixture = sub.add_parser("fixture", parents=[common], help="pipeline-only boxed OCR fixture; NOT real OCR")
    fixture.add_argument("path", type=Path)
    live = sub.add_parser("live", parents=[common], help="capture saved screen region and export real OCR until stopped")
    live.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    live.add_argument("--fps", type=float, default=2.0, help="capture target rate; adaptive capture continues while OCR is busy")
    live.add_argument("--duration", type=float, default=0.0, help="soft duration limit in seconds; 0 = unlimited")
    live.add_argument("--max-frames", type=int, default=0, help="raw capture limit in adaptive mode, processed limit in all mode; 0 = unlimited")
    live.add_argument("--capture-timeout", type=float, default=5.0)
    live.add_argument("--save-frames", type=Path, help="new directory for cropped PNGs and replayable manifest")
    select = sub.add_parser("select-region", help="drag a rectangle on a fresh output screenshot and save region config")
    select.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    select.add_argument("--output", type=Path, default=Path("capture/config/region.json"))
    select.add_argument("--device-idx", type=int, default=0)
    select.add_argument("--output-idx", type=int, default=0)
    select.add_argument("--overwrite", action="store_true")
    sub.add_parser("outputs", help="list DXcam output indices and physical sizes as JSON")
    stats = sub.add_parser("stats", help="message/revision counts and optional exact annotation comparison")
    stats.add_argument("events", type=Path)
    stats.add_argument("--expected", type=Path)
    stats.add_argument("--trace", type=Path, help="evaluate per-frame ID associations against --expected annotation geometry")
    sub.add_parser("doctor", help="report Python and package versions without loading OCR")
    prepare = sub.add_parser("prepare-models", help="download/verify selected CPU OCR models without screen access")
    prepare.add_argument("--ocr-languages", default="base,ko,ru")
    prepare.add_argument("--model-dir", type=Path, help="optional RapidOCR model cache override")
    return p


def main(argv=None):
    # Windows consoles and pipes must agree with the protocol, including when
    # stdout is redirected. Files are explicitly UTF-8 without BOM everywhere.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="strict")
    args = parser().parse_args(argv)
    try:
        if args.command == "doctor":
            write_jsonl(sys.stdout, doctor())
            return 0
        if args.command == "prepare-models":
            from .ocr_models import prepare_models
            write_jsonl(sys.stdout, prepare_models(normalize_languages(args.ocr_languages), args.model_dir))
            return 0
        if args.command == "outputs":
            from .screen import list_outputs
            write_jsonl(sys.stdout, {"outputs": list_outputs()})
            return 0
        if args.command == "select-region":
            return select_region(args)
        if args.command == "stats":
            expected = load_json(args.expected) if args.expected else None
            summary = summarize_events(list(read_jsonl(args.events)), expected)
            if args.trace:
                if expected is None:
                    raise ValueError("stats --trace requires --expected manifest")
                summary["tracking_evaluation"] = evaluate_tracking(list(read_jsonl(args.trace)), expected)
            write_jsonl(sys.stdout, summary)
            return 0
        if not args.session_id.strip():
            raise ValueError("session-id must not be blank")
        args.ocr_languages = normalize_languages(args.ocr_languages)
        if args.command == "fixture" and args.ocr_languages != ("base",):
            raise ValueError("fixture does not execute OCR; --ocr-languages requires image, replay or live")
        if args.command == "fixture" and args.ocr_mode is not None:
            raise ValueError("fixture does not execute OCR; --ocr-mode requires pixels")
        args.sampling = args.sampling or ("adaptive" if args.command == "live" else "all")
        if args.sampling == "adaptive":
            build_gate(args)  # Validate before opening output files or a camera.
        if not math.isfinite(args.scale) or not 0.5 <= args.scale <= 4:
            raise ValueError("scale must be finite and between 0.5 and 4")
        for path in (args.metrics, args.trace):
            if path and str(path) == "-":
                raise ValueError("metrics and trace require files; stdout is reserved for events")
        if args.command == "live":
            if args.region is None and not args.managed:
                parser().error("live requires --region from select-region")
            validate_options(args)
            stop = GracefulStop()
            if args.managed:
                if (args.sampling != "adaptive" or args.region or args.save_frames or args.trace
                        or args.metrics or args.output or args.post_url):
                    raise ValueError("Managed capture requires private adaptive transport")
                from .managed import LiveControl
                args.control = LiveControl(stop)
                args.region = args.control.connect()
            with stop.signals():
                return run(args, stop=stop)
        return run(args)
    except (OSError, ValueError, KeyError, TypeError, ImportError, RuntimeError) as exc:
        print(f"capture error: {type(exc).__name__}: {exc}", file=sys.stderr)
        print("Check `doctor`, paths, dependencies and model cache; partial JSONL is retained. See capture/README.md.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
