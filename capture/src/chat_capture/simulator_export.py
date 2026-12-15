"""Deterministic local MP4/AVI export, using the same renderer as the player."""
from __future__ import annotations

from dataclasses import asdict
import json
import math
import os
from pathlib import Path
from uuid import uuid4

import cv2

from .simulator_render import LocalVideo, SceneRenderer, image_bgr


def export_video(background_path, script, output_path, style=None, fps=24, progress=None):
    if not math.isfinite(fps) or not 1 <= fps <= 60:
        raise ValueError("导出帧率必须在 1～60 之间")
    if script.duration_seconds <= 0:
        raise ValueError("导出视频的对话时长必须大于 0 秒")
    output = Path(output_path).expanduser().resolve()
    if output.suffix.lower() not in (".mp4", ".avi"):
        raise ValueError("导出文件请选择 .mp4 或 .avi")
    annotations = output.with_suffix(output.suffix+".timeline.json")
    if output.exists() or annotations.exists():
        raise FileExistsError("导出文件已存在，请选择新的文件名")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.stem}-{uuid4().hex}.partial{output.suffix}")
    writer = None
    try:
        renderer = SceneRenderer(script, style)
        frame_count = math.ceil(script.duration_seconds*fps)
        codec = "mp4v" if output.suffix.lower() == ".mp4" else "MJPG"
        writer = cv2.VideoWriter(str(temporary), cv2.VideoWriter_fourcc(*codec), fps, (1920, 1080))
        if not writer.isOpened():
            raise RuntimeError("本机无法创建该视频格式，可尝试 AVI")
        with LocalVideo(background_path) as video:
            for index in range(frame_count):
                seconds = index/fps
                writer.write(image_bgr(renderer.render(video.frame_at(seconds), seconds)))
                if progress and not progress(index+1, frame_count):
                    raise InterruptedError("已取消导出")
        writer.release()
        writer = None
        check = cv2.VideoCapture(str(temporary))
        try:
            if not check.isOpened() or int(check.get(cv2.CAP_PROP_FRAME_COUNT)) != frame_count:
                raise RuntimeError("导出视频帧数校验失败")
        finally:
            check.release()
        # Hard-link publication refuses to replace another file created during
        # export. Both paths belong to the user-selected output directory.
        os.link(temporary, output)
        temporary.unlink()
        snapshots = [renderer.snapshot(t) for t in sorted({0.0, *[m.at_seconds for m in script.messages],
                                                          max(0.0, (frame_count-1)/fps)})]
        report = {"background": str(Path(background_path).resolve()), "title": script.title,
                  "size": [1920, 1080], "fps": fps, "frames": frame_count,
                  "duration_seconds": frame_count/fps, "codec": codec,
                  "style": asdict(renderer.style), "messages": [asdict(m) for m in script.messages],
                  "snapshots": snapshots,
                  "provenance": "Synthetic chat video rendered locally; IDs are fixture labels, not game IDs."}
        with annotations.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        return {"video": str(output), "annotations": str(annotations), "frames": frame_count,
                "fps": fps, "duration_seconds": frame_count/fps}
    finally:
        if writer is not None:
            writer.release()
        if temporary.exists():
            temporary.unlink()
