"""Physical screen coordinates for editors without a Win32 caret.

Use only on the MixCaret MTA worker. Chromium can expose the IME composition,
insertion point or focused edit box even when OBJID_CARET is unavailable.
No text/value calls, tree walks, focus changes or provider objects in the cache.
"""
from __future__ import annotations

from contextlib import ExitStack
import ctypes as ct
from ctypes import wintypes as wt
import math
import ntpath
from uuid import UUID


# UIAutomationClient.h. Embedded x86 Python has ctypes but no COM bindings.
_AUTOMATION8 = UUID("E22AD333-B25F-460C-83D0-0581107395C9").bytes_le
_AUTOMATION2 = UUID("34723AFF-0C9D-49D0-9896-7AB52DF8CD8A").bytes_le
_TEXT_EDIT = (10032, UUID("17E21576-996C-4870-99D9-BFF323380C06").bytes_le)
_TEXT2 = (10024, UUID("506A921A-FCC9-409F-B23B-37EB74106872").bytes_le)
_TEXT = (10014, UUID("32EBA289-3583-42C9-9C59-3B6D9A1E9B6A").bytes_le)
_LEGACY = (10018, UUID("828055AD-355B-4435-86D5-3B51C14A9B1B").bytes_le)
_SERVICE_PROVIDER = UUID("6D5140C1-7436-11CE-8034-00AA006009FA").bytes_le
_ACCESSIBLE = UUID("618736E0-3C3D-11CF-810C-00AA00389B71").bytes_le
_ACCESSIBLE_TEXT = UUID("24FD2FFB-3AAD-4A08-8335-A3AD89C0FB4B").bytes_le


def _call(obj, slot, *args):
    """HRESULT methods with pointer arguments and 32-bit integer inputs."""
    table = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    types = [ct.c_int if isinstance(arg, int) else ct.c_void_p for arg in args]
    method = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *types)(table[slot])
    return method(obj, *args)


def _interface(stack, obj, slot, *args):
    result = ct.c_void_p()
    if _call(obj, slot, *args, ct.byref(result)) == 0 and result:
        stack.callback(_call, result, 2)  # IUnknown::Release
        return result
    return None


def _property(obj, slot):
    result = ct.c_int()
    if _call(obj, slot, ct.byref(result)) == 0:
        return result.value
    return None


def _line(box, bounds):
    """Reject invisible, stale and malformed provider geometry."""
    if not box or not all(math.isfinite(v) for v in box):
        return None
    x, y, width, height = box
    if (0 <= width <= bounds.right - bounds.left and 3 <= height <= 320
            and bounds.left <= x <= bounds.right and bounds.top <= y < y + height <= bounds.bottom):
        return round(x), math.floor(y), math.ceil(y + height)
    return None


def _last_box(text_range):
    """GetBoundingRectangles returns a SAFEARRAY of x,y,width,height doubles."""
    api = ct.WinDLL("oleaut32", winmode=0x800)
    array = ct.c_void_p()
    if _call(text_range, 10, ct.byref(array)) != 0 or not array:
        return None
    try:
        low, high = ct.c_long(), ct.c_long()
        if (api.SafeArrayGetDim(array) != 1 or api.SafeArrayGetElemsize(array) != ct.sizeof(ct.c_double)
                or api.SafeArrayGetLBound(array, 1, ct.byref(low))
                or api.SafeArrayGetUBound(array, 1, ct.byref(high))):
            return None
        count = high.value - low.value + 1
        data = ct.POINTER(ct.c_double)()
        if not (4 <= count <= 4096 and count % 4 == 0) or api.SafeArrayAccessData(array, ct.byref(data)):
            return None
        try:
            return data[count - 4:count] if data else None
        finally:
            api.SafeArrayUnaccessData(array)
    finally:
        api.SafeArrayDestroy(array)


def _range_box(element, pattern):
    with ExitStack() as stack:
        key, iid = pattern
        # IUIAutomationElement::GetCurrentPatternAs
        provider = _interface(stack, element, 14, key, ct.create_string_buffer(iid))
        if not provider:
            return None
        if pattern == _TEXT_EDIT:
            span = _interface(stack, provider, 9)  # GetActiveComposition
        elif pattern == _TEXT2:
            active = wt.BOOL()
            span = _interface(stack, provider, 10, ct.byref(active))  # GetCaretRange
            if not active.value:
                return None
        else:
            selection = _interface(stack, provider, 5)  # GetSelection
            if not selection or _property(selection, 3) != 1:
                return None
            span = _interface(stack, selection, 4, 0)
        if not span:
            return None
        box = _last_box(span)
        if not box and pattern != _TEXT_EDIT:
            # Empty rectangles are legal for a collapsed range. Expand only
            # the private range object. Never change the editor's selection.
            if _call(span, 6, 0) == 0:  # ExpandToEnclosingUnit(TextUnit_Character)
                box = _last_box(span)
        return box


