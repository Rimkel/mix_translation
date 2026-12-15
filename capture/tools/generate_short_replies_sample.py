"""Reproduce a small OCR challenge; no camera access or model inference.

This image preserves an observed Latin-lookalike routing failure and short-text
recognition limitations. Windows font files are read without redistribution.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


LINES = [
    ("short-ru-ya", "ru", "Я"),
    ("short-ru-net", "ru", "Нет"),
    ("short-ru-privet", "ru", "привет"),
    ("short-ko-ye", "ko", "예"),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).resolve().parents[1] / "samples" / "multilingual")
    parser.add_argument("--russian-font", type=Path, default=Path("C:/Windows/Fonts/arial.ttf"))
    parser.add_argument("--korean-font", type=Path, default=Path("C:/Windows/Fonts/malgun.ttf"))
    args = parser.parse_args()
    paths = {"ru": args.russian_font, "ko": args.korean_font}
    for path in paths.values():
        if not path.is_file():
            parser.error(f"Missing font: {path}; supply an appropriate --*-font path")
    font_size = 36
    fonts = {language: ImageFont.truetype(str(path), font_size) for language, path in paths.items()}
    image = Image.new("RGB", (750, 300), (24, 24, 24))
    draw = ImageDraw.Draw(image)
    messages = []
    for index, (logical_id, language, text) in enumerate(LINES):
        origin = (30, 15 + index * 68)
        font = fonts[language]
        bbox = list(draw.textbbox(origin, text, font=font))
        draw.text(origin, text, font=font, fill=(240, 240, 240))
        messages.append({"logical_id": logical_id, "language": language,
                         "raw_text": text, "bbox": bbox, "line_boxes": [bbox],
                         "draw_origin": list(origin), "font": paths[language].name})
    args.output.mkdir(parents=True, exist_ok=True)
    image.save(args.output / "short-replies.png")
    manifest = {
        "provenance": "Project-authored synthetic text, reproduced from an in-memory OCR review; not a game screenshot.",
        "generator": "capture/tools/generate_short_replies_sample.py",
        "canvas": {"width": 750, "height": 300, "background_rgb": [24, 24, 24],
                   "foreground_rgb": [240, 240, 240], "font_size_px": font_size,
                   "row_spacing_px": 68, "pillow_anchor": "default"},
        "fonts": {language: {"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                  for language, path in paths.items()},
        "note": "These are literal ground-truth texts. In particular, Russian Нет is not Latin HeT. Short glyphs may remain inexact; do not treat this challenge as all-passing accuracy evidence.",
        "frames": [{"image": "short-replies.png", "captured_at": "2026-11-01T10:05:00+08:00",
                    "case": "short_native_scripts_and_latin_lookalikes", "messages": messages}],
    }
    (args.output / "short-replies.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Generated annotated short-replies challenge in {args.output}")


if __name__ == "__main__":
    main()
