"""Reproduce the six-line Korean/Russian nickname and short-reply probe.

The image is synthetic, not a screenshot. Fonts are read from Windows without
copying their files into the project. The default input truth includes spaces
after every colon even where the OCR model omits them.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


LINES = [
    ("ko", "Min: 네"),
    ("ko", "Min: 예"),
    ("ru", "Ivan: Да"),
    ("ru", "Ivan: Нет"),
    ("ko", "민수: 안녕하세요"),
    ("ru", "Иван: Привет"),
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path,
                        default=Path(__file__).resolve().parents[1] / "samples" / "multilingual")
    parser.add_argument("--korean-font", type=Path, default=Path("C:/Windows/Fonts/malgun.ttf"))
    parser.add_argument("--russian-font", type=Path, default=Path("C:/Windows/Fonts/arial.ttf"))
    args = parser.parse_args()
    font_paths = {"ko": args.korean_font, "ru": args.russian_font}
    for path in font_paths.values():
        if not path.is_file():
            parser.error(f"Missing font {path}; supply an appropriate --*-font path")
    fonts = {language: ImageFont.truetype(str(path), 36)
             for language, path in font_paths.items()}
    image = Image.new("RGB", (750, 400), (24, 29, 38))
    draw = ImageDraw.Draw(image)
    messages = []
    for index, (language, text) in enumerate(LINES):
        position = (30, 20 + index * 60)
        bbox = list(draw.textbbox(position, text, font=fonts[language], anchor="lt"))
        draw.text(position, text, font=fonts[language], fill=(242, 246, 252), anchor="lt")
        messages.append({"logical_id": f"nickname{index + 1}", "language": language,
                         "raw_text": text, "bbox": bbox, "line_boxes": [bbox]})
    args.output.mkdir(parents=True, exist_ok=True)
    image.save(args.output / "nicknames.png")
    manifest = {
        "provenance": "Project-authored synthetic text drawn locally with Pillow; not a screenshot.",
        "fonts": {language: path.name for language, path in font_paths.items()},
        "font_size_px": 36,
        "frames": [{"image": "nicknames.png", "captured_at": "2026-11-01T10:01:00+08:00",
                    "case": "short_replies_and_native_script_nicknames", "messages": messages}],
    }
    (args.output / "nicknames.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Generated six annotated nickname messages in {args.output}")


if __name__ == "__main__":
    main()
