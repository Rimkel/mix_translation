"""Pin a screen crop to one top-level window without inspecting window content."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from functools import lru_cache
import sys

_WS_EX_LAYERED = 0x00080000
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_NOACTIVATE = 0x08000000
_LWA_ALPHA = 2


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    bounds: tuple[int, int, int, int]  # Output-relative physical pixels.


def visible_target(windows, region):
    """First intersection in front-to-back order must cover the entire crop."""
    x, y = region["left"], region["top"]
    right, bottom = x + region["width"], y + region["height"]
    for window in windows:
        left, top, end_x, end_y = window.bounds
        if left >= right or top >= bottom or end_x <= x or end_y <= y:
            continue
        if left <= x and top <= y and end_x >= right and end_y >= bottom:
            return {"hwnd": window.hwnd, "pid": window.pid}
        # Even a narrow obstruction away from the center/corners counts.
        break
    return None


@lru_cache(maxsize=1)
def _win32():
    # Only needed by a real DXcam source. Replay/offscreen tests never load Win32.
    user = ct.WinDLL("user32", use_last_error=True)
    dwm = ct.WinDLL("dwmapi")
    visit = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user.EnumWindows.argtypes = [visit, wt.LPARAM]
    user.IsWindowVisible.argtypes = user.IsIconic.argtypes = [wt.HWND]
    user.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
    user.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
    user.GetWindowLongW.argtypes = [wt.HWND, ct.c_int]
    user.GetLayeredWindowAttributes.argtypes = [wt.HWND, ct.POINTER(wt.DWORD),
                                               ct.POINTER(ct.c_ubyte), ct.POINTER(wt.DWORD)]
    dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ct.c_void_p, wt.DWORD]
    return user, dwm, visit


def _transparent_overlay(user, hwnd):
    style = user.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
    if style & _WS_EX_LAYERED:
        alpha, flags = ct.c_ubyte(), wt.DWORD()
        if user.GetLayeredWindowAttributes(hwnd, None, ct.byref(alpha), ct.byref(flags)):
            if flags.value & _LWA_ALPHA and alpha.value == 0:
                return True
    # A non-activating tool window alone can still be an opaque obstruction.
    return bool(style & _WS_EX_TRANSPARENT and style & (_WS_EX_LAYERED | _WS_EX_NOACTIVATE))


def windows_on_output(origin):
    """Yield visible window rectangles in z order. No titles or executable paths."""
    user, dwm, visit = _win32()
    handles = []

    @visit
    def collect(hwnd, _):
        handles.append(hwnd)
        return True

    if not user.EnumWindows(collect, 0):
        raise ct.WinError(ct.get_last_error())
    dx, dy = origin
    for hwnd in handles:
        if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd) or _transparent_overlay(user, hwnd):
            continue
        cloaked = wt.DWORD()
        if dwm.DwmGetWindowAttribute(hwnd, 14, ct.byref(cloaked), ct.sizeof(cloaked)) == 0 and cloaked.value:
            continue  # DWMWA_CLOAKED includes windows on other virtual desktops.
        rect = wt.RECT()
        # DWMWA_EXTENDED_FRAME_BOUNDS supplies physical pixels without invisible
        # resize borders. DXcam also enables per-monitor DPI awareness.
        if dwm.DwmGetWindowAttribute(hwnd, 8, ct.byref(rect), ct.sizeof(rect)) != 0:
            if not user.GetWindowRect(hwnd, ct.byref(rect)):
                continue
        if rect.right <= rect.left or rect.bottom <= rect.top:
            continue
        pid = wt.DWORD()
        if user.GetWindowThreadProcessId(hwnd, ct.byref(pid)):
            yield Window(hwnd, pid.value, (rect.left-dx, rect.top-dy, rect.right-dx, rect.bottom-dy))


BLOCKED = object()
VISIBILITY_POLL_SECONDS = 0.2


class VisibleCapture:
    """Guard both sides of acquisition and cache only previously approved pixels."""

    def __init__(self, source, region, summary):
        self.source = source
        self.region = dict(region)
        # Session-local OS identifiers must stay out of archives and events.
        self.target = self.region.pop("target_window", None)
        self.probe = getattr(source, "window_snapshot", None)
        self._cached = None
        self._reused = False
        self._paused = self._settling = False
        self.stats = {"interruptions": 0, "paused_polls": 0, "resumes": 0}
        if self.probe is not None:
            if self.target is None:
                self.target = visible_target(self.probe(), self.region)
                if self.target is None:
                    raise ValueError("Expose the entire chat area in one window and select the region again")
            summary["visibility"] = self.stats

    def _visible(self):
        return visible_target(self.probe(), self.region) == self.target

    def _pause(self):
        if not self._paused:
            self.stats["interruptions"] += 1
            print("capture paused: chat region covered or target window unavailable. "
                  "Restore the target or reselect the region if the window was recreated.",
                  file=sys.stderr, flush=True)
        self._paused = True
        self._settling = False
        self._cached = None
        self.stats["paused_polls"] += 1
        return BLOCKED

    def grab(self):
        if self.probe is None:  # Injected pixel sources have no desktop.
            return self.source.grab(self.region)
        if not self._visible():
            return self._pause()
        if self._paused and not self._settling:
            # Give the compositor one polling interval to repaint after uncover.
            self._settling = True
            return BLOCKED
        image = self.source.grab(self.region, new_frame_only=True)
        if not self._visible():
            return self._pause()
        self._reused = image is None
        if image is None:
            return None if self._cached is None else self._cached.copy()
        self._cached = image.copy()
        if self._paused:
            self._paused = self._settling = False
            self.stats["resumes"] += 1
            print("capture resumed: chat region visible", file=sys.stderr, flush=True)
        return image

    def metadata(self, mode):
        data = {"backend": "dxcam", "region": self.region, "output_info": self.source.info,
                "new_frame_only": self.probe is not None, "capture_mode": mode}
        if self._reused:
            data["reused_visible_frame"] = True
        if self.stats["resumes"]:
            # A counter survives adaptive sampling, producer overwrites and replay.
            data["visibility_epoch"] = self.stats["resumes"]
        return data
