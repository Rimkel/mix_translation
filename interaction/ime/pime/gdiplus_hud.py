"""Pure-stdlib Win32 GDI+ per-pixel-alpha layered HUD renderer (x86 and x64 safe).

Used by both the custom horizontal candidate bar and the translation preview HUD
inside the 32-bit PIME process (no Qt or Pillow dependency).
"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import math
import os
import threading
from uuid import UUID

from .mix_theme import argb

_ULW_ALPHA = 2
_AC_SRC_OVER = 0
_AC_SRC_ALPHA = 1
_BI_RGB = 0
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


def _user32():
    user = ct.WinDLL("user32", use_last_error=True)
    user.CreateWindowExW.restype = wt.HWND
    user.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    user.MonitorFromWindow.restype = wt.HANDLE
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


def monitor_metrics(hwnd: int) -> tuple[wt.RECT, float]:
    """Return (work_area_rect, dpi_scale) for the monitor hosting hwnd."""
    user = _user32()
    target = wt.HWND(hwnd)
    info = _Monitor(ct.sizeof(_Monitor))
    mon = user.MonitorFromWindow(target, 2)
    if not mon or not user.GetMonitorInfoW(wt.HANDLE(mon), ct.byref(info)):
        raise OSError("monitor unavailable")
    dpi = user.GetDpiForWindow(target) if hasattr(user, "GetDpiForWindow") else 96
    return info.work, max(96, dpi) / 96.0


class _Guid(ct.Structure):
    _fields_ = [("data", ct.c_uint32 * 4)]

    @classmethod
    def parse(cls, text: str) -> "_Guid":
        return cls.from_buffer_copy(UUID(text).bytes_le)


class _VariantI4(ct.Structure):
    _fields_ = [
        ("vt", ct.c_ushort),
        ("r1", ct.c_ushort),
        ("r2", ct.c_ushort),
        ("r3", ct.c_ushort),
        ("lVal", ct.c_long),
        ("pad", ct.c_void_p if ct.sizeof(ct.c_void_p) == 8 else ct.c_long),
    ]


_CLSID_UI_AUTOMATION = _Guid.parse("{FF48DBA4-60EF-4201-AA87-54103EEF594E}")
_IID_UI_AUTOMATION = _Guid.parse("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")
_IID_IACCESSIBLE = _Guid.parse("{618736E0-3C3D-11CF-810C-00AA00389B71}")
_OBJID_CARET = 0xFFFFFFF8
_UIA_TEXT_PATTERN2_ID = 10024
_UIA_TEXT_PATTERN_ID = 10014

_uia_tls = threading.local()


def _com_slot(obj, index: int, restype, *argtypes):
    vtable = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    return ct.WINFUNCTYPE(restype, ct.c_void_p, *argtypes)(vtable[index])


def _com_release(obj):
    if obj and obj.value:
        try:
            _com_slot(obj, 2, ct.c_ulong)(obj)
        except Exception:
            pass


def _thread_uia():
    """Return a thread-local IUIAutomation COM instance (lazy, zero-dependency)."""
    uia = getattr(_uia_tls, "uia", None)
    if uia is not None:
        return uia or None
    try:
        ole32 = ct.WinDLL("ole32", use_last_error=True)
        ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED (OK if already STA)
        inst = ct.c_void_p()
        hr = ole32.CoCreateInstance(
            ct.byref(_CLSID_UI_AUTOMATION), None, 1,
            ct.byref(_IID_UI_AUTOMATION), ct.byref(inst),
        )
        _uia_tls.uia = inst if (hr == 0 and inst.value) else False
        return _uia_tls.uia or None
    except Exception:
        _uia_tls.uia = False
        return None


def _msaa_caret(hwnd: int) -> tuple[int, int, int] | None:
    """Tier 2: MSAA OBJID_CARET (works in Chromium, Electron, Qt, Office, Firefox)."""
    try:
        oleacc = ct.WinDLL("oleacc", use_last_error=True)
        oleacc.AccessibleObjectFromWindow.argtypes = [
            wt.HWND, ct.c_uint32, ct.POINTER(_Guid), ct.POINTER(ct.c_void_p),
        ]
        oleacc.AccessibleObjectFromWindow.restype = ct.c_long
        obj = ct.c_void_p()
        hr = oleacc.AccessibleObjectFromWindow(
            wt.HWND(hwnd), _OBJID_CARET, ct.byref(_IID_IACCESSIBLE), ct.byref(obj),
        )
        if hr != 0 or not obj.value:
            return None
        try:
            x, y, w, h = ct.c_long(), ct.c_long(), ct.c_long(), ct.c_long()
            v = _VariantI4(vt=3, lVal=0)  # VT_I4, CHILDID_SELF
            fn = _com_slot(
                obj, 22, ct.c_long,
                ct.POINTER(ct.c_long), ct.POINTER(ct.c_long),
                ct.POINTER(ct.c_long), ct.POINTER(ct.c_long), _VariantI4,
            )
            if fn(obj, ct.byref(x), ct.byref(y), ct.byref(w), ct.byref(h), v) == 0:
                if (w.value > 0 or h.value > 0) and (x.value != 0 or y.value != 0):
                    return int(x.value), int(y.value), int(y.value + max(18, h.value))
        finally:
            _com_release(obj)
    except Exception:
        pass
    return None


def _uia_caret(editor_hwnd: int) -> tuple[int, int, int] | None:
    """Tier 3: UI Automation TextPattern2::GetCaretRange / TextPattern::GetSelection / compact input rect."""
    uia = _thread_uia()
    if not uia:
        return None
    try:
        oleaut = ct.WinDLL("oleaut32", use_last_error=True)
        oleaut.SafeArrayGetLBound.argtypes = [ct.c_void_p, ct.c_uint, ct.POINTER(ct.c_long)]
        oleaut.SafeArrayGetUBound.argtypes = [ct.c_void_p, ct.c_uint, ct.POINTER(ct.c_long)]
        oleaut.SafeArrayAccessData.argtypes = [ct.c_void_p, ct.POINTER(ct.c_void_p)]
        oleaut.SafeArrayUnaccessData.argtypes = [ct.c_void_p]
        oleaut.SafeArrayDestroy.argtypes = [ct.c_void_p]

        elem = ct.c_void_p()
        if _com_slot(uia, 8, ct.c_long, ct.POINTER(ct.c_void_p))(uia, ct.byref(elem)) != 0 or not elem.value:
            return None
        try:
            # Verify the focused UIA element belongs to the active editor's process.
            user = _user32()
            target_pid = wt.DWORD()
            user.GetWindowThreadProcessId(wt.HWND(editor_hwnd), ct.byref(target_pid))
            elem_pid = ct.c_int()
            # IUIAutomationElement::get_CurrentProcessId is slot 22
            if _com_slot(elem, 22, ct.c_long, ct.POINTER(ct.c_int))(elem, ct.byref(elem_pid)) == 0:
                if target_pid.value and elem_pid.value and elem_pid.value != target_pid.value:
                    return None

            get_pat = _com_slot(elem, 16, ct.c_long, ct.c_int, ct.POINTER(ct.c_void_p))
            rng = ct.c_void_p()

            pat2 = ct.c_void_p()
            if get_pat(elem, _UIA_TEXT_PATTERN2_ID, ct.byref(pat2)) == 0 and pat2.value:
                try:
                    is_active = ct.c_int()
                    _com_slot(pat2, 10, ct.c_long, ct.POINTER(ct.c_int), ct.POINTER(ct.c_void_p))(
                        pat2, ct.byref(is_active), ct.byref(rng)
                    )
                finally:
                    _com_release(pat2)

            if not rng.value:
                pat = ct.c_void_p()
                if get_pat(elem, _UIA_TEXT_PATTERN_ID, ct.byref(pat)) == 0 and pat.value:
                    try:
                        arr = ct.c_void_p()
                        if _com_slot(pat, 5, ct.c_long, ct.POINTER(ct.c_void_p))(pat, ct.byref(arr)) == 0 and arr.value:
                            try:
                                length = ct.c_int()
                                _com_slot(arr, 3, ct.c_long, ct.POINTER(ct.c_int))(arr, ct.byref(length))
                                if length.value > 0:
                                    _com_slot(arr, 4, ct.c_long, ct.c_int, ct.POINTER(ct.c_void_p))(arr, 0, ct.byref(rng))
                            finally:
                                _com_release(arr)
                    finally:
                        _com_release(pat)

            if rng.value:
                try:
                    psa = ct.c_void_p()
                    if _com_slot(rng, 10, ct.c_long, ct.POINTER(ct.c_void_p))(rng, ct.byref(psa)) == 0 and psa.value:
                        try:
                            lb, ub = ct.c_long(), ct.c_long()
                            oleaut.SafeArrayGetLBound(psa, 1, ct.byref(lb))
                            oleaut.SafeArrayGetUBound(psa, 1, ct.byref(ub))
                            count = ub.value - lb.value + 1
                            if count >= 4:
                                ptr = ct.c_void_p()
                                if oleaut.SafeArrayAccessData(psa, ct.byref(ptr)) == 0:
                                    try:
                                        vals = (ct.c_double * count).from_address(ptr.value)
                                        x, y, w, h = vals[count - 4:count]
                                        if h > 0 or w > 0:
                                            return int(x), int(y), int(y + max(18, h))
                                    finally:
                                        oleaut.SafeArrayUnaccessData(psa)
                        finally:
                            oleaut.SafeArrayDestroy(psa)
                finally:
                    _com_release(rng)

            # Compact input box fallback (e.g. single-line chat inputs without TextRange rects).
            rect = wt.RECT()
            if _com_slot(elem, 43, ct.c_long, ct.POINTER(wt.RECT))(elem, ct.byref(rect)) == 0:
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if 20 <= w <= 1400 and 14 <= h <= 160:
                    return int(rect.left + 8), int(rect.top), int(rect.bottom)
        finally:
            _com_release(elem)
    except Exception:
        pass
    return None


def caret_anchor(hwnd: int, focus_hwnd: int | None = None) -> tuple[int, int, int] | None:
    """Return (screen_x, caret_top_y, caret_bottom_y) across Win32, MSAA, and UIA apps."""
    from .focus import _GuiThreadInfo

    user = _user32()
    target = wt.HWND(hwnd)
    if not user.IsWindow(target):
        return None

    # Tier 1: Classic Win32 caret (fastest, <0.05ms).
    gui = _GuiThreadInfo(ct.sizeof(_GuiThreadInfo))
    tid = user.GetWindowThreadProcessId(target, None)
    if tid and user.GetGUIThreadInfo(tid, ct.byref(gui)) and gui.caret:
        top = wt.POINT(gui.rect.left, gui.rect.top)
        bot = wt.POINT(gui.rect.left, gui.rect.bottom)
        caret_hwnd = wt.HWND(gui.caret)
        if user.ClientToScreen(caret_hwnd, ct.byref(top)) and user.ClientToScreen(caret_hwnd, ct.byref(bot)):
            if bot.y <= top.y:
                bot.y = top.y + 18
            return top.x, top.y, bot.y

    # Tier 2: MSAA OBJID_CARET (Chrome, Edge, Electron, Firefox, Qt, Office).
    for candidate_hwnd in (focus_hwnd or gui.focus, hwnd):
        if candidate_hwnd:
            pos = _msaa_caret(int(candidate_hwnd))
            if pos is not None:
                return pos

    # Tier 3: UI Automation TextPattern2 / TextPattern / compact focused input rect.
    pos = _uia_caret(hwnd)
    if pos is not None:
        return pos

    # Tier 4: Compact child focus control rectangle (e.g. custom chat input HWND).
    child = focus_hwnd or gui.focus
    if child and int(child) != int(hwnd):
        rect = wt.RECT()
        if user.GetWindowRect(wt.HWND(child), ct.byref(rect)):
            h = rect.bottom - rect.top
            if 14 <= h <= 160 and rect.right > rect.left:
                return int(rect.left + 8), int(rect.top), int(rect.bottom)

    return None


def place_near_caret(
    hwnd: int,
    width: int,
    height: int,
    *,
    anchor: tuple[int, int, int] | None = None,
    gap: int = 10,
    shadow_margin: int = 8,
    prefer_above: bool = False,
) -> tuple[int, int]:
    """Position a floating HUD cleanly near the caret (or lower center of editor)."""
    area, _ = monitor_metrics(hwnd)
    if anchor is not None:
        cx, top_y, bot_y = anchor
        x = cx - shadow_margin
        if prefer_above:
            y = top_y - height - gap + shadow_margin
            if y < area.top:
                y = bot_y + gap - shadow_margin
        else:
            y = bot_y + gap - shadow_margin
            if y + height > area.bottom:
                y = top_y - height - gap + shadow_margin
    else:
        user = _user32()
        rect = wt.RECT()
        if not user.GetWindowRect(wt.HWND(hwnd), ct.byref(rect)):
            raise OSError("target unavailable")
        x = (rect.left + rect.right - width) // 2
        y = rect.bottom - height - max(24, (rect.bottom - rect.top) // 10)
    x = max(area.left, min(x, area.right - width))
    y = max(area.top, min(y, area.bottom - height))
    return int(x), int(y)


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
