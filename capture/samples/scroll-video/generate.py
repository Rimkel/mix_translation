"""Extract an annotated OCR replay from the existing synthetic chat video.

This does not read the desktop or use OCR. Truth comes from the video renderer's
original timeline, never from a recognizer result. The optional 734x284 resize
approximates the user's selected region size, not their original screen pixels.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import argparse
import hashlib
import json
from pathlib import Path

import cv2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--resize", type=int, nargs=2, default=(734, 284))
    args = parser.parse_args()
    if min(args.resize) <= 0:
        parser.error("resize dimensions must be positive")
    samples = Path(__file__).resolve().parents[1]
    source = samples/"simulator/chat_zh_ja_ko_demo.mp4"
    timeline_path = source.with_suffix(source.suffix+".timeline.json")
    timeline = json.loads(timeline_path.read_text(encoding="utf-8"))
    crop_x, crop_y, crop_w, crop_h = map(int, timeline["snapshots"][0]["chat_rect"])
    width, height = args.resize
    sx, sy = width/crop_w, height/crop_h
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    targets = [output/"manifest.json"] + [output/f"frame_{i:03}.png" for i in range(len(timeline["messages"]))]
    if any(path.exists() for path in targets):
        raise FileExistsError("Replay files already exist; choose a new --output directory")
    capture = cv2.VideoCapture(str(source))
    if not capture.isOpened():
        raise RuntimeError(f"Cannot open source video: {source}")
    fps = capture.get(cv2.CAP_PROP_FPS)
    base = datetime.fromisoformat("2026-11-03T20:00:00+08:00")
    frames = []
    try:
        for i, message in enumerate(timeline["messages"]):
            requested = message["at_seconds"]+0.2
            index = round(requested*fps)
            seconds = index/fps
            if not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                raise RuntimeError(f"Cannot seek source frame {index}")
            ok, image = capture.read()
            if not ok:
                raise RuntimeError(f"Cannot decode source frame {index}")
            crop = image[crop_y:crop_y+crop_h, crop_x:crop_x+crop_w]
            crop = cv2.resize(crop, (width, height), interpolation=cv2.INTER_CUBIC)
            filename = f"frame_{i:03}.png"
            if not cv2.imwrite(str(output/filename), crop):
                raise OSError(f"Cannot write {filename}")
            state = max((state for state in timeline["snapshots"] if state["time_seconds"] <= seconds),
                        key=lambda state: state["time_seconds"])
            grouped = {}
            for line in state["visible_lines"]:
                grouped.setdefault(line["message_id"], []).append(line)
            messages = []
            for logical_id, lines in grouped.items():
                boxes = [[(line["bbox"][0]-crop_x)*sx, (line["bbox"][1]-crop_y)*sy,
                          (line["bbox"][2]-crop_x)*sx, (line["bbox"][3]-crop_y)*sy]
                         for line in lines]
                messages.append({"logical_id": logical_id,
                                 "raw_text": "\n".join(line["text"] for line in lines),
                                 "source_text": lines[0]["original_text"],
                                 "bbox": [min(b[0] for b in boxes), min(b[1] for b in boxes),
                                          max(b[2] for b in boxes), max(b[3] for b in boxes)],
                                 "line_boxes": boxes})
            frames.append({"image": filename, "captured_at": (base+timedelta(seconds=seconds)).isoformat(),
                           "video_frame": index, "video_seconds": seconds, "case": "scroll_and_append",
                           "messages": messages})
    finally:
        capture.release()
    manifest = {"provenance": "Project-authored video crop, decoded and resized; not an original user screenshot.",
                "source_video": "../simulator/chat_zh_ja_ko_demo.mp4",
                "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "source_timeline": "../simulator/chat_zh_ja_ko_demo.mp4.timeline.json",
                "reference_crop": [crop_x, crop_y, crop_w, crop_h], "resize": [width, height],
                "resize_interpolation": "OpenCV INTER_CUBIC",
                "truth": "Renderer timeline visual lines; original unwrapped message is retained as source_text.",
                "captured_at_note": "Synthetic clock: base 2026-11-03T20:00:00+08:00 plus source video time.",
                "frames": frames}
    (output/"manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({"frames": len(frames), "output": str(output), "size": [width, height],
                      "visible_messages": sum(len(frame["messages"]) for frame in frames)}, ensure_ascii=True))


if __name__ == "__main__":
    main()
