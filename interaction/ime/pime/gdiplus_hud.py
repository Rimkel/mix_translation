"""Pure-stdlib Win32 GDI+ per-pixel-alpha layered HUD renderer (x86 and x64 safe).

Used by both the custom horizontal candidate bar and the translation preview HUD
inside the 32-bit PIME process (no Qt or Pillow dependency).
"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from functools import cache
import math
import os
import threading

from .mix_theme import argb

_ULW_ALPHA = 2
_AC_SRC_OVER = 0
_AC_SRC_ALPHA = 1
_BI_RGB = 0
CARET_GAP = 5
_DIB_RGB_COLORS = 0

_UNIT_PIXEL = 2
_SMOOTHING_ANTIALIAS = 4
_TEXT_HINT_ANTIALIAS_GRIDFIT = 3
_FONT_REGULAR = 0
_FONT_BOLD = 1
_STRING_FORMAT_FLAG_NO_WRAP = 0x00001000
_STRING_FORMAT_FLAG_MEASURE_TRAILING = 0x00000800


class _Monitor(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("bounds", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]


class _GdiplusStartupInput(ct.Structure):
    _fields_ = [
        ("GdiplusVersion", ct.c_uint32),
        ("DebugEventCallback", ct.c_void_p),
        ("SuppressBackgroundThread", ct.c_int32),
        ("SuppressExternalCodecs", ct.c_int32),
    ]


class _BitmapInfoHeader(ct.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class _BitmapInfo(ct.Structure):
    _fields_ = [("bmiHeader", _BitmapInfoHeader), ("bmiColors", wt.DWORD * 3)]


class _BlendFunction(ct.Structure):
    _fields_ = [
        ("BlendOp", ct.c_ubyte),
        ("BlendFlags", ct.c_ubyte),
        ("SourceConstantAlpha", ct.c_ubyte),
        ("AlphaFormat", ct.c_ubyte),
    ]


class _RectF(ct.Structure):
    _fields_ = [("X", ct.c_float), ("Y", ct.c_float), ("Width", ct.c_float), ("Height", ct.c_float)]


class _Size(ct.Structure):
    _fields_ = [("cx", wt.LONG), ("cy", wt.LONG)]


_init_lock = threading.Lock()
_gdip = None
_gdip_token = ct.c_void_p()


def gdiplus():
    """Initialize GDI+ once per process and return configured ctypes DLL."""
    global _gdip
    if _gdip is not None:
        return _gdip
    with _init_lock:
        if _gdip is not None:
            return _gdip
        if os.name != "nt":
            raise OSError("GDI+ requires Windows")
        dll = ct.WinDLL("gdiplus", use_last_error=True)
        dll.GdiplusStartup.argtypes = [ct.POINTER(ct.c_void_p), ct.POINTER(_GdiplusStartupInput), ct.c_void_p]
        dll.GdiplusStartup.restype = ct.c_int

        dll.GdipCreateFromHDC.argtypes = [wt.HDC, ct.POINTER(ct.c_void_p)]
        dll.GdipDeleteGraphics.argtypes = [ct.c_void_p]
        dll.GdipGraphicsClear.argtypes = [ct.c_void_p, ct.c_uint32]
        dll.GdipSetSmoothingMode.argtypes = [ct.c_void_p, ct.c_int]
        dll.GdipSetTextRenderingHint.argtypes = [ct.c_void_p, ct.c_int]

        dll.GdipCreateSolidFill.argtypes = [ct.c_uint32, ct.POINTER(ct.c_void_p)]
        dll.GdipDeleteBrush.argtypes = [ct.c_void_p]
        dll.GdipCreatePen1.argtypes = [ct.c_uint32, ct.c_float, ct.c_int, ct.POINTER(ct.c_void_p)]
        dll.GdipDeletePen.argtypes = [ct.c_void_p]

        dll.GdipCreatePath.argtypes = [ct.c_int, ct.POINTER(ct.c_void_p)]
        dll.GdipDeletePath.argtypes = [ct.c_void_p]
        dll.GdipAddPathArc.argtypes = [ct.c_void_p, ct.c_float, ct.c_float, ct.c_float, ct.c_float, ct.c_float, ct.c_float]
        dll.GdipClosePathFigure.argtypes = [ct.c_void_p]
        dll.GdipFillPath.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_void_p]
        dll.GdipDrawPath.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_void_p]
        dll.GdipFillRectangle.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_float, ct.c_float, ct.c_float, ct.c_float]
        dll.GdipDrawLine.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_float, ct.c_float, ct.c_float, ct.c_float]
        dll.GdipSetClipPath.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_int]
        dll.GdipResetClip.argtypes = [ct.c_void_p]

        dll.GdipCreateFontFamilyFromName.argtypes = [wt.LPCWSTR, ct.c_void_p, ct.POINTER(ct.c_void_p)]
        dll.GdipGetGenericFontFamilySansSerif.argtypes = [ct.POINTER(ct.c_void_p)]
        dll.GdipDeleteFontFamily.argtypes = [ct.c_void_p]
        dll.GdipCreateFont.argtypes = [ct.c_void_p, ct.c_float, ct.c_int, ct.c_int, ct.POINTER(ct.c_void_p)]
        dll.GdipDeleteFont.argtypes = [ct.c_void_p]
        dll.GdipCreateStringFormat.argtypes = [ct.c_int, ct.c_uint16, ct.POINTER(ct.c_void_p)]
        dll.GdipStringFormatGetGenericTypographic.argtypes = [ct.POINTER(ct.c_void_p)]
        dll.GdipSetStringFormatFlags.argtypes = [ct.c_void_p, ct.c_int]
        dll.GdipDeleteStringFormat.argtypes = [ct.c_void_p]

        dll.GdipMeasureString.argtypes = [
            ct.c_void_p, wt.LPCWSTR, ct.c_int, ct.c_void_p,
            ct.POINTER(_RectF), ct.c_void_p, ct.POINTER(_RectF),
            ct.POINTER(ct.c_int), ct.POINTER(ct.c_int),
        ]
        dll.GdipDrawString.argtypes = [
            ct.c_void_p, wt.LPCWSTR, ct.c_int, ct.c_void_p,
            ct.POINTER(_RectF), ct.c_void_p, ct.c_void_p,
        ]

        startup = _GdiplusStartupInput(1, None, 0, 0)
        status = dll.GdiplusStartup(ct.byref(_gdip_token), ct.byref(startup), None)
        if status != 0:
            raise OSError(f"GdiplusStartup failed: {status}")
        _gdip = dll
        return dll


@cache
def _user32():
    user = ct.WinDLL("user32", use_last_error=True)
    user.CreateWindowExW.restype = wt.HWND
    user.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    user.MonitorFromWindow.restype = wt.HANDLE
    user.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
    user.MonitorFromPoint.restype = wt.HANDLE
    user.GetMonitorInfoW.argtypes = [wt.HANDLE, ct.c_void_p]
    user.GetDC.argtypes = [wt.HWND]
    user.GetDC.restype = wt.HDC
    user.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    user.UpdateLayeredWindow.argtypes = [
        wt.HWND, wt.HDC, ct.POINTER(wt.POINT), ct.POINTER(_Size),
        wt.HDC, ct.POINTER(wt.POINT), wt.COLORREF, ct.POINTER(_BlendFunction), wt.DWORD,
    ]
    user.UpdateLayeredWindow.restype = wt.BOOL
    return user


@cache
def _gdi32():
    gdi = ct.WinDLL("gdi32", use_last_error=True)
    gdi.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi.CreateCompatibleDC.restype = wt.HDC
    gdi.DeleteDC.argtypes = [wt.HDC]
    gdi.CreateDIBSection.argtypes = [
        wt.HDC, ct.POINTER(_BitmapInfo), wt.UINT,
        ct.POINTER(ct.c_void_p), wt.HANDLE, wt.DWORD,
    ]
    gdi.CreateDIBSection.restype = wt.HBITMAP
    gdi.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
    gdi.SelectObject.restype = wt.HGDIOBJ
    gdi.DeleteObject.argtypes = [wt.HGDIOBJ]
    return gdi


def monitor_metrics(hwnd: int, anchor=None) -> tuple[wt.RECT, float]:
    """Pick the line's work area when the editor spans monitors."""
    user = _user32()
    target = wt.HWND(hwnd)
    info = _Monitor(ct.sizeof(_Monitor))
    mon = (user.MonitorFromPoint(wt.POINT(anchor[0], (anchor[1] + anchor[2]) // 2), 2)
           if anchor else user.MonitorFromWindow(target, 2))
    if not mon or not user.GetMonitorInfoW(wt.HANDLE(mon), ct.byref(info)):
        raise OSError("monitor unavailable")
    dpi = user.GetDpiForWindow(target) if hasattr(user, "GetDpiForWindow") else 96
    return info.work, max(96, dpi) / 96.0


def caret_anchor(hwnd: int, focus_hwnd: int | None = None) -> tuple[int, int, int] | None:
    """Use only Win32 GUI state. The editor may be waiting for this TSF reply.

    Querying the editor here can block both ends of the TSF call. Geometry
    from accessibility providers is resolved separately after presentation.
    """
    from .focus import _GuiThreadInfo

    user = _user32()
    target = wt.HWND(hwnd)
    gui = _GuiThreadInfo(ct.sizeof(_GuiThreadInfo))
    tid = user.GetWindowThreadProcessId(target, None)
    if (not tid or not user.GetGUIThreadInfo(tid, ct.byref(gui))
            or gui.active != hwnd or not gui.focus or not gui.caret
            or (focus_hwnd and gui.focus != focus_hwnd)
            or gui.rect.bottom <= gui.rect.top):
        return None
    top = wt.POINT(gui.rect.left, gui.rect.top)
    bottom = wt.POINT(gui.rect.left, gui.rect.bottom)
    caret = wt.HWND(gui.caret)
    if (user.ClientToScreen(caret, ct.byref(top))
            and user.ClientToScreen(caret, ct.byref(bottom))):
        return top.x, top.y, bottom.y
    return None


def _accessible_caret(hwnd):
    """Ask only for OBJID_CARET geometry, never a text range or document.

    Runs on a disposable background worker. IAccessible derives from IDispatch.
    accLocation takes a VARIANT by value, 16 bytes on x86 and 24 on x64.
    """
    from uuid import UUID

    class Variant(ct.Structure):
        _fields_ = [("vt", ct.c_ushort), ("reserved", ct.c_ushort * 3),
                    ("value", ct.c_void_p * 2)]

    get = ct.WinDLL("oleacc", winmode=0x800).AccessibleObjectFromWindow
    get.argtypes = [wt.HWND, wt.DWORD, ct.c_void_p, ct.POINTER(ct.c_void_p)]
    get.restype = ct.c_long
    iid = ct.create_string_buffer(UUID("618736E0-3C3D-11CF-810C-00AA00389B71").bytes_le)
    obj = ct.c_void_p()
    if get(hwnd, 0xFFFFFFF8, iid, ct.byref(obj)) != 0 or not obj:
        return None
    table = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    try:
        coords = [ct.c_long() for _ in range(4)]
        location = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *([ct.POINTER(ct.c_long)] * 4),
                                  Variant)(table[22])
        if location(obj, *(ct.byref(n) for n in coords), Variant(vt=3)) == 0:
            x, y, w, h = (n.value for n in coords)
            if 0 < w <= 128 and 3 <= h <= 320:
                return x, y, y + h
    finally:
        ct.WINFUNCTYPE(ct.c_ulong, ct.c_void_p)(table[2])(obj)
    return None


def _editor_rect(hwnd):
    rect = wt.RECT()
    if not _user32().GetWindowRect(wt.HWND(hwnd), ct.byref(rect)):
        return None
    if rect.right > rect.left and rect.bottom > rect.top:
        return rect
    return None


def _renderer_caret(editor, bounds, valid):
    """Older Chromium builds expose OBJID_CARET on the focused renderer."""
    if editor.focus != editor.hwnd or not valid():
        return None
    user = _user32()
    user.FindWindowExW.restype = wt.HWND
    host = wt.HWND(editor.hwnd)
    child = None
    for _ in range(4):
        if not valid():
            break
        child = user.FindWindowExW(host, wt.HWND(child), "Chrome_RenderWidgetHostHWND", None)
        if not child:
            break
        pid = wt.DWORD()
        handle = wt.HWND(child)
        user.GetWindowThreadProcessId(handle, ct.byref(pid))
        if pid.value != editor.pid or not user.IsWindowVisible(handle):
            continue
        point = _accessible_caret(child)
        if point and valid() and user.IsChild(host, handle):
            x, top, bottom = point
            rect = _editor_rect(child)
            if (rect and max(rect.left, bounds.left) <= x <= min(rect.right, bounds.right)
                    and max(rect.top, bounds.top) <= top < bottom <= min(rect.bottom, bounds.bottom)):
                return point
    return None


class _CaretCache:
    """One in-flight lookup and one replaceable request, neither holds text."""

    def __init__(self):
        self._lock = threading.Condition()
        self._active = False
        self._next = self._last = None

    def read(self, editor):
        from time import monotonic
        last = self._last
        if last and last[0] == editor and monotonic() - last[1] < 0.8:
            return last[2]
        return None

    def request(self, editor, preedit_length=0):
        from time import monotonic
        with self._lock:
            self._next = (editor, monotonic(), preedit_length)
            if self._active:
                self._lock.notify()
                return
            self._active = True
        try:
            threading.Thread(target=self._resolve, name="MixCaret", daemon=True).start()
        except (RuntimeError, OSError):
            with self._lock:
                self._active = False

    def _resolve(self):
        from time import monotonic, sleep
        from .focus import current_target
        from .caret_geometry import CaretProvider
        provider = None
        initialized = False
        idle = False
        try:
            ole = ct.WinDLL("ole32", winmode=0x800)
            initialized = ole.CoInitializeEx(None, 0) in (0, 1)
            if not initialized:
                return
            user = _user32()
            if hasattr(user, "SetThreadDpiAwarenessContext"):
                user.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
            while True:
                with self._lock:
                    if not self._lock.wait_for(lambda: self._next is not None, timeout=5):
                        idle = True
                        self._active = False
                        return
                    request, self._next = self._next, None
                editor, started, preedit_length = request

                def valid():
                    return monotonic() - started <= 0.35 and current_target() == editor

                # PIME applies the new composition *after* it receives our
                # reply. Let the editor lay it out before asking for bounds.
                sleep(max(0, started + 0.016 - monotonic()))
                if not valid():
                    continue
                rect = _editor_rect(editor.hwnd)
                if not rect:
                    continue
                anchor = None
                for hwnd in dict.fromkeys((editor.focus, editor.hwnd)):
                    if not valid():
                        break
                    point = _accessible_caret(hwnd)
                    if point:
                        x, top, bot = point
                        if rect.left <= x <= rect.right and rect.top <= top < bot <= rect.bottom:
                            anchor = point
                            break
                if anchor is None:
                    anchor = _renderer_caret(editor, rect, valid)
                if anchor is None and valid():
                    if provider is None:
                        provider = CaretProvider()
                    anchor = provider.locate(editor, rect, valid, preedit_length)
                if anchor and valid():
                    self._last = (editor, started, anchor)
        except (OSError, ValueError, AttributeError):
            pass  # A missing accessibility provider leaves the local placement intact.
        finally:
            if provider is not None:
                provider.close()
            if initialized:
                ole.CoUninitialize()
            if not idle:
                with self._lock:
                    self._active = False


caret_cache = _CaretCache()


def editor_anchor(editor):
    """Use a real caret, recent position, or a compact editor's own bounds."""
    anchor = caret_anchor(editor.hwnd, editor.focus)
    if anchor:
        return anchor, False
    anchor = caret_cache.read(editor)
    if not anchor and editor.focus != editor.hwnd:
        rect = _editor_rect(editor.focus)
        if rect and 12 <= rect.bottom - rect.top <= 180:
            anchor = (rect.left + 8, rect.top, rect.bottom)
    return anchor, True


def place_near_caret(
    hwnd: int,
    width: int,
    height: int,
    *,
    anchor: tuple[int, int, int] | None = None,
    gap: int = CARET_GAP,
    shadow_margin: int = 8,
    prefer_above: bool = False,
) -> tuple[int, int]:
    """Fit the visible card, not the transparent DIB padding, to the work area."""
    area, _ = monitor_metrics(hwnd, anchor)
    card_w, card_h = width - 2 * shadow_margin, height - 2 * shadow_margin
    if anchor is not None:
        x, top_y, bot_y = anchor
        below, above = area.bottom - bot_y, top_y - area.top
        if below >= card_h + gap and not (prefer_above and above >= card_h + gap):
            y = bot_y + gap
        elif above >= card_h + gap:
            y = top_y - card_h - gap
        else:
            y = bot_y if below >= above else top_y - card_h
    else:
        user = _user32()
        rect = wt.RECT()
        if not user.GetWindowRect(wt.HWND(hwnd), ct.byref(rect)):
            raise OSError("target unavailable")
        x = (rect.left + rect.right - card_w) // 2
        if rect.bottom + gap + card_h <= area.bottom:
            y = rect.bottom + gap
        else:
            y = min(rect.bottom, area.bottom) - card_h - gap
    x = max(area.left, min(x, area.right - card_w))
    y = max(area.top, min(y, area.bottom - card_h))
    return int(x - shadow_margin), int(y - shadow_margin)


class FontSet:
    """Short-lived collection of GDI+ font objects."""

    def __init__(self, family: str = "Microsoft YaHei UI"):
        self.dll = gdiplus()
        self._family = ct.c_void_p()
        if self.dll.GdipCreateFontFamilyFromName(family, None, ct.byref(self._family)) != 0:
            self.dll.GdipGetGenericFontFamilySansSerif(ct.byref(self._family))
        self._fonts: dict[tuple[float, bool], ct.c_void_p] = {}
        self._fmt_nowrap = ct.c_void_p()
        self._fmt_wrap = ct.c_void_p()
        self.dll.GdipStringFormatGetGenericTypographic(ct.byref(self._fmt_nowrap))
        self.dll.GdipSetStringFormatFlags(
            self._fmt_nowrap,
            _STRING_FORMAT_FLAG_NO_WRAP | _STRING_FORMAT_FLAG_MEASURE_TRAILING,
        )
        self.dll.GdipStringFormatGetGenericTypographic(ct.byref(self._fmt_wrap))
        self.dll.GdipSetStringFormatFlags(self._fmt_wrap, _STRING_FORMAT_FLAG_MEASURE_TRAILING)

    def font(self, px: float, *, bold: bool = False) -> ct.c_void_p:
        key = (round(px, 2), bool(bold))
        handle = self._fonts.get(key)
        if handle is None:
            handle = ct.c_void_p()
            style = _FONT_BOLD if bold else _FONT_REGULAR
            self.dll.GdipCreateFont(self._family, ct.c_float(px), style, _UNIT_PIXEL, ct.byref(handle))
            self._fonts[key] = handle
        return handle

    @property
    def nowrap(self) -> ct.c_void_p:
        return self._fmt_nowrap

    @property
    def wrap(self) -> ct.c_void_p:
        return self._fmt_wrap

    def close(self):
        for handle in self._fonts.values():
            if handle:
                self.dll.GdipDeleteFont(handle)
        self._fonts.clear()
        for fmt in (self._fmt_nowrap, self._fmt_wrap):
            if fmt:
                self.dll.GdipDeleteStringFormat(fmt)
        if self._family:
            self.dll.GdipDeleteFontFamily(self._family)
        self._family = self._fmt_nowrap = self._fmt_wrap = ct.c_void_p()


def measure_text(
    gfx: ct.c_void_p,
    fonts: FontSet,
    text: str,
    px: float,
    *,
    bold: bool = False,
    max_width: float = 0.0,
) -> tuple[float, float]:
    """Measure single-line (max_width=0) or wrapped text dimensions in pixels."""
    if not text:
        return 0.0, px * 1.35
    layout = _RectF(0.0, 0.0, float(max_width) if max_width > 0 else 4096.0, 4096.0)
    bounds = _RectF()
    fmt = fonts.wrap if max_width > 0 else fonts.nowrap
    fonts.dll.GdipMeasureString(
        gfx, text, -1, fonts.font(px, bold=bold),
        ct.byref(layout), fmt, ct.byref(bounds), None, None,
    )
    return math.ceil(bounds.Width), max(math.ceil(bounds.Height), math.ceil(px * 1.25))


def _rounded_path(dll, x: float, y: float, w: float, h: float, radius: float) -> ct.c_void_p:
    path = ct.c_void_p()
    dll.GdipCreatePath(0, ct.byref(path))
    r = max(1.0, min(radius, w / 2.0, h / 2.0))
    d = r * 2.0
    dll.GdipAddPathArc(path, ct.c_float(x), ct.c_float(y), ct.c_float(d), ct.c_float(d), ct.c_float(180.0), ct.c_float(90.0))
    dll.GdipAddPathArc(path, ct.c_float(x + w - d), ct.c_float(y), ct.c_float(d), ct.c_float(d), ct.c_float(270.0), ct.c_float(90.0))
    dll.GdipAddPathArc(path, ct.c_float(x + w - d), ct.c_float(y + h - d), ct.c_float(d), ct.c_float(d), ct.c_float(0.0), ct.c_float(90.0))
    dll.GdipAddPathArc(path, ct.c_float(x), ct.c_float(y + h - d), ct.c_float(d), ct.c_float(d), ct.c_float(90.0), ct.c_float(90.0))
    dll.GdipClosePathFigure(path)
    return path


class LayeredSurface:
    """Top-down 32-bit premultiplied ARGB surface backed by GDI+."""

    def __init__(self, width: int, height: int):
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        self.dll = gdiplus()
        self.user = _user32()
        self.gdi = _gdi32()
        self.screen_dc = self.user.GetDC(None)
        self.mem_dc = self.gdi.CreateCompatibleDC(self.screen_dc)
        bmi = _BitmapInfo()
        bmi.bmiHeader.biSize = ct.sizeof(_BitmapInfoHeader)
        bmi.bmiHeader.biWidth = self.width
        bmi.bmiHeader.biHeight = -self.height  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = _BI_RGB
        self.bits = ct.c_void_p()
        self.bitmap = self.gdi.CreateDIBSection(
            self.mem_dc, ct.byref(bmi), _DIB_RGB_COLORS, ct.byref(self.bits), None, 0
        )
        if not self.bitmap:
            raise OSError("CreateDIBSection failed")
        self.old_bitmap = self.gdi.SelectObject(self.mem_dc, self.bitmap)
        self.gfx = ct.c_void_p()
        if self.dll.GdipCreateFromHDC(self.mem_dc, ct.byref(self.gfx)) != 0:
            raise OSError("GdipCreateFromHDC failed")
        self.dll.GdipGraphicsClear(self.gfx, 0)
        self.dll.GdipSetSmoothingMode(self.gfx, _SMOOTHING_ANTIALIAS)
        self.dll.GdipSetTextRenderingHint(self.gfx, _TEXT_HINT_ANTIALIAS_GRIDFIT)

    def fill_round_rect(self, x: float, y: float, w: float, h: float, radius: float, color_argb: int):
        path = _rounded_path(self.dll, x, y, w, h, radius)
        brush = ct.c_void_p()
        self.dll.GdipCreateSolidFill(color_argb, ct.byref(brush))
        try:
            self.dll.GdipFillPath(self.gfx, brush, path)
        finally:
            self.dll.GdipDeleteBrush(brush)
            self.dll.GdipDeletePath(path)

    def stroke_round_rect(
        self, x: float, y: float, w: float, h: float, radius: float, color_argb: int, width: float = 1.0
    ):
        path = _rounded_path(self.dll, x, y, w, h, radius)
        pen = ct.c_void_p()
        self.dll.GdipCreatePen1(color_argb, ct.c_float(width), _UNIT_PIXEL, ct.byref(pen))
        try:
            self.dll.GdipDrawPath(self.gfx, pen, path)
        finally:
            self.dll.GdipDeletePen(pen)
            self.dll.GdipDeletePath(path)

    def draw_card(
        self,
        margin: float,
        radius: float,
        bg_hex: str,
        bg_alpha: int,
        rim_rgb: tuple[int, int, int],
        rim_alpha: int,
        border_hex: str,
        is_dark: bool,
    ):
        """Draw a softly shadowed, Fluent rounded glass card inside the surface."""
        card_x = margin
        card_y = margin
        card_w = self.width - 2.0 * margin
        card_h = self.height - 2.0 * margin
        # Multi-pass soft drop shadow (subtle & clean on both light and dark screens).
        shadow_steps = ((4.0, 22), (2.5, 30), (1.2, 36)) if is_dark else ((4.0, 14), (2.2, 20), (1.0, 26))
        for spread, alpha in shadow_steps:
            self.fill_round_rect(
                card_x - spread * 0.4,
                card_y + spread * 0.65,
                card_w + spread * 0.8,
                card_h + spread * 0.5,
                radius + spread * 0.4,
                argb((0, 0, 0), alpha),
            )
        # Main translucent card surface.
        self.fill_round_rect(card_x, card_y, card_w, card_h, radius, argb(bg_hex, bg_alpha))
        # Subtle outer border + inner rim light.
        self.stroke_round_rect(card_x, card_y, card_w, card_h, radius, argb(border_hex, 195), 1.0)
        self.stroke_round_rect(card_x + 1.0, card_y + 1.0, card_w - 2.0, card_h - 2.0, max(1.0, radius - 1.0),
                               argb(rim_rgb, rim_alpha), 1.0)

    def draw_line(self, x1: float, y1: float, x2: float, y2: float, color_argb: int, width: float = 1.0):
        pen = ct.c_void_p()
        self.dll.GdipCreatePen1(color_argb, ct.c_float(width), _UNIT_PIXEL, ct.byref(pen))
        try:
            self.dll.GdipDrawLine(self.gfx, pen, ct.c_float(x1), ct.c_float(y1), ct.c_float(x2), ct.c_float(y2))
        finally:
            self.dll.GdipDeletePen(pen)

    def draw_clipped_bottom_bar(
        self, card_x: float, card_y: float, card_w: float, card_h: float, radius: float,
        progress: float, bar_h: float, color_argb: int, track_argb: int
    ):
        """Draw a crisp progress line clipped neatly to the rounded bottom edge of the card."""
        clip = _rounded_path(self.dll, card_x, card_y, card_w, card_h, radius)
        self.dll.GdipSetClipPath(self.gfx, clip, 0)
        try:
            y = card_y + card_h - bar_h
            track = ct.c_void_p()
            self.dll.GdipCreateSolidFill(track_argb, ct.byref(track))
            try:
                self.dll.GdipFillRectangle(self.gfx, track, ct.c_float(card_x), ct.c_float(y),
                                           ct.c_float(card_w), ct.c_float(bar_h))
            finally:
                self.dll.GdipDeleteBrush(track)
            fill_w = max(0.0, min(1.0, progress)) * card_w
            if fill_w > 0.5:
                fill = ct.c_void_p()
                self.dll.GdipCreateSolidFill(color_argb, ct.byref(fill))
                try:
                    self.dll.GdipFillRectangle(self.gfx, fill, ct.c_float(card_x), ct.c_float(y),
                                               ct.c_float(fill_w), ct.c_float(bar_h))
                finally:
                    self.dll.GdipDeleteBrush(fill)
        finally:
            self.dll.GdipResetClip(self.gfx)
            self.dll.GdipDeletePath(clip)

    def draw_text(
        self,
        fonts: FontSet,
        text: str,
        x: float,
        y: float,
        w: float,
        h: float,
        px: float,
        color_argb: int,
        *,
        bold: bool = False,
        wrap: bool = False,
    ):
        if not text:
            return
        brush = ct.c_void_p()
        self.dll.GdipCreateSolidFill(color_argb, ct.byref(brush))
        try:
            rect = _RectF(float(x), float(y), float(w), float(h))
            self.dll.GdipDrawString(
                self.gfx, text, -1, fonts.font(px, bold=bold),
                ct.byref(rect), fonts.wrap if wrap else fonts.nowrap, brush,
            )
        finally:
            self.dll.GdipDeleteBrush(brush)

    def present(self, hwnd: int, x: int, y: int) -> bool:
        """Blit this 32-bit alpha surface onto a WS_EX_LAYERED window."""
        pt_dst = wt.POINT(int(x), int(y))
        pt_src = wt.POINT(0, 0)
        size = _Size(self.width, self.height)
        blend = _BlendFunction(_AC_SRC_OVER, 0, 255, _AC_SRC_ALPHA)
        return bool(
            self.user.UpdateLayeredWindow(
                wt.HWND(hwnd),
                self.screen_dc,
                ct.byref(pt_dst),
                ct.byref(size),
                self.mem_dc,
                ct.byref(pt_src),
                0,
                ct.byref(blend),
                _ULW_ALPHA,
            )
        )

    def bgra_bytes(self) -> bytes:
        """Raw top-down premultiplied BGRA bytes (useful for offscreen verification)."""
        return ct.string_at(self.bits, self.width * self.height * 4)

    def close(self):
        if getattr(self, "gfx", None):
            self.dll.GdipDeleteGraphics(self.gfx)
            self.gfx = ct.c_void_p()
        if getattr(self, "mem_dc", None):
            if getattr(self, "old_bitmap", None):
                self.gdi.SelectObject(self.mem_dc, self.old_bitmap)
                self.old_bitmap = None
            self.gdi.DeleteDC(self.mem_dc)
            self.mem_dc = None
        if getattr(self, "bitmap", None):
            self.gdi.DeleteObject(self.bitmap)
            self.bitmap = None
        if getattr(self, "screen_dc", None):
            self.user.ReleaseDC(None, self.screen_dc)
            self.screen_dc = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
