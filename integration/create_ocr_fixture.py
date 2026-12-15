"""Create project-owned text pixels for a real OCR integration smoke test."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont


def main():
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    font_path = Path("C:/Windows/Fonts/meiryo.ttc")
    if not font_path.exists():
        raise SystemExit("This Windows test fixture requires the Meiryo font")
    font = ImageFont.truetype(str(font_path), 34)
    image = Image.new("RGB", (900, 240), "white")
    draw = ImageDraw.Draw(image)
    draw.text((30, 25), "I'm going to eat dinner.", font=font, fill="black")
    draw.text((30, 125), "お風呂に入ってきます。", font=font, fill="black")
    image.save(folder / "chat.png")
    (folder / "manifest.json").write_text(json.dumps({
        "provenance": "Synthetic local text pixels, not a game screenshot; OCR is real.",
        "frames": [{"image": "chat.png", "captured_at": datetime.now(timezone.utc).isoformat()}],
    }, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
