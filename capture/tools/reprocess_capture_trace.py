"""Reprocess recorded OCR boxes/candidates without running OCR or screen capture.

This validates postprocessing against existing measurements. It is not a new
OCR inference or a claim that the original pixels have been recognized again.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import asdict
import json
import math
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))

from chat_capture.layout import group_messages
from chat_capture.models import OCRBox
from chat_capture.ocr_selection import confidence, select_candidate
from chat_capture.protocol import event, validate_timestamp, write_jsonl
from chat_capture.tracking import MessageTracker


def read_frames(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("trace row must be an object")
                if row.get("record_type") == "frame":
                    yield row
            except (ValueError, TypeError) as exc:
                raise ValueError(f"{path}:{line_number}: {exc}") from exc


def _boxes(frame, reselect):
    values = frame.get("ocr_boxes")
    if not isinstance(values, list):
        raise ValueError("frame.ocr_boxes must be an array; skipped frames cannot be reused as OCR")
    boxes, changed = [], 0
    for item in values:
        if not isinstance(item, dict):
            raise ValueError("OCR box must be an object")
        text, score = item.get("text"), confidence(item.get("confidence"))
        if not isinstance(text, str):
            raise ValueError("OCR box.text must be a string")
        bbox = item.get("bbox")
        if (not isinstance(bbox, (list, tuple)) or len(bbox) != 4
                or any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in bbox)
                or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]):
            raise ValueError("OCR bbox must be finite positive left,top,right,bottom")
        metadata = dict(item.get("metadata") or {})
        diagnostic = metadata.get("ocr")
        if reselect and isinstance(diagnostic, dict) and diagnostic.get("candidates"):
            candidates = diagnostic["candidates"]
            if not isinstance(candidates, list) or any(not isinstance(c, dict) for c in candidates):
                raise ValueError("OCR candidates must be an array of objects")
            prepared = []
            for candidate in candidates:
                if not isinstance(candidate.get("text"), str) or not isinstance(candidate.get("profile"), str):
                    raise ValueError("OCR candidate requires text/profile strings")
                prepared.append({**candidate, "confidence": confidence(candidate.get("confidence"))})
            selected, reason = select_candidate(prepared)
            chosen = prepared[selected]
            changed += int(chosen["text"] != text)
            metadata["ocr"] = {**diagnostic, "selected_profile": chosen["profile"], "selection": reason,
                               "candidates": prepared, "reselected_from_trace": True,
                               "original_selected_profile": diagnostic.get("selected_profile"),
                               "original_selected_text": text}
            text, score = chosen["text"], chosen["confidence"]
        boxes.append(OCRBox(text, tuple(bbox), score, metadata))
    return boxes, changed


def frame_width(frame, override=None):
    if override is not None:
        value = override
    elif frame.get("frame_width") is not None:
        # Image traces can retain crop offsets in OCR coordinates; this field
        # is the right edge, not necessarily the size of a zero-origin image.
        value = frame["frame_width"]
    else:
        capture = frame.get("capture") or {}
        if not isinstance(capture, dict) or not isinstance(capture.get("region") or {}, dict):
            raise ValueError("capture/region metadata must be objects")
        value = (capture.get("region") or {}).get("width")
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                              or not math.isfinite(value) or value <= 0):
        raise ValueError("frame width must be positive and finite")
    return value


def _output(stack, path):
    if str(path) == "-":
        return sys.stdout
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return stack.enter_context(path.open("x", encoding="utf-8", newline="\n"))


def run(args):
    tracker = MessageTracker(args.session_id, args.max_missed_frames, args.max_gap_seconds)
    frames, emitted, reselected = 0, 0, 0
    with ExitStack() as stack:
        output = _output(stack, args.output)
        trace = _output(stack, args.trace) if args.trace else None
        metrics = _output(stack, args.metrics) if args.metrics else None
        for index, frame in enumerate(read_frames(args.path)):
            begin = perf_counter()
            source = frame.get("source")
            if source not in {"ocr", "fixture"}:
                raise ValueError("recorded frame source must be ocr or fixture")
            if not isinstance(frame.get("captured_at"), str):
                raise ValueError("recorded captured_at must be an ISO timestamp string")
            captured_at = validate_timestamp(frame["captured_at"])
            boxes, changes = _boxes(frame, args.reselect_ocr)
            selected = perf_counter()
            width = frame_width(frame, args.frame_width)
            observations = group_messages(boxes, frame_width=width)
            laid_out = perf_counter()
            original_index = frame.get("frame_index", index)
            for observation in observations:
                observation.metadata.update({
                    "frame_index": original_index,
                    "image": frame.get("image"),
                    "bbox": list(observation.bbox),
                    "coordinate_space": "recorded_ocr_box_pixels",
                    "reprocessed": {"trace_path": str(args.path.resolve()), "original_frame_index": original_index,
                                    "mode": "reused_ocr_candidates" if args.reselect_ocr else "reused_ocr_boxes",
                                    "new_inference": False},
                })
            top = frame.get("frame_top", 0.0)
            payloads = tracker.observe(observations, captured_at, source=source, frame_top=top)
            observations = tracker.current_observations
            tracked = perf_counter()
            for payload in payloads:
                write_jsonl(output, event(payload, args.session_id))
            finished = perf_counter()
            timing = {"reselection_ms": (selected-begin)*1000, "layout_ms": (laid_out-selected)*1000,
                      "tracking_ms": (tracked-laid_out)*1000, "export_ms": (finished-tracked)*1000,
                      "postprocess_total_ms": (finished-begin)*1000, "ocr_ms": 0.0}
            record = {"record_type": "frame", "frame_index": original_index, "source": source,
                      "captured_at": captured_at, "image": frame.get("image"), "boxes": len(boxes),
                      "observed_messages": len(observations), "exported_events": len(payloads),
                      "ocr_calls": 0, "new_inference": False, "reused_ocr_boxes": len(boxes),
                      "reselected_boxes": changes, "frame_width": width, "timings_ms": timing,
                      "frame_top": top,
                      "tracking": dict(tracker.frame_info)}
            if metrics:
                write_jsonl(metrics, record)
            if trace:
                write_jsonl(trace, {**record, "capture": frame.get("capture"),
                                   "ocr_boxes": [asdict(b) for b in boxes],
                                   "observations": [asdict(o) for o in observations],
                                   "tracking_records": tracker.snapshot()})
            frames, emitted, reselected = frames+1, emitted+len(payloads), reselected+changes
        if not frames:
            raise ValueError("trace contains no recorded OCR frame rows")
        summary = {"record_type": "summary", "mode": "recorded_ocr_postprocessing", "new_inference": False,
                   "frames": frames, "events": emitted, "reselected_boxes": reselected,
                   "tracking": dict(tracker.stats)}
        if metrics:
            write_jsonl(metrics, summary)
        print(json.dumps(summary, ensure_ascii=False, allow_nan=False), file=sys.stderr)
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="strict")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--output", type=Path, default=Path("-"))
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--metrics", type=Path)
    parser.add_argument("--session-id", default="demo-001")
    parser.add_argument("--frame-width", type=float,
                        help="override known right edge in the same coordinate space as OCR boxes (size only when x=0)")
    parser.add_argument("--reselect-ocr", action="store_true", help="choose among recorded candidates; does not run OCR")
    parser.add_argument("--max-missed-frames", type=int, default=3)
    parser.add_argument("--max-gap-seconds", type=float, default=10)
    args = parser.parse_args(argv)
    try:
        if not args.session_id.strip():
            raise ValueError("session-id must not be blank")
        for value in (args.trace, args.metrics):
            if value and str(value) == "-":
                raise ValueError("trace and metrics require files; stdout is reserved for events")
        if args.frame_width is not None:
            frame_width({}, args.frame_width)
        return run(args)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(f"trace replay error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
