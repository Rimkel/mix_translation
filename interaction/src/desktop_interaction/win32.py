"""Small, read-only Win32 helpers. No simulated key or mouse input lives here.

IMM32 cannot prove composition state for every TSF application. ``None`` means
unknown and external-input adapters must fail closed rather than commit an IME.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import re
import sys

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
GCS_COMPSTR = 0x0008
GWL_EXSTYLE = -20
GA_ROOT = 2
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
IS_WINDOWS = sys.platform == "win32"


@dataclass(frozen=True)
class WindowIdentity:
    hwnd: int
    process_id: int
    thread_id: int


@dataclass(frozen=True)
class HotkeySpec:
    text: str
    modifiers: int
    virtual_key: int


def parse_hotkey(combo: str) -> HotkeySpec:
    """Only deliberate Ctrl+Alt+F1..F11 combinations are accepted.

    F12 is debugger-reserved by Windows. Enter/Return, Tab, letters, Shift and
    Windows-key combinations are intentionally unavailable in this prototype.
    """
    if not isinstance(combo, str):
        raise ValueError("热键必须是 Ctrl+Alt+F1..F11")
    parts = [part.strip().lower() for part in combo.split("+")]
    if len(parts) != 3 or set(parts[:2]) != {"ctrl", "alt"}:
        raise ValueError("仅支持 Ctrl+Alt+F1..F11；禁止可能发送消息的组合")
    match = re.fullmatch(r"f([1-9]|10|11)", parts[2])
    if not match:
        raise ValueError("仅支持 Ctrl+Alt+F1..F11；F12 为系统调试器保留")
    number = int(match.group(1))
    return HotkeySpec(f"Ctrl+Alt+F{number}", MOD_CONTROL | MOD_ALT | MOD_NOREPEAT,
                      0x70 + number - 1)


if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                               ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT,
                                      wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    _style_reader = user32.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user32.GetWindowLongW
    _style_reader.argtypes = [wintypes.HWND, ctypes.c_int]
    _style_reader.restype = ctypes.c_ssize_t
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    imm32 = ctypes.WinDLL("imm32", use_last_error=True)
    imm32.ImmGetContext.argtypes = [wintypes.HWND]
    imm32.ImmGetContext.restype = wintypes.HANDLE
    imm32.ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
    imm32.ImmReleaseContext.restype = wintypes.BOOL
    imm32.ImmGetCompositionStringW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                              wintypes.LPVOID, wintypes.DWORD]
    imm32.ImmGetCompositionStringW.restype = wintypes.LONG
else:
    user32 = None
    imm32 = None


def foreground_window() -> int:
    return int(user32.GetForegroundWindow() or 0) if user32 is not None else 0


def native_overlay_snapshot(hwnd: int, point: tuple[int, int] | None = None) -> dict:
    """Read only this overlay's native flags and a screen hit-test.

    ``point=None`` uses the center returned by GetWindowRect, avoiding Qt logical
    versus Win32 screen-coordinate confusion. Explicit points must use Win32
    screen coordinates for the calling thread's DPI awareness. GetWindowRect is
    DPI-virtualized for callers that are not DPI aware.

    This is diagnostic evidence, never input authority. Unknown roots, failed
    reads, a zero hit, or a hit on an overlay child cannot prove passthrough.
    Hidden windows are also not proof; visibility is reported for the caller.
    No key/mouse injection, activation, or other application mutation occurs.
    """
    result = {"available": False, "hwnd": int(hwnd or 0),
              "hit_test_available": False, "hit_passes_through": False}
    if user32 is None:
        return {**result, "reason": "not_windows"}
    if not hwnd or not user32.IsWindow(hwnd):
        return {**result, "reason": "invalid_window"}
    if point is not None and (not isinstance(point, (tuple, list)) or len(point) != 2 or
                              any(type(coordinate) is not int for coordinate in point)):
        raise ValueError("point must contain two integer Win32 screen coordinates")
    try:
        style_reader = user32.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user32.GetWindowLongW
        ctypes.set_last_error(0)
        style = int(style_reader(hwnd, GWL_EXSTYLE))
        error = ctypes.get_last_error()
        if not style and error:
            return {**result, "reason": "style_read_failed", "winerror": error}
        result.update(available=True, ex_style_hex=hex(style),
                      layered=bool(style & WS_EX_LAYERED),
                      transparent_input=bool(style & WS_EX_TRANSPARENT),
                      no_activate=bool(style & WS_EX_NOACTIVATE),
                      foreground_hwnd=foreground_window(),
                      visible=bool(user32.IsWindowVisible(hwnd)),
                      point_coordinate_space="win32_calling_thread_screen")
        bounds = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(bounds)):
            return {**result, "reason": "window_rect_unavailable"}
        if bounds.right <= bounds.left or bounds.bottom <= bounds.top:
            return {**result, "reason": "empty_window_rect"}
        result["window_rect"] = [bounds.left, bounds.top, bounds.right, bounds.bottom]
        if point is None:
            point = ((bounds.left + bounds.right) // 2,
                     (bounds.top + bounds.bottom) // 2)
        result["point"] = list(point)
        result["point_within_overlay"] = (bounds.left <= point[0] < bounds.right and
                                          bounds.top <= point[1] < bounds.bottom)
        if not result["visible"]:
            return {**result, "reason": "hidden_window_is_not_passthrough_proof"}
        if not result["point_within_overlay"]:
            return {**result, "reason": "point_outside_overlay"}
        hit = int(user32.WindowFromPoint(wintypes.POINT(*point)) or 0)
        root = int(user32.GetAncestor(hwnd, GA_ROOT) or 0)
        hit_root = int(user32.GetAncestor(hit, GA_ROOT) or 0) if hit else 0
        result.update(point=list(point), point_window=hit, point_root=hit_root,
                      overlay_root=root)
        if hit and root and hit_root:
            result.update(hit_test_available=True, hit_passes_through=hit_root != root)
        else:
            result["reason"] = "hit_or_root_unavailable"
        return result
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        return {**result, "available": False, "hit_test_available": False,
                "hit_passes_through": False, "reason": f"native_query_failed:{exc}"}


def window_identity(hwnd: int | None = None) -> WindowIdentity | None:
    if user32 is None:
        return None
    hwnd = foreground_window() if hwnd is None else hwnd
    if not hwnd or not user32.IsWindow(hwnd):
        return None
    process = wintypes.DWORD()
    thread = int(user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process)))
    if not thread or not process.value:
        return None
    return WindowIdentity(int(hwnd), process.value, thread)


def keys_released(virtual_key: int) -> bool:
    """Check current high bits only; never rely on GetAsyncKeyState's low bit."""
    if user32 is None or not foreground_window():
        return False
    # Wait for *all* modifiers, including unexpected Shift/Windows keys.
    keys = (virtual_key, 0x10, 0x11, 0x12, 0x5B, 0x5C)
    return all(not (user32.GetAsyncKeyState(key) & 0x8000) for key in keys)


def ime_composition(hwnd: int) -> bool | None:
    """True=IMM composition active, False=known empty, None=unavailable.

    This helper is diagnostic only for unverified external apps; a TSF editor
    needs its own validated composition signal. It never sends Enter or asks
    an IME to complete/cancel a composition.
    """
    if imm32 is None or window_identity(hwnd) is None:
        return None
    context = imm32.ImmGetContext(hwnd)
    if not context:
        return None
    try:
        size = imm32.ImmGetCompositionStringW(context, GCS_COMPSTR, None, 0)
        return None if size < 0 else size > 0
    finally:
        imm32.ImmReleaseContext(hwnd, context)
