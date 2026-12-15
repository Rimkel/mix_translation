"""Read a capture run without printing chat text, identifiers, paths or timestamps.

Run: python -m integration.analyze_latency <run-directory> [--backlog-seconds 5]
The observed-to-translation interval includes queuing, transport and inference.
It ends at Java event creation, before the feed reaches the overlay.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sys


def _timestamp(value):
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        value = datetime.fromisoformat(value)
        return value if value.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _records(path, observed):
    """Keep the first event per logical revision, in journal order."""
    records = {}
    counts = {"missing_file": False, "invalid_rows": 0, "duplicate_revisions": 0}
    if not observed and not path.exists():
        counts["missing_file"] = True
        return records, counts
    kind = "chat.observed" if observed else "chat.translated"
    with path.open("rb") as source:
        for line in source:
            try:
                event = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_keys)
                if event["type"] != kind or event["schema_version"] != "1.0":
                    raise ValueError
                payload = event["payload"]
                session = event["session_id"]
                message = payload["message_id" if observed else "source_message_id"]
                revision = payload["revision" if observed else "source_revision"]
                if (not all(isinstance(v, str) and v.strip() for v in (session, message))
                        or type(revision) is not int or revision < 1):
                    raise ValueError
                status = None if observed else payload["status"]
                if not observed and status not in ("ready", "failed"):
                    raise ValueError
                key = session, message, revision
                if key in records:
                    counts["duplicate_revisions"] += 1
                    continue
                records[key] = (_timestamp(event.get("created_at")),
                                _timestamp(payload.get("captured_at")), status)
            except (KeyError, TypeError, ValueError, RecursionError):
                counts["invalid_rows"] += 1
    return records, counts


def _percentile(items, fraction):
    if not items:
        return None
    return round(sorted(items)[math.ceil(len(items) * fraction) - 1], 3)


def _bridge_timings(path):
    values = {"journal_ms": [], "queue_wait_ms": [], "post_ms": []}
    sizes = {1: 0, 2: 0, 3: 0}
    invalid = 0
    with path.open("rb") as stream:
        for line in stream:
            try:
                record = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_keys)
                row = {key: record[key] for key in values}
                if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in row.values()):
                    raise ValueError
                size = record.get("batch_size", 1)
                if type(size) is not int or size not in sizes:
                    raise ValueError
                sizes[size] += 1
                for key, value in row.items():
                    values[key].append(value)
            except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
                invalid += 1
    return {
        "scope": "Per acknowledged event including 204. Queue wait includes enqueue and grouping. Events in a batch share a POST duration.",
        "events_by_batch_size": sizes,
        "samples": len(values["post_ms"]), "invalid_rows": invalid,
        **{key: {"p50": _percentile(samples, .5), "p95": _percentile(samples, .95)}
           for key, samples in values.items()},
    }


def _stats(pairs):
    valid = []
    negative = missing = 0
    for start, end in pairs:
        if start is None or end is None:
            missing += 1
            continue
        delay = (end - start).total_seconds()
        if delay < 0:
            negative += 1
        else:
            valid.append(delay)

    return {
        "samples": len(valid), "missing_or_invalid_time": missing, "negative_time": negative,
        "p50_s": _percentile(valid, .5), "p95_s": _percentile(valid, .95),
        "first10_p50_s": _percentile(valid[:10], .5),
        "last10_p50_s": _percentile(valid[-10:], .5),
    }, valid


def _ocr_timings(path):
    """Keep frame costs separate from event ages. Never echo per-frame metadata."""
    calls, ignored, reused, pending = [], 0, 0, 0
    counts = {}
    with path.open("rb") as stream:
        for line in stream:
            try:
                row = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_keys)
                if not isinstance(row, dict):
                    raise ValueError
                if row["record_type"] == "summary":
                    for key in ("captured_frames", "skipped_frames", "overwritten_frames", "discarded_on_stop"):
                        n = row.get("live", {}).get(key)
                        if type(n) is int and n >= 0:
                            counts[key] = n
                    continue
                if row["record_type"] != "frame" or row.get("source") != "ocr":
                    continue
                if row.get("ocr_reused") is True:
                    reused += 1
                    continue
                if row["ocr_calls"] != 1:
                    continue
                ms = row["timings_ms"]["ocr_ms"]
                if type(ms) not in (float, int) or not math.isfinite(ms) or ms < 0:
                    raise ValueError
                calls.append(ms)
                pending += int(row.get("confirmation_pending") is True)
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
                ignored += 1
    return {
        "calls": len(calls), "reused_frames": reused, "frames_pending_confirmation": pending,
        "first_ocr_ms": round(calls[0], 3) if calls else None, "invalid_rows": ignored,
        "warm_ocr_ms": {"samples": max(0, len(calls)-1), "p50": _percentile(calls[1:], .5),
                        "p95": _percentile(calls[1:], .95)},
        **counts,
    }


def analyze(run_dir, backlog_seconds=5.0):
    if not math.isfinite(backlog_seconds) or backlog_seconds <= 0:
        raise ValueError("The threshold must be finite and positive")
    folder = Path(run_dir)
    observed, obs_counts = _records(folder / "observed.jsonl", True)
    translated, trans_counts = _records(folder / "translated.jsonl", False)
    matched = [(obs, translated[key]) for key, obs in observed.items() if key in translated]
    outgoing, _ = _stats((captured, created) for created, captured, _ in observed.values())
    downstream, delays = _stats((obs[0], result[0]) for obs, result in matched)
    total, _ = _stats((obs[1], result[0]) for obs, result in matched)
    slow = sum(delay >= backlog_seconds for delay in delays)
    report = {
        "scope": "Historical event timestamps only. Translation ends at Java event creation, before UI display.",
        "method": "Nearest rank, first/last 10 valid samples in observation order. Includes failed replies.",
        "caveats": [
            "A missing translation record can also mean HTTP 204 or an incomplete journal.",
            "Downstream time includes queuing, transport and model work. The threshold is a backlog proxy.",
            "Replay/fixture capture timestamps may predate the run. Compare like-for-like live runs only.",
        ],
        "journals": {"observed": obs_counts, "translated": trans_counts},
        "counts": {
            "observed": len(observed), "matched": len(matched),
            "ready": sum(result[2] == "ready" for _, result in matched),
            "failed": sum(result[2] == "failed" for _, result in matched),
            "without_translation": len(observed) - len(matched),
            "unmatched_translations": len(translated) - len(matched),
        },
        "capture_to_observed": outgoing,
        "observed_to_translated": downstream,
        "capture_to_translated": total,
        "downstream_backlog_proxy": {
            "threshold_s": backlog_seconds, "at_or_above": slow, "samples": len(delays),
            "fraction": round(slow / len(delays), 4) if delays else None,
        },
    }
    timing_path = folder / "bridge-timings.jsonl"
    if timing_path.is_file():
        report["bridge_timings"] = _bridge_timings(timing_path)
    ocr_path = folder / "ocr-metrics.jsonl"
    if ocr_path.is_file():
        report["ocr_timings"] = _ocr_timings(ocr_path)
    config = folder / "run.json"
    if config.is_file():
        try:
            run = json.loads(config.read_text(encoding="utf-8-sig"))
        except (ValueError, RecursionError):
            run = None
        if isinstance(run, dict) and run.get("source") in ("demo", "replay"):
            # Fixture capture timestamps can be months older than real inference.
            report["capture_to_observed"] = report["capture_to_translated"] = None
            report["capture_clock"] = "Recorded input. Capture-based latencies omitted."
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--backlog-seconds", type=float, default=5.0)
    args = parser.parse_args(argv)
    try:
        report = analyze(args.run_dir, args.backlog_seconds)
    except (OSError, ValueError):
        print('{"error":"unreadable_run_or_invalid_threshold"}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
