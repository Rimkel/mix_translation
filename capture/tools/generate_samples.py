"""Generate annotated synthetic OCR inputs; no game screenshot is used.

Run from the project root:
    capture/.venv/Scripts/python.exe capture/tools/generate_samples.py
Fonts are read from Windows and never copied into the repository.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


MESSAGES = {
    "m1": ["Alice: Meet at the north gate."],
    "m2": ["小明: 我准备好了"],
    "m3": ["Yuki: こんにちは"],
    "m4": ["OK"],
    "m5": ["OK"],
    "m6": ["Rin: Bring the blue key", "and wait at the east gate."],
    "m7": ["Bo: Ready when you are."],
    "m8": ["小明: 出发吧"],
}


def dump(path: Path, obj: object) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def render(
    output: Path,
    filename: str,
    placements: list[tuple[str, int]],
    font_path: Path,
    japanese_font_path: Path,
    *,
    challenge: bool = False,
) -> tuple[list[dict], list[dict]]:
    size = 18 if challenge else 30
    font = ImageFont.truetype(str(font_path), size)
    japanese_font = ImageFont.truetype(str(japanese_font_path), size)
    image = Image.new("RGB", (1040, 520), (27, 32, 42))
    draw = ImageDraw.Draw(image)
    if challenge:
        # A deterministic textured scene under a translucent-looking chat panel.
        # This is flattened RGB, not an actual transparent game overlay.
        rng = random.Random(20261031)
        for _ in range(600):
            x, y = rng.randrange(1040), rng.randrange(520)
            draw.rectangle((x, y, x + rng.randrange(10, 90), y + rng.randrange(4, 30)),
                           fill=tuple(rng.randrange(24, 75) for _ in range(3)))
        panel = Image.new("RGBA", image.size, (8, 12, 22, 135))
        image = Image.alpha_composite(image.convert("RGBA"), panel).convert("RGB")
        draw = ImageDraw.Draw(image)
    expected, boxes = [], []
    for logical_id, top in placements:
        lines = MESSAGES[logical_id]
        line_boxes = []
        for line_index, text in enumerate(lines):
            left = 36 + (66 if line_index else 0)
            y = top + line_index * (28 if challenge else 42)
            line_font = japanese_font if logical_id == "m3" else font
            # anchor=lt makes fixture geometry independent of font ascenders.
            bounds = list(draw.textbbox((left, y), text, font=line_font, anchor="lt"))
            draw.text((left, y), text, font=line_font, fill=(240, 244, 250), anchor="lt")
            line_boxes.append(bounds)
            boxes.append({"text": text, "bbox": bounds, "confidence": 0.99})
        bounds = [min(b[0] for b in line_boxes), min(b[1] for b in line_boxes),
                  max(b[2] for b in line_boxes), max(b[3] for b in line_boxes)]
        expected.append({"logical_id": logical_id, "raw_text": "\n".join(lines),
                         "bbox": bounds, "line_boxes": line_boxes})
    image.save(output / filename)
    return expected, boxes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).resolve().parents[1] / "samples")
    parser.add_argument("--font", type=Path, default=Path("C:/Windows/Fonts/msyh.ttc"))
    parser.add_argument("--japanese-font", type=Path, default=Path("C:/Windows/Fonts/meiryo.ttc"))
    args = parser.parse_args()
    for font in (args.font, args.japanese_font):
        if not font.is_file():
            parser.error(f"Missing font {font}; pass --font / --japanese-font")
    args.output.mkdir(parents=True, exist_ok=True)
    placements = [
        [("m1", 28), ("m2", 96), ("m3", 164), ("m4", 232), ("m5", 300), ("m6", 368)],
        [("m1", 28), ("m2", 96), ("m3", 164), ("m4", 232), ("m5", 300), ("m6", 368)],
        [("m3", 28), ("m4", 96), ("m5", 164), ("m6", 232), ("m7", 342), ("m8", 410)],
    ]
    frames, fixture_frames = [], []
    for index, layout in enumerate(placements, 1):
        filename = f"frame_{index:03}.png"
        captured_at = f"2026-10-31T10:00:0{index - 1}+08:00"
        expected, boxes = render(args.output, filename, layout, args.font, args.japanese_font)
        frames.append({"image": filename, "captured_at": captured_at, "messages": expected})
        fixture_frames.append({"captured_at": captured_at, "boxes": boxes})
    dump(args.output / "manifest.json", {
        "provenance": "Synthetic text drawn locally with Pillow; not game screenshots.",
        "fonts": {"default": args.font.name, "japanese": args.japanese_font.name},
        "frames": frames,
    })
    (args.output / "fixture_boxes.jsonl").write_text(
        "".join(json.dumps(frame, ensure_ascii=False) + "\n" for frame in fixture_frames),
        encoding="utf-8",
    )
    # OCR correction is deterministic fixture evidence, not a claim that an OCR
    # engine actually produced this particular typo.
    first = {"captured_at": "2026-10-31T10:01:00+08:00", "boxes": [
        {"text": "Rin: Bring the blve key", "bbox": [36, 28, 380, 60], "confidence": 0.72}]}
    second = {"captured_at": "2026-10-31T10:01:01+08:00", "boxes": [
        {"text": "Rin: Bring the blue key", "bbox": [36, 28, 380, 60], "confidence": 0.98}]}
    (args.output / "correction_boxes.jsonl").write_text(
        "".join(json.dumps(frame, ensure_ascii=False) + "\n" for frame in (first, second)),
        encoding="utf-8",
    )
    challenge_messages, _ = render(args.output, "challenge_small_text.png", placements[0],
                                   args.font, args.japanese_font, challenge=True)
    dump(args.output / "challenge_manifest.json", {"frames": [{
        "image": "challenge_small_text.png", "captured_at": "2026-10-31T10:02:00+08:00",
        "messages": challenge_messages,
    }]})
    print(f"Generated {len(frames)} replay frames and one small-text challenge in {args.output}")


if __name__ == "__main__":
    main()
