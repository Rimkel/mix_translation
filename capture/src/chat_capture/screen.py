"""Synchronous Windows DXcam adapter, in physical pixels of one output.

DXcam 0.3.0 public APIs provide formatted enumeration and camera width/height.
Optional output names and fresh mode checks use its pinned internal Output
descriptor, isolated here; no other module depends on that private structure.
No worker/ring buffer is started and no fixture fallback is permitted.
"""
from __future__ import annotations

import re
import sys

from .stdio import diagnostic_stdout


class ScreenCaptureError(RuntimeError):
    """An actual desktop output could not be captured safely."""


def _index(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def _import_dxcam():
    if sys.platform != "win32":
        raise ScreenCaptureError("DXcam screen capture requires Windows 10/11 and an interactive desktop")
    try:
        with diagnostic_stdout():
            import dxcam
        return dxcam
    except ImportError as exc:
        raise ScreenCaptureError("DXcam is unavailable; install capture's live dependencies") from exc
    except Exception as exc:
        raise ScreenCaptureError(f"DXcam could not enumerate displays: {exc}; check the interactive desktop/GPU driver") from exc


def _output_name(module, device_idx, output_idx):
    """Optional stable DXGI name; public formatted output_info omits it."""
    try:
        return str(getattr(module, "__factory").outputs[device_idx][output_idx].devicename)
    except (AttributeError, IndexError, TypeError):
        return None


def list_outputs():
    """Enumerate outputs without opening a capture camera; stdout stays clean."""
    module = _import_dxcam()
    try:
        with diagnostic_stdout():
            description = module.output_info()
    except Exception as exc:
        raise ScreenCaptureError(f"Cannot enumerate DXcam outputs: {exc}") from exc
    outputs = []
    pattern = re.compile(r"^Device\[(\d+)\] Output\[(\d+)\]:\s*Res:\((\d+),\s*(\d+)\)\s*Rot:(\d+)\s*Primary:(True|False)$")
    for line in description.splitlines():
        if not line.strip():
            continue
        match = pattern.fullmatch(line.strip())
        if match is None:
            raise ScreenCaptureError("Unsupported DXcam output_info format; expected pinned DXcam 0.3.0")
        device, output, width, height, rotation = map(int, match.groups()[:5])
        info = {"backend": "dxcam", "device_idx": device, "output_idx": output,
                "width": width, "height": height, "rotation": rotation,
                "primary": match.group(6) == "True"}
        name = _output_name(module, device, output)
        if name:
            info["output_name"] = name
        outputs.append(info)
    return outputs


class DXcamSource:
    """One owned DXGI camera; call close or use with to release it.

    grab returns caller-owned uint8 BGR pixels, or None if no initial frame is
    yet available. Static desktops may reuse DXcam's last successful same-region
    acquisition (new_frame_only=False), not an asynchronous stale ring buffer.
    The live runner should bound None retries and record its own capture time.
    """

    def __init__(self, device_idx=0, output_idx=0):
        _index(device_idx, "device_idx")
        _index(output_idx, "output_idx")
        self._camera = None
        self._closed = False
        self._info = {}
        module = _import_dxcam()
        try:
            with diagnostic_stdout():
                camera = module.create(device_idx=device_idx, output_idx=output_idx,
                                       output_color="BGR", processor_backend="cv2", backend="dxgi")
            if camera is None:
                raise ScreenCaptureError("DXcam did not return a camera")
            self._camera = camera
            if getattr(camera, "is_capturing", False):
                # DXcam caches cameras per output. Do not take ownership of a
                # threaded camera belonging to another caller in this process.
                self._camera = None
                raise ScreenCaptureError("This DXcam output is already capturing in this process; stop the other camera first")
            width, height = int(camera.width), int(camera.height)
            if min(width, height) <= 0:
                raise ScreenCaptureError("DXcam output has no valid dimensions")
            self._info = {"backend": "dxcam", "device_idx": device_idx, "output_idx": output_idx,
                          "width": width, "height": height,
                          "rotation": int(getattr(camera, "rotation_angle", 0))}
            descriptor = getattr(camera, "_output", None)
            name = str(getattr(descriptor, "devicename", "")) or _output_name(module, device_idx, output_idx)
            if name:
                self._info["output_name"] = name
            self._check_output()
        except Exception as exc:
            self.close()
            if isinstance(exc, ScreenCaptureError):
                raise
            raise ScreenCaptureError(
                f"Cannot open DXcam device {device_idx} output {output_idx}: {exc}. "
                "Run in the signed-in interactive desktop; check capture permission, display indices and GPU driver."
            ) from exc

    @property
    def info(self):
        return dict(self._info)

    def window_snapshot(self):
        """Use the same DXGI physical origin as the selected output."""
        from .visibility import windows_on_output
        self._check_output()
        output = getattr(self._camera, "_output", None)
        coordinates = getattr(getattr(output, "desc", None), "DesktopCoordinates", None)
        if coordinates is None:
            raise ScreenCaptureError("Cannot map the chat window to the selected display")
        return windows_on_output((coordinates.left, coordinates.top))

    def _check_output(self):
        camera = self._camera
        if camera is None or self._closed or getattr(camera, "is_released", False):
            raise ScreenCaptureError("DXcam source is closed")
        descriptor = getattr(camera, "_output", None)
        if descriptor is not None:
            update = getattr(descriptor, "update_desc", None)
            if callable(update):
                update()
            if getattr(descriptor, "attached_to_desktop", True) is False:
                raise ScreenCaptureError("Selected display is disconnected; select a region again")
            name = getattr(descriptor, "devicename", None)
            if name and self._info.get("output_name") and str(name) != self._info["output_name"]:
                raise ScreenCaptureError("Selected display changed; select a region again")
            size = getattr(descriptor, "resolution", (camera.width, camera.height))
            rotation = getattr(descriptor, "rotation_angle", self._info["rotation"])
        else:
            size = (camera.width, camera.height)
            rotation = getattr(camera, "rotation_angle", self._info["rotation"])
        expected = (self._info["width"], self._info["height"])
        if tuple(size) != expected or (camera.width, camera.height) != expected or rotation != self._info["rotation"]:
            raise ScreenCaptureError("Display resolution/rotation changed; stop capture and select a region again")

    def _region(self, region):
        if region is None:
            return None, (self._info["height"], self._info["width"], 3)
        if not isinstance(region, dict):
            raise ValueError("region must be a dictionary in output pixels")
        values = []
        for key in ("left", "top", "width", "height"):
            value = region.get(key)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"region.{key} must be an integer")
            values.append(value)
        left, top, width, height = values
        if min(left, top) < 0 or min(width, height) <= 0 or left+width > self._info["width"] or top+height > self._info["height"]:
            raise ValueError("region is outside the selected output")
        for key in ("device_idx", "output_idx", "output_name"):
            if key in region and key in self._info and region[key] != self._info[key]:
                raise ValueError(f"saved region {key} does not match this output")
        for config_key, info_key in (("output_width", "width"), ("output_height", "height")):
            if config_key in region and region[config_key] != self._info[info_key]:
                raise ValueError("saved region output dimensions changed; select again")
        return (left, top, left+width, top+height), (height, width, 3)

    def grab(self, region=None, *, new_frame_only=False):
        rect, expected_shape = self._region(region)
        try:
            self._check_output()
            with diagnostic_stdout():
                frame = self._camera.grab(region=rect, copy=True, new_frame_only=new_frame_only)
            self._check_output()
            if frame is None:
                return None
            import numpy as np
            if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.shape != expected_shape:
                raise ScreenCaptureError(f"DXcam returned invalid BGR frame; expected uint8 {expected_shape}")
            # Independent ownership even if an alternate camera ignores copy=True.
            return np.array(frame, copy=True, order="C")
        except Exception as exc:
            self.close()
            if isinstance(exc, ScreenCaptureError):
                raise
            raise ScreenCaptureError(
                f"Screen acquisition failed: {exc}; check unlocked interactive desktop/display access and restart capture"
            ) from exc

    def close(self):
        if self._closed:
            return
        self._closed = True
        camera, self._camera = self._camera, None
        if camera is not None:
            try:
                with diagnostic_stdout():
                    camera.release()
            except Exception as exc:
                print(f"capture cleanup warning: DXcam release failed: {exc}", file=sys.stderr)

    def __enter__(self):
        if self._closed:
            raise ScreenCaptureError("DXcam source is closed")
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False
