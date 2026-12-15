"""Reproducible D sampling inputs; images are project-authored, not screenshots.

Uses existing B images without modifying them. Controlled changes and fixture
scores prove detector/pipeline behavior only; real OCR must be run separately.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timedelta
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
BACKGROUND = (27, 32, 42)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")


def time_at(seconds):
    return (datetime.fromisoformat("2026-10-31T16:00:00+08:00")
            + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


def fixture_boxes(messages):
    boxes = []
    for message in messages:
        for text, bbox in zip(message["raw_text"].splitlines(), message["line_boxes"]):
            boxes.append({"text": text, "bbox": list(bbox), "confidence": 0.99})
    return boxes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"samples/d")
    parser.add_argument("--font", type=Path, default=Path("C:/Windows/Fonts/msyh.ttc"))
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    output = args.output
    if output.exists() and any(output.iterdir()) and not args.overwrite:
        parser.error("output is not empty; use a new directory or explicit --overwrite")
    output.mkdir(parents=True, exist_ok=True)
    source = ROOT/"samples/b"
    original = json.loads((source/"manifest.json").read_text(encoding="utf-8"))["frames"]
    base = Image.open(source/original[0]["image"]).convert("RGB")
    marked = base.copy()
    # Color-only local status change, not a bright glyph-like OCR candidate.
    ImageDraw.Draw(marked).rectangle((998, 482, 1003, 487), fill=(27, 52, 42))
    noisy = np.asarray(base).astype(np.int16)
    mask = np.all(noisy == np.asarray(BACKGROUND), axis=2)
    rng = np.random.default_rng(20261031)
    noise = rng.integers(-3, 4, size=noisy.shape, dtype=np.int16)
    noisy[mask] += noise[mask]
    noisy = Image.fromarray(np.clip(noisy, 0, 255).astype(np.uint8))

    def shifted_brightness(delta):
        return Image.fromarray(np.clip(np.asarray(marked).astype(np.int16)+delta,
                                       0, 255).astype(np.uint8))

    plans = [
        (0.0, "initial", base, 0, True, "initial"),
        (0.25, "unchanged", base, 0, False, "unchanged"),
        (0.5, "background_noise_below_threshold", noisy, 0, False, "unchanged"),
        (1.0, "localized_6x6_visual_mark", marked, 0, True, "changed"),
        (1.25, "localized_mark_unchanged", marked, 0, False, "unchanged"),
        (3.1, "periodic_recheck_unchanged", marked, 0, True, "refresh"),
        (3.35, "gradual_brightness_plus_4", shifted_brightness(4), 0, False, "unchanged"),
        (3.65, "gradual_brightness_plus_8", shifted_brightness(8), 0, False, "unchanged"),
        (5.2, "periodic_recheck_brightness_plus_12", shifted_brightness(12), 0, True, "refresh"),
        (5.5, "scroll_and_append_third_ok", Image.open(source/original[3]["image"]).convert("RGB"), 3, True, "changed"),
        (5.75, "scrolled_unchanged", Image.open(source/original[3]["image"]).convert("RGB"), 3, False, "unchanged"),
        (6.0, "scroll_and_append_gate_1", Image.open(source/original[5]["image"]).convert("RGB"), 5, True, "changed"),
        (6.5, "scroll_and_append_distinct_gate_2", Image.open(source/original[7]["image"]).convert("RGB"), 7, True, "changed"),
        (8.6, "periodic_recheck_final", Image.open(source/original[7]["image"]).convert("RGB"), 7, True, "refresh"),
    ]
    frames, fixtures, expected = [], [], []
    for index, (seconds, case, image, source_index, selected, reason) in enumerate(plans):
        filename = f"frame_{index:03}.png"
        image.save(output/filename)
        messages = deepcopy(original[source_index]["messages"])
        frame = {"image": filename, "captured_at": time_at(seconds),
                 "sample_clock_ms": int(round(seconds*1000)), "case": case,
                 "messages": messages}
        frames.append(frame)
        fixtures.append({"captured_at": frame["captured_at"], "case": case,
                         "boxes": fixture_boxes(messages), "messages": messages})
        expected.append({"frame_index": index, "case": case, "selected": selected,
                         "reason_category": reason})
    write_json(output/"manifest.json", {
        "provenance": "Synthetic project-owned B images plus deterministic noise/brightness/visual mark; no game or desktop content.",
        "source": "../b/manifest.json", "frames": frames})
    (output/"fixture_boxes.jsonl").write_text(
        "".join(json.dumps(f, ensure_ascii=False)+"\n" for f in fixtures), encoding="utf-8")
    write_json(output/"expectations.json", {
        "scope": "Sampling only; selected does not assert OCR text or scores.",
        "settings": {"pixel_threshold": 18, "change_ratio": 0.001, "tile_size": 16,
                     "tile_ratio": 0.03, "refresh_seconds": 2.0, "min_ocr_interval": 0.0},
        "total_frames": len(frames), "expected_selected_frames": sum(x["selected"] for x in expected),
        "frames": expected})

    # One-glyph semantic change: only the last digit of gate 2 is redrawn.
    # Fixed-width digit metrics keep all other pixels intact; annotation ID is
    # deliberately new, so no global text hash can absorb this new message.
    if not args.font.is_file():
        parser.error(f"missing font {args.font}; pass a matching CJK-capable local font")
    font = ImageFont.truetype(str(args.font), 30)
    before = Image.open(source/original[7]["image"]).convert("RGB")
    after = before.copy()
    draw = ImageDraw.Draw(after)
    prefix = "Alice: Meet at gate "
    x, y = 36, 410
    digit_left = x + draw.textlength(prefix, font=font)
    digit_box = draw.textbbox((digit_left, y), "2", font=font, anchor="lt")
    draw.rectangle((int(digit_box[0])-1, digit_box[1]-1,
                    int(digit_box[2])+1, digit_box[3]+1), fill=BACKGROUND)
    draw.text((digit_left, y), "3", font=font, fill=(240, 244, 250), anchor="lt")
    localized_frames = []
    for i, (seconds, image) in enumerate(((0, before), (0.5, after), (0.75, after))):
        filename = f"localized_{i:03}.png"
        image.save(output/filename)
        messages = deepcopy(original[7]["messages"])
        if i:
            messages[-1]["logical_id"] = "d-gate-3"
            messages[-1]["raw_text"] = "Alice: Meet at gate 3"
        localized_frames.append({"image": filename, "captured_at": time_at(seconds),
                                 "sample_clock_ms": int(seconds*1000), "messages": messages})
    write_json(output/"localized_manifest.json", {
        "provenance": "Synthetic one-digit replacement; same text row geometry, actual small pixel footprint.",
        "frames": localized_frames})
    print(f"Generated {len(frames)} D sampling frames and 3 localized-change frames in {output}")


if __name__ == "__main__":
    main()