def _character_line(text, bounds, preedit_length, valid):
    """IAccessibleText exposes pixel rectangles independently of UIA ranges."""
    offset = _property(text, 5)  # get_caretOffset
    if offset is None or offset < 0:
        return None

    def extent(index):
        if index < 0 or not valid():
            return None
        values = [wt.LONG() for _ in range(4)]
        # get_characterExtents(index, IA2_COORDTYPE_SCREEN_RELATIVE, ...)
        if _call(text, 6, index, 0, *(ct.byref(v) for v in values)) != 0:
            return None
        box = [v.value for v in values]
        line = _line(box, bounds)
        if line and box[2] <= 256 and box[3] <= 160:
            return line, box[2]
        return None

    # Some providers have no box at the trailing insertion point.
    current = extent(offset)
    if current:
        x, top, bottom = current[0]
    else:
        previous = extent(offset - 1)
        if not previous:
            return None
        (x, top, bottom), width = previous
        x += width
    if 0 < preedit_length <= offset:
        start = extent(offset - preedit_length)
        if start:
            left, y1, y2 = start[0]
            # A wrapped syllable must follow its last line.
            if left <= x and max(y1, top) < min(y2, bottom):
                x = left
    return (x, top, bottom) if x <= bounds.right else None


def _legacy_line(element, bounds, preedit_length, valid):
    """Ask only the verified, focused Edit for its IA2 caret geometry."""
    with ExitStack() as stack:
        key, iid = _LEGACY
        legacy = _interface(stack, element, 14, key, ct.create_string_buffer(iid))
        acc = _interface(stack, legacy, 26) if legacy else None  # GetIAccessible
        if not acc or not valid():
            return None
        service = _interface(stack, acc, 0, ct.create_string_buffer(_SERVICE_PROVIDER))
        if not service:
            return None
        text = _interface(stack, service, 3, ct.create_string_buffer(_ACCESSIBLE),
                          ct.create_string_buffer(_ACCESSIBLE_TEXT))
        return _character_line(text, bounds, preedit_length, valid) if text else None


def _qq_scale(editor):
    """Scope the approximate first-line placement to the QQ desktop client."""
    user = ct.WinDLL("user32", winmode=0x800)
    name = ct.create_unicode_buffer(128)
    if (not user.GetClassNameW(wt.HWND(editor.hwnd), name, len(name))
            or not name.value.startswith("Chrome_WidgetWin_")):
        return None
    kernel = ct.WinDLL("kernel32", winmode=0x800)
    kernel.OpenProcess.restype = wt.HANDLE
    process = kernel.OpenProcess(0x1000, False, editor.pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        return None
    try:
        path = ct.create_unicode_buffer(1024)
        length = wt.DWORD(len(path))
        if (not kernel.QueryFullProcessImageNameW(wt.HANDLE(process), 0, path, ct.byref(length))
                or ntpath.basename(path.value).lower() != "qq.exe"):
            return None
    finally:
        kernel.CloseHandle(wt.HANDLE(process))
    dpi = user.GetDpiForWindow(wt.HWND(editor.hwnd)) if hasattr(user, "GetDpiForWindow") else 96
    return max(96, dpi) / 96


def _chat_first_line(rect, bounds, scale):
    """QQ NT can expose just the multiline input area, excluding its toolbar."""
    if not scale:
        return None
    height = rect.bottom - rect.top
    if (height < 48 * scale or rect.right - rect.left < 160 * scale
            or rect.top < (bounds.top + bounds.bottom) // 2
            or not 0 <= bounds.bottom - rect.bottom <= 120 * scale):
        return None
    # Insets and line height in logical pixels, relative to the editable
    # region. Never use the bottom of QQ's window or the Send toolbar.
    return _line((rect.left + 19 * scale, rect.top + 9 * scale, 0, 17 * scale), bounds)


class CaretProvider:
    """Reuse the UIA client only for this worker's lifetime and apartment."""

    def __init__(self):
        create = ct.WinDLL("ole32", winmode=0x800).CoCreateInstance
        obj = ct.c_void_p()
        self._client = None
        if create(ct.create_string_buffer(_AUTOMATION8), None, 1,
                  ct.create_string_buffer(_AUTOMATION2), ct.byref(obj)) == 0 and obj:
            self._client = obj
            _call(obj, 61, 100)  # IUIAutomation2::put_ConnectionTimeout
            _call(obj, 63, 100)  # IUIAutomation2::put_TransactionTimeout

    def close(self):
        if self._client:
            _call(self._client, 2)
            self._client = None

    def locate(self, editor, bounds, valid, preedit_length=0):
        if not self._client or not bounds or not valid():
            return None
        with ExitStack() as stack:
            element = _interface(stack, self._client, 8)  # GetFocusedElement
            if (not element or _property(element, 20) != editor.pid
                    or _property(element, 35) != 0 or not _property(element, 26)):
                return None
            for pattern in (_TEXT_EDIT, _TEXT2, _TEXT):
                if not valid():
                    return None
                line = _line(_range_box(element, pattern), bounds)
                if line:
                    return line
            if not valid():
                return None
            role = _property(element, 21)
            rect = wt.RECT()
            if (role not in (50004, 50030) or _call(element, 43, ct.byref(rect)) != 0
                    or not (bounds.left <= rect.left < rect.right <= bounds.right
                            and bounds.top <= rect.top < rect.bottom <= bounds.bottom)):
                return None
            if role == 50004 and valid():  # Edit, not a document or a whole window
                try:
                    line = _legacy_line(element, rect, preedit_length, valid)
                except (AttributeError, ValueError, OSError):
                    line = None
                if not valid():
                    return None
                if line:
                    return line
                line = _chat_first_line(rect, bounds, _qq_scale(editor))
                if line:
                    return line
            if 10 <= rect.bottom - rect.top <= 180 and rect.right - rect.left >= 16:
                return _line((rect.left + 8, rect.top, 0, rect.bottom - rect.top), bounds)
        return None
