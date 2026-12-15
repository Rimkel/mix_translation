"""Map a selected DXcam output-pixel ROI to Qt's global logical coordinates."""
import json
import math
from pathlib import Path

from PySide6.QtCore import QRect
from .display_mapping import native_monitors


def _device_key(value):
    # Windows APIs may differ in escaping the device prefix, never in DISPLAYn.
    return value.replace("\\", "").replace(".", "").casefold()


def _matches_native_geometry(screen, monitor):
    geometry, ratio = screen.geometry(), screen.devicePixelRatio()
    # Qt on Windows preserves native virtual-desktop screen origins while
    # scaling screen sizes. Do not multiply the origin by this screen's DPR:
    # mixed-DPI monitors can otherwise be confused with another display.
    return (math.isfinite(ratio) and ratio > 0 and geometry.x() == monitor.left and
            geometry.y() == monitor.top and
            abs(geometry.width() * ratio - monitor.width) <= 2 and
            abs(geometry.height() * ratio - monitor.height) <= 2)


def _screen_for_output(name, screens, monitors):
    key = _device_key(name)
    matching = [screen for screen in screens if _device_key(screen.name()) == key]
    if len(matching) == 1:
        return matching[0], None
    if matching:
        raise ValueError("Capture output matches multiple Qt screens")
    monitors = native_monitors() if monitors is None else monitors
    devices = [monitor for monitor in monitors if _device_key(monitor.device) == key]
    if len(devices) != 1:
        raise ValueError("Capture device is missing or ambiguous in the native display inventory")
    monitor = devices[0]
    candidates = [screen for screen in screens if _matches_native_geometry(screen, monitor)]
    if len(candidates) != 1:
        raise ValueError("Capture device cannot be uniquely matched to Qt screen geometry")
    screen = candidates[0]
    reverse = [item for item in monitors if _matches_native_geometry(screen, item)]
    if len(reverse) != 1:
        raise ValueError("Qt screen geometry matches multiple native display devices")
    # A known device-name label must not contradict the geometry fallback.
    named_devices = [item for item in monitors if _device_key(item.device) == _device_key(screen.name())]
    if named_devices and any(_device_key(item.device) != key for item in named_devices):
        raise ValueError("Qt device identity contradicts native display geometry")
    return screen, monitor


def map_capture_region(config, screens, monitors=None):
    if (config.get("config_version") != "1" or config.get("backend") != "dxcam" or
            config.get("coordinate_space") != "output_pixels"):
        raise ValueError("Unsupported capture region format")
    name = config.get("output_name")
    if not isinstance(name, str) or not name:
        raise ValueError("Capture output has no display identity")
    screen, monitor = _screen_for_output(name, screens, monitors)
    geometry, ratio = screen.geometry(), screen.devicePixelRatio()
    for key in ("left", "top", "width", "height", "output_width", "output_height"):
        if type(config.get(key)) is not int or config[key] < (0 if key in ("left", "top") else 1):
            raise ValueError("Invalid capture region dimensions")
    if (config["left"] + config["width"] > config["output_width"] or
            config["top"] + config["height"] > config["output_height"] or not math.isfinite(ratio) or ratio <= 0 or
            (monitor is not None and (monitor.width != config["output_width"] or
                                      monitor.height != config["output_height"])) or
            abs(geometry.width() * ratio - config["output_width"]) > 2 or
            abs(geometry.height() * ratio - config["output_height"]) > 2):
        raise ValueError("Capture output geometry changed; select the region again")
    left, top = math.floor(config["left"] / ratio), math.floor(config["top"] / ratio)
    right = math.ceil((config["left"] + config["width"]) / ratio)
    bottom = math.ceil((config["top"] + config["height"]) / ratio)
    return QRect(geometry.x() + left, geometry.y() + top, right - left, bottom - top)


class CaptureExclusion:
    """A selection file is immutable for one run; screen geometry is rechecked."""
    def __init__(self, path, notify):
        self.notify, self.config, self.error, self._last_error = notify, None, None, None
        self.failure_reason = None
        if path:
            try:
                self.config = json.loads(Path(path).read_text(encoding="utf-8"))
                if not isinstance(self.config, dict):
                    raise ValueError("Region must be an object")
            except (OSError, ValueError):
                self.error = "采集区域文件无法读取"

    def regions(self, screens):
        if self.config is None and self.error is None:
            return []
        try:
            if self.error:
                raise ValueError(self.error)
            result = [map_capture_region(self.config, screens)]
        except (ValueError, TypeError, AttributeError) as exc:
            self.failure_reason = str(exc)
            if self._last_error is None:
                self.notify("采集区域无法可靠映射到当前屏幕；悬浮窗已隐藏，请重新选区并重启")
            self._last_error = True
            return [screen.geometry() for screen in screens] or [QRect(-100000, -100000, 200000, 200000)]
        self._last_error = None
        self.failure_reason = None
        return result
