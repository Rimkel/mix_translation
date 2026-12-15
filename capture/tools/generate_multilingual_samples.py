"""Generate local Chinese/English/Japanese/Korean/Russian OCR replay inputs.

Only synthetic text is used. System font files are read, never redistributed.
Run from the project root with capture/.venv/Scripts/python.exe.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


MESSAGES = {
    "ml1": ("zh", ["小明: 我准备好了"]),
    "ml2": ("en", ["Alice: Meet at the north gate."]),
    "ml3": ("ja", ["Yuki: こんにちは"]),
    "ml4": ("ko", ["Min: 안녕하세요"]),
    "ml5": ("ru", ["Ivan: Привет всем"]),
    "ml6": ("en", ["OK"]),
    "ml7": ("en", ["OK"]),
    "ml8": ("ko", ["Min: 파란 열쇠를 가져오세요", "동쪽 문에서 기다리세요"]),
    "ml9": ("ru", ["Ivan: Я готов"]),
}


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def render(output: Path, name: str, placements, fonts):
    image = Image.new("RGB", (1320, 650), (24, 29, 38))
    draw = ImageDraw.Draw(image)
    messages, boxes = [], []
    for logical_id, top in placements:
        language, lines = MESSAGES[logical_id]
        font = fonts[language]
        line_boxes = []
        for index, line in enumerate(lines):
            left, y = 40 + index * 80, top + index * 48
            bbox = list(draw.textbbox((left, y), line, font=font, anchor="lt"))
            draw.text((left, y), line, font=font, fill=(242, 246, 252), anchor="lt")
            line_boxes.append(bbox)
            boxes.append({"text": line, "bbox": bbox, "confidence": 0.99})
        bbox = [min(box[0] for box in line_boxes), min(box[1] for box in line_boxes),
                max(box[2] for box in line_boxes), max(box[3] for box in line_boxes)]
        messages.append({"logical_id": logical_id, "language": language,
                         "raw_text": "\n".join(lines), "bbox": bbox, "line_boxes": line_boxes})
    image.save(output / name)
    return messages, boxes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).resolve().parents[1] / "samples" / "multilingual")
    parser.add_argument("--chinese-font", type=Path, default=Path("C:/Windows/Fonts/msyh.ttc"))
    parser.add_argument("--japanese-font", type=Path, default=Path("C:/Windows/Fonts/meiryo.ttc"))
    parser.add_argument("--korean-font", type=Path, default=Path("C:/Windows/Fonts/malgun.ttf"))
    parser.add_argument("--latin-font", type=Path, default=Path("C:/Windows/Fonts/arial.ttf"))
    parser.add_argument("--font-size", type=int, default=36)
    args = parser.parse_args()
    paths = {"zh": args.chinese_font, "ja": args.japanese_font,
             "ko": args.korean_font, "ru": args.latin_font, "en": args.latin_font}
    for path in paths.values():
        if not path.is_file():
            parser.error(f"Missing font {path}; supply an appropriate --*-font path")
    if args.font_size <= 0:
        parser.error("--font-size must be positive")
    fonts = {language: ImageFont.truetype(str(path), args.font_size)
             for language, path in paths.items()}
    args.output.mkdir(parents=True, exist_ok=True)
    initial = [(f"ml{index + 1}", 28 + index * 72) for index in range(7)]
    scrolled = [(logical_id, top - 144) for logical_id, top in initial[2:]]
    scrolled += [("ml8", 388), ("ml9", 532)]
    layouts = [("initial", initial), ("unchanged", initial), ("scroll_and_append", scrolled)]
    frames, fixture_frames = [], []
    for index, (case, placements) in enumerate(layouts):
        filename = f"frame_{index:03}.png"
        captured_at = f"2026-11-01T10:00:0{index}+08:00"
        messages, boxes = render(args.output, filename, placements, fonts)
        frames.append({"image": filename, "captured_at": captured_at,
                       "case": case, "messages": messages})
        fixture_frames.append({"captured_at": captured_at, "boxes": boxes})
    write_json(args.output / "manifest.json", {
        "provenance": "Project-authored synthetic PNGs drawn locally with Pillow; not game screenshots.",
        "fonts": {language: path.name for language, path in paths.items()},
        "font_size_px": args.font_size,
        "frames": frames,
    })
    (args.output / "fixture_boxes.jsonl").write_text(
        "".join(json.dumps(frame, ensure_ascii=False) + "\n" for frame in fixture_frames),
        encoding="utf-8")
    write_json(args.output / "expectations.json", {
        "unique_message_count": 9,
        "fixture_events_per_frame": [7, 0, 2],
        "same_text_distinct_logical_ids": ["ml6", "ml7"],
        "multiline_logical_id": "ml8",
        "scroll_dy_px": [0, 0, -144],
        "note": "Fixture expectations describe geometry/tracking, not measured OCR accuracy.",
    })
    print(f"Generated {len(frames)} annotated multilingual frames in {args.output}")


if __name__ == "__main__":
    main()
