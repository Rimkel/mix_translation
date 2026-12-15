"""Local screen-region configuration and image-fit coordinate conversion.

All rectangles use physical pixels relative to one DXcam output. No desktop
origins or Qt device-independent screen coordinates are persisted.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
from uuid import uuid4

from .protocol import timestamp, validate_timestamp


def _integer(value, name, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def validate_region(config: dict, output_info: dict | None = None) -> dict:
    """Return a validated copy; changed display geometry requires reselection."""
    if not isinstance(config, dict):
        raise ValueError("region configuration must be an object")
    result = dict(config)
    for name, expected in (("config_version", "1"), ("coordinate_space", "output_pixels"), ("backend", "dxcam")):
        if result.get(name) != expected:
            raise ValueError(f"region {name} must be {expected!r}")
    for name in ("device_idx", "output_idx", "left", "top"):
        _integer(result.get(name), name)
    for name in ("output_width", "output_height", "width", "height"):
        _integer(result.get(name), name, 1)
    if result["left"] + result["width"] > result["output_width"] or result["top"] + result["height"] > result["output_height"]:
        raise ValueError("region is outside the selected output")
    created_at = result.get("created_at")
    if not isinstance(created_at, str):
        raise ValueError("region created_at must be a timezone timestamp")
    validate_timestamp(created_at)
    if "captured_at" in result:
        if not isinstance(result["captured_at"], str):
            raise ValueError("region captured_at must be a timezone timestamp")
        validate_timestamp(result["captured_at"])
    if "output_name" in result and (not isinstance(result["output_name"], str) or not result["output_name"].strip()):
        raise ValueError("region output_name must be a nonempty string when provided")
    if "target_window" in result:
        target = result["target_window"]
        if not isinstance(target, dict) or set(target) != {"hwnd", "pid"}:
            raise ValueError("region target_window requires hwnd and pid")
        result["target_window"] = {key: _integer(value, key, 1) for key, value in target.items()}
    if output_info is not None:
        if not isinstance(output_info, dict):
            raise ValueError("output_info must be an object")
        for name in ("device_idx", "output_idx"):
            _integer(output_info.get(name), name)
            if result[name] != output_info[name]:
                raise ValueError(f"region {name} differs from current output; select the region again")
        for saved_name, live_name in (("output_width", "width"), ("output_height", "height")):
            _integer(output_info.get(live_name), live_name, 1)
            if result[saved_name] != output_info[live_name]:
                raise ValueError("output resolution changed; select the region again")
        if result.get("output_name") and result["output_name"] != output_info.get("output_name"):
            raise ValueError("output identity changed or is unavailable; select the region again")
    return result


def build_region(selection: dict, output_info: dict) -> dict:
    """Combine a physical image selection with the observed output descriptor."""
    result = {
        "config_version": "1", "coordinate_space": "output_pixels", "backend": "dxcam",
        "device_idx": output_info["device_idx"], "output_idx": output_info["output_idx"],
        "output_width": output_info["width"], "output_height": output_info["height"],
        "left": selection["left"], "top": selection["top"],
        "width": selection["width"], "height": selection["height"], "created_at": timestamp(),
    }
    for name in ("output_name", "captured_at"):
        if output_info.get(name) is not None:
            result[name] = output_info[name]
    return validate_region(result, output_info)


def load_region(path: str | Path | dict, output_info: dict | None = None) -> dict:
    if isinstance(path, dict):
        return validate_region(path, output_info)
    with Path(path).open(encoding="utf-8") as stream:
        return validate_region(json.load(stream), output_info)


def save_region(path: str | Path, config: dict, overwrite: bool = False) -> dict:
    """Commit UTF-8 without BOM atomically; existing files need explicit opt-in.

    A same-directory temporary file is hard-linked into place for no-overwrite
    saves (NTFS supports this). If the filesystem cannot atomically link, the
    operation fails explicitly rather than risking an existing configuration.
    """
    config = validate_region(config)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary, path)
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return config


def fit_image_rect(image_size: tuple[int, int], canvas_size: tuple[float, float]) -> tuple[float, float, float, float]:
    """Image's displayed (left,top,width,height), accounting for letterboxing."""
    iw, ih = image_size
    cw, ch = canvas_size
    if not all(math.isfinite(v) and v > 0 for v in (iw, ih, cw, ch)):
        raise ValueError("image/canvas sizes must be positive and finite")
    scale = min(cw / iw, ch / ih)
    width, height = iw * scale, ih * scale
    return (cw-width)/2, (ch-height)/2, width, height


def selection_to_pixels(start: tuple[float, float], end: tuple[float, float],
                        image_size: tuple[int, int], canvas_size: tuple[float, float]) -> dict | None:
    """Map a drag in widget coordinates to a clamped physical-pixel rectangle.

    Uses actual image/view dimensions, not desktop positions or a presumed DPI.
    Reversed drags are equivalent. Bounds include touched pixels and exclude the
    right/bottom endpoint, matching NumPy/DXcam crop semantics.
    """
    if not all(math.isfinite(v) for v in (*start, *end)):
        raise ValueError("selection points must be finite")
    x, y, width, height = fit_image_rect(image_size, canvas_size)
    iw, ih = image_size
    points = [(max(0.0, min(float(iw), (p[0]-x)*iw/width)),
               max(0.0, min(float(ih), (p[1]-y)*ih/height))) for p in (start, end)]
    left = math.floor(min(p[0] for p in points)+1e-9)
    top = math.floor(min(p[1] for p in points)+1e-9)
    right = math.ceil(max(p[0] for p in points)-1e-9)
    bottom = math.ceil(max(p[1] for p in points)-1e-9)
    if right <= left or bottom <= top:
        return None
    return {"left": left, "top": top, "width": right-left, "height": bottom-top}
