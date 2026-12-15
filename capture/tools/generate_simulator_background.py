"""Create a quiet, seamless synthetic background for the local chat simulator.

No external media, fonts, audio, desktop access, or network are involved. The
coarse color field and distant silhouettes move periodically over one cycle.
Run from the project root using capture/.venv/Scripts/python.exe.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import time
from uuid import uuid4

import cv2
import numpy as np


def render_frame(index: int, count: int, width: int, height: int):
    """Return BGR pixels; index=count exactly repeats index=0 before encoding."""
    phase = 2 * math.pi * index / count
    # Render a low-frequency color field, avoiding fine texture behind small text.
    x = np.linspace(0, 1, 320, dtype=np.float32)[None, :]
    y = np.linspace(0, 1, 180, dtype=np.float32)[:, None]
    center_x = 0.69 + 0.055 * math.sin(phase)
    center_y = 0.27 + 0.025 * math.cos(phase)
    glow = np.exp(-((x - center_x) ** 2 / 0.12 + (y - center_y) ** 2 / 0.16))
    mist = 0.5 + 0.5 * np.sin(2.5 * x + 1.7 * y + 0.13 * math.sin(phase))
    blue = np.broadcast_to(91 - 35 * y, glow.shape) + 24 * glow + 3 * mist
    green = np.broadcast_to(69 - 24 * y, glow.shape) + 26 * glow + 3 * mist
    red = np.broadcast_to(47 - 15 * y, glow.shape) + 21 * glow + 2 * mist
    small = np.clip(np.stack((blue, green, red), axis=2), 0, 255).astype(np.uint8)
    frame = cv2.resize(small, (width, height), interpolation=cv2.INTER_LINEAR)
    # Silhouettes stay in the lower half and have very small periodic motion.
    xs = np.linspace(0, width - 1, 96)
    normalized = xs / width
    layers = (
        (0.61, 0.046, 0.0035, (70, 65, 48)),
        (0.72, 0.037, 0.0025, (57, 58, 43)),
        (0.86, 0.027, 0.0015, (44, 48, 37)),
    )
    for layer, (baseline, amplitude, drift, color) in enumerate(layers):
        ridge = (baseline + amplitude * np.sin(normalized * (7.5 + layer) + layer)
                 + amplitude * 0.38 * np.cos(normalized * 16.0 + 0.8 * layer)
                 + drift * math.sin(phase + layer))
        points = np.column_stack((xs, ridge * height)).round().astype(np.int32)
        polygon = np.vstack((points, [[width - 1, height - 1], [0, height - 1]]))
        cv2.fillPoly(frame, [polygon], color, lineType=cv2.LINE_AA)
    return frame


def generate(output: Path, width=1920, height=1080, fps=30.0, duration=10.0, overwrite=False):
    if not output.suffix.lower() == ".mp4":
        raise ValueError("output must end in .mp4 (mp4v codec)")
    if output.exists() and not overwrite:
        raise FileExistsError(f"Refusing to overwrite {output}; use --overwrite")
    if (width % 2 or height % 2 or not 320 <= width <= 3840 or not 180 <= height <= 2160):
        raise ValueError("even width/height required, between 320x180 and 3840x2160")
    if not math.isfinite(fps) or not 1 <= fps <= 60:
        raise ValueError("fps must be finite and in [1,60]")
    if not math.isfinite(duration) or not 1 <= duration <= 60:
        raise ValueError("duration must be finite and in [1,60]")
    count = round(fps * duration)
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.stem}-{uuid4().hex}.mp4")
    writer = cv2.VideoWriter(str(temporary), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    if not writer.isOpened():
        raise RuntimeError("OpenCV could not open the mp4v encoder")
    started = time.perf_counter()
    try:
        for index in range(count):
            writer.write(render_frame(index, count, width, height))
    finally:
        writer.release()
    try:
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("video encoder produced no file")
        if overwrite:
            os.replace(temporary, output)
        else:
            # Same-volume atomic publication without racing another generator.
            os.link(temporary, output)
            temporary.unlink()
    finally:
        if temporary.exists():
            temporary.unlink()
    return {"path": str(output), "width": width, "height": height, "fps": fps,
            "frames": count, "duration_seconds": count / fps, "codec": "mp4v",
            "bytes": output.stat().st_size,
            "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "generation_seconds": time.perf_counter() - started,
            "source": "Project-authored procedural color field and distant silhouettes; no external media.",
            "generator": "capture/tools/generate_simulator_background.py",
            "loop": "Analytic period; render_frame(count) equals render_frame(0). Last encoded frame precedes first by 1/fps seconds.",
            "audio": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1]/"samples/simulator/background.mp4")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--fps", type=float, default=30)
    parser.add_argument("--duration", type=float, default=10)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    try:
        metadata = args.output.with_name("background-source.json")
        if metadata.exists() and not args.overwrite:
            raise FileExistsError(f"Metadata exists: {metadata}; refusing overwrite without --overwrite")
        report = generate(args.output, args.width, args.height, args.fps, args.duration, args.overwrite)
        metadata.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"background generation failed: {exc}\n")


if __name__ == "__main__":
    main()
