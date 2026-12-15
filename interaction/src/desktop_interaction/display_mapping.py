"""Read-only Windows display-device identities and physical monitor bounds."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import sys


@dataclass(frozen=True)
class NativeMonitor:
    device: str
    left: int
    top: int
    width: int
    height: int


def native_monitors() -> list[NativeMonitor]:
    """Query display device names, never infer them from friendly model names.

    The Qt application must already have established per-monitor DPI awareness.
    An unavailable API, virtualized coordinates or an incomplete enumeration is
    an error, not permission to choose a monitor by resolution alone.
    """
    if sys.platform != "win32":
        raise ValueError("Native display identity requires Windows")
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetThreadDpiAwarenessContext.argtypes = []
        user32.GetThreadDpiAwarenessContext.restype = wintypes.HANDLE
        user32.GetAwarenessFromDpiAwarenessContext.argtypes = [wintypes.HANDLE]
        user32.GetAwarenessFromDpiAwarenessContext.restype = ctypes.c_int
        if user32.GetAwarenessFromDpiAwarenessContext(user32.GetThreadDpiAwarenessContext()) != 2:
            raise ValueError("Native display coordinates require per-monitor DPI awareness")

        class MonitorInfoEx(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                        ("szDevice", wintypes.WCHAR * 32)]

        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE,
            wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
        user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfoEx)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                             callback_type, wintypes.LPARAM]
        user32.EnumDisplayMonitors.restype = wintypes.BOOL
        result = []
        failed = False

        def collect(handle, _dc, _rect, _data):
            nonlocal failed
            try:
                info = MonitorInfoEx()
                info.cbSize = ctypes.sizeof(info)
                if not user32.GetMonitorInfoW(handle, ctypes.byref(info)):
                    failed = True
                    return False
                rect = info.rcMonitor
                if not info.szDevice or rect.right <= rect.left or rect.bottom <= rect.top:
                    failed = True
                    return False
                result.append(NativeMonitor(info.szDevice, rect.left, rect.top,
                                            rect.right - rect.left, rect.bottom - rect.top))
                return True
            except Exception:
                failed = True
                return False

        callback = callback_type(collect)
        if not user32.EnumDisplayMonitors(None, None, callback, 0) or failed or not result:
            raise ValueError("Native monitor enumeration failed")
        return result
    except (AttributeError, OSError, TypeError) as exc:
        raise ValueError("Native monitor identity is unavailable") from exc
