"""Generate deterministic B replay images and explicitly synthetic OCR fixtures.

Fonts are read from the local machine, never copied. No game or user data is
used. A controlled score in fixture_boxes.jsonl is not an actual OCR score.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


MESSAGES = {
    "b1": ["Alice: Watch the east gate."],
    "b2": ["小明: 我准备好了"],
    "b3": ["OK"],
    "b4": ["OK"],
    "b5": ["Rin: Bring the blue key", "and wait at the east gate."],
    "b6": ["Bo: Ready when you are."],
    "b7": ["OK"],
    "b8": ["Alice: Meet at gate 1"],
    "b9": ["Alice: Meet at gate 2"],
}

BASE = [("b1", 28), ("b2", 96), ("b3", 164), ("b4", 232), ("b5", 300), ("b6", 410)]
SHIFT_ONE = [("b2", 28), ("b3", 96), ("b4", 164), ("b5", 232), ("b6", 342), ("b7", 410)]
SHIFT_TWO = [("b3", 28), ("b4", 96), ("b5", 164), ("b6", 274), ("b7", 342), ("b8", 410)]
SHIFT_THREE = [("b4", 28), ("b5", 96), ("b6", 206), ("b7", 274), ("b8", 342), ("b9", 410)]


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def render(path: Path, layout: list[tuple[str, int]], font, *, hidden=(), low_contrast=()):
    image = Image.new("RGB", (1040, 520), (27, 32, 42))
    draw = ImageDraw.Draw(image)
    messages, boxes = [], []
    for logical_id, y in layout:
        line_boxes = []
        for line_index, text in enumerate(MESSAGES[logical_id]):
            x, top = 36 + line_index * 66, y + line_index * 42
            bounds = list(draw.textbbox((x, top), text, font=font, anchor="lt"))
            fill = (67, 72, 82) if logical_id in low_contrast else (240, 244, 250)
            draw.text((x, top), text, font=font, fill=fill, anchor="lt")
            line_boxes.append(bounds)
            if logical_id not in hidden:
                boxes.append({"text": text, "bbox": bounds, "confidence": 0.99,
                              "logical_id": logical_id})
        if logical_id in hidden:
            # Flat opaque rectangle models a completely covered chat row. It
            # contains no UI label that could itself become a chat candidate.
            draw.rectangle((22, y-8, 850, max(b[3] for b in line_boxes)+9), fill=(44, 48, 56))
            continue
        bounds = [min(b[0] for b in line_boxes), min(b[1] for b in line_boxes),
                  max(b[2] for b in line_boxes), max(b[3] for b in line_boxes)]
        messages.append({"logical_id": logical_id, "raw_text": "\n".join(MESSAGES[logical_id]),
                         "bbox": bounds, "line_boxes": line_boxes})
    image.save(path)
    return messages, boxes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1]/"samples/b")
    parser.add_argument("--font", type=Path, default=Path("C:/Windows/Fonts/msyh.ttc"))
    args = parser.parse_args()
    if not args.font.is_file():
        parser.error(f"missing font {args.font}; pass --font with a CJK-capable font")
    args.output.mkdir(parents=True, exist_ok=True)
    font = ImageFont.truetype(str(args.font), 30)
    plans = [
        ("initial", BASE, (), ()),
        ("opaque_occlusion", BASE, ("b2",), ()),
        ("scroll_while_occluded_append_ok", SHIFT_ONE, ("b2",), ()),
        ("recover_occluded_row", SHIFT_ONE, (), ()),
        ("low_contrast_wrapped_message", SHIFT_ONE, (), ("b5",)),
        ("scroll_append_gate_1", SHIFT_TWO, (), ()),
        ("same_pixels_improved_fixture_ocr", SHIFT_TWO, (), ()),
        ("scroll_append_distinct_gate_2", SHIFT_THREE, (), ()),
        ("unchanged", SHIFT_THREE, (), ()),
    ]
    image_frames, fixture_frames, fixture_manifest_frames = [], [], []
    for index, (case, layout, hidden, low) in enumerate(plans):
        filename = f"frame_{index:03}.png"
        captured_at = f"2026-10-31T11:00:{index:02}+08:00"
        expected, boxes = render(args.output/filename, layout, font, hidden=hidden, low_contrast=low)
        image_frames.append({"image": filename, "captured_at": captured_at, "case": case, "messages": expected})
        fixture_boxes = deepcopy(boxes)
        if index == 4:
            for box in fixture_boxes:
                if box["logical_id"] == "b5":
                    box["confidence"] = 0.45
                    if box["text"].startswith("Rin:"):
                        box["text"] = box["text"].replace("blue", "blve")
        if index == 5:
            for box in fixture_boxes:
                if box["logical_id"] == "b8":
                    box["text"] = "Alice: Meet at gate l"
                    box["confidence"] = 0.60
        # logical_id is annotation only. The actual fixture box objects expose
        # text/geometry/score; no tracker may see an annotation ID as evidence.
        for box in fixture_boxes:
            del box["logical_id"]
        fixture_frames.append({"captured_at": captured_at, "case": case,
                               "boxes": fixture_boxes, "messages": expected})
        fixture_manifest_frames.append({"image": filename, "captured_at": captured_at,
                                        "case": case, "messages": expected})
    write_json(args.output/"manifest.json", {
        "provenance": "Project-authored synthetic PNGs drawn with Pillow; not game screenshots.",
        "font": args.font.name, "frames": image_frames,
    })
    write_json(args.output/"fixture_manifest.json", {
        "provenance": "Ground truth for deterministic OCR-box fixture; does not describe measured OCR scores.",
        "frames": fixture_manifest_frames,
    })
    (args.output/"fixture_boxes.jsonl").write_text(
        "".join(json.dumps(frame, ensure_ascii=False)+"\n" for frame in fixture_frames), encoding="utf-8")
    expected_events = [
        [(f"b{i}", 1) for i in range(1, 7)],
        [], [("b7", 1)], [], [], [("b8", 1)], [("b8", 2)], [("b9", 1)], [],
    ]
    write_json(args.output/"expectations.json", {
        "scope": "Deterministic fixture expectations only; image OCR output may differ.",
        "max_missed_frames_required": 2,
        "unique_messages": 9,
        "total_events": 10,
        "frames": [{"frame_index": i, "case": plans[i][0],
                    "emitted_events": len(events),
                    "new_ids": [logical_id for logical_id, revision in events if revision == 1],
                    "revisions": [{"logical_id": logical_id, "revision": revision}
                                  for logical_id, revision in events if revision > 1],
                    "events": [{"logical_id": logical_id, "revision": revision}
                               for logical_id, revision in events]}
                   for i, events in enumerate(expected_events)],
    })
    print(f"Generated {len(plans)} B replay images plus deterministic fixtures in {args.output}")


if __name__ == "__main__":
    main()
