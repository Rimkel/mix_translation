"""Run real OCR against the bundled, annotated screenshots.

From the repository root with the capture environment activated:
    python capture/tools/benchmark_ocr.py --scenario scroll-video --mode full balanced

Each scenario and mode starts a fresh session. Timings exclude disk I/O and
image decoding. The first OCR sample includes engine initialization. Warm
quantiles interpolate linearly between sorted samples, excluding frame zero.
OCR and detector timings exclude reuse. Total timings include cached frames.
Accuracy includes all frames. Final text scores are multiset intersections,
independent of the geometry-based tracking evaluation.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median, quantiles
import sys
from time import process_time
import unicodedata

CAPTURE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CAPTURE / "src"))

from chat_capture.api import CaptureConfig, CaptureSession
from chat_capture.evaluation import evaluate_tracking
from chat_capture.ocr import read_image
from chat_capture.stdio import diagnostic_stdout


SCENARIOS = {
    "scroll-video": ("base", "ko"),
    "b": ("base",),
    "multilingual": ("base", "ko", "ru"),
    "root": ("base",),
    "small-text": ("base",),
    "short-replies": ("base", "ko", "ru"),
    "nicknames": ("base", "ko", "ru"),
}
EXTRA_MANIFESTS = {
    "small-text": "challenge_manifest.json",
    "short-replies": "multilingual/short-replies.json",
    "nicknames": "multilingual/nicknames.json",
}
MODES = ("full", "balanced")


def warm_stats(samples: list[float | None]) -> dict:
    """Missing detector timings are unavailable measurements, not zeroes."""
    warm = [value for value in samples[1:] if value is not None]
    if not warm:
        return {"samples": 0, "p50": None, "p95": None}
    p95 = warm[0] if len(warm) == 1 else quantiles(warm, n=20, method="inclusive")[-1]
    return {"samples": len(warm), "p50": round(median(warm), 2), "p95": round(p95, 2)}


def final_text_scores(events: list[dict], manifest: dict) -> dict:
    # A repeated annotation may update the expected text of a logical message.
    expected = {entry["logical_id"]: entry["raw_text"]
                for frame in manifest["frames"] for entry in frame["messages"]}
    final = {}
    observed_events = 0
    for event in events:
        if event["type"] != "chat.observed":
            continue
        observed_events += 1
        payload = event["payload"]
        key, revision = payload["message_id"], payload["revision"]
        if key not in final or revision >= final[key][0]:
            final[key] = (revision, payload["raw_text"])

    def matches(normalize):
        actual = Counter(normalize(text) for _, text in final.values())
        truth = Counter(normalize(text) for text in expected.values())
        return sum((actual & truth).values())

    def compact(text):
        return "".join(text.split())

    return {
        "events": observed_events, "observed": len(final), "expected": len(expected),
        "exact_matches": matches(lambda text: text),
        "ignore_whitespace_matches": matches(compact),
        "nfkc_ignore_whitespace_matches": matches(lambda text: compact(unicodedata.normalize("NFKC", text))),
    }


def benchmark(scenario: str, mode: str) -> dict:
    path = CAPTURE / "samples" / EXTRA_MANIFESTS.get(
        scenario, "manifest.json" if scenario == "root" else f"{scenario}/manifest.json")
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    config = CaptureConfig(ocr_mode=mode, ocr_languages=SCENARIOS[scenario])
    events, traces, timings = [], [], []
    with CaptureSession(config) as session:
        for index, frame in enumerate(manifest["frames"]):
            image = read_image(path.parent / frame["image"])
            start_cpu = process_time()
            result = session.process_frame(image, frame["captured_at"])
            cpu_ms = (process_time() - start_cpu) * 1000
            timings.append({
                "ocr": None if result.ocr_reused else result.timings_ms["ocr_ms"],
                "detection": session.ocr_stats.get("detection_ms"),
                "total": result.timings_ms["total_ms"],
                # Sum across process threads, not elapsed time or a game FPS estimate.
                "process_cpu": None if result.ocr_reused else cpu_ms,
                "engine_init": result.timings_ms["engine_init_ms"],
            })
            traces.append({"frame_index": index, "tracking_records": session.tracker.snapshot()})
            events.extend(result.events)

    tracking = evaluate_tracking(traces, manifest)
    return {
        "scenario": scenario, "mode": mode, "languages": config.ocr_languages,
        "scale": config.scale, "frames": len(timings),
        "reused_frames": sum(row["ocr"] is None for row in timings),
        "first_frame_ms": {key: round(value, 2) if value is not None else None
                           for key, value in timings[0].items()},
        "warm_ms": {key: warm_stats([row[key] for row in timings])
                    for key in ("ocr", "detection", "total", "process_cpu")},
        "tracking": {key: tracking[key] for key in (
            "expected_visible_observations", "matched_observations", "missing_observations",
            "extra_observations", "id_switches", "identity_merges", "never_observed_logical_messages",
        )},
        "final_text": final_text_scores(events, manifest),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scenario", choices=SCENARIOS, nargs="+", default=list(SCENARIOS))
    parser.add_argument("--mode", choices=MODES, nargs="+", default=MODES)
    args = parser.parse_args(argv)
    with diagnostic_stdout():
        results = [benchmark(scenario, mode) for mode in args.mode for scenario in args.scenario]
    print(json.dumps({"results": results}, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
