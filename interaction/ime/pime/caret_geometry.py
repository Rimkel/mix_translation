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
from uuid import UUID


# UIAutomationClient.h. Embedded x86 Python has ctypes but no COM bindings.
_AUTOMATION8 = UUID("E22AD333-B25F-460C-83D0-0581107395C9").bytes_le
_AUTOMATION2 = UUID("34723AFF-0C9D-49D0-9896-7AB52DF8CD8A").bytes_le
_TEXT_EDIT = (10032, UUID("17E21576-996C-4870-99D9-BFF323380C06").bytes_le)
_TEXT2 = (10024, UUID("506A921A-FCC9-409F-B23B-37EB74106872").bytes_le)
_TEXT = (10014, UUID("32EBA289-3583-42C9-9C59-3B6D9A1E9B6A").bytes_le)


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
        return _last_box(span) if span else None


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

    def locate(self, editor, bounds, valid):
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
            # If the provider has no range rectangles, anchor to a small
            # focused Edit/Document, never the web view's entire viewport.
            rect = wt.RECT()
            if (valid() and _property(element, 21) in (50004, 50030)
                    and _call(element, 43, ct.byref(rect)) == 0
                    and 10 <= rect.bottom - rect.top <= 180 and rect.right - rect.left >= 16):
                return _line((rect.left + 8, rect.top, 0, rect.bottom - rect.top), bounds)
        return None
