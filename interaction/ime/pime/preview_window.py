"""Short-lived Win32 preview owned by the worker, independent of TSF edit sessions.

No keystrokes, clipboard or editor access. Windows' built-in static controls
expose plain, selectable-by-accessibility text and never take keyboard focus.
"""
import ctypes as ct
from ctypes import wintypes as wt
from time import monotonic


class _Monitor(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("bounds", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]


def show_preview(message, editor, stopped, active, shown, duration):
    from .focus import _GuiThreadInfo

    user = ct.WinDLL("user32", use_last_error=True)
    gdi = ct.WinDLL("gdi32", use_last_error=True)
    user.CreateWindowExW.restype = wt.HWND
    user.MonitorFromWindow.restype = wt.HANDLE
    user.GetDC.restype = wt.HDC
    gdi.CreateFontW.restype = gdi.SelectObject.restype = wt.HANDLE
    # Thread-local DPI change. This worker exits after displaying one proposal.
    if hasattr(user, "SetThreadDpiAwarenessContext"):
        user.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
    target = wt.HWND(editor.hwnd)
    info = _Monitor(ct.sizeof(_Monitor))
    monitor = user.MonitorFromWindow(target, 2)
    if not monitor or not user.GetMonitorInfoW(wt.HANDLE(monitor), ct.byref(info)):
        raise OSError("monitor unavailable")
    area = info.work
    scale = max(96, user.GetDpiForWindow(target) if hasattr(user, "GetDpiForWindow") else 96) / 96
    pad = round(14 * scale)
    max_w = min(round(660 * scale), area.right - area.left - 4 * pad)
    if max_w < 140:
        raise OSError("no room for preview")
    anchor = None
    gui = _GuiThreadInfo(ct.sizeof(_GuiThreadInfo))
    tid = user.GetWindowThreadProcessId(target, None)
    if tid and user.GetGUIThreadInfo(tid, ct.byref(gui)) and gui.caret:
        point = wt.POINT(gui.rect.left, gui.rect.bottom)
        if user.ClientToScreen(wt.HWND(gui.caret), ct.byref(point)):
            anchor = (point.x, point.y)
    # Use standard text controls and system colors, including high contrast.
    hwnd = None
    fonts = []
    try:
        lines = message.split("\n")
        dc = user.GetDC(None)
        if not dc:
            raise OSError("missing display context")
        sizes = []
        try:
            for i, line in enumerate(lines):
                heading = len(lines) == 3 and i == 0
                hint = len(lines) == 3 and i == 2
                height = round((15 if hint else 17 if heading else 20) * scale)
                font = gdi.CreateFontW(-height, 0, 0, 0, 600 if heading else 400,
                                       0, 0, 0, 1, 0, 0, 5, 0, "Microsoft YaHei UI")
                if not font:
                    raise OSError("missing preview font")
                fonts.append(wt.HANDLE(font))
                previous = gdi.SelectObject(wt.HDC(dc), fonts[-1])
                try:
                    rect = wt.RECT(0, 0, max_w, 0)
                    # DT_CALCRECT | DT_WORDBREAK | DT_NOPREFIX | DT_EDITCONTROL
                    if not user.DrawTextW(wt.HDC(dc), line, -1, ct.byref(rect), 0x2c10):
                        raise OSError("cannot measure preview")
                    sizes.append((rect.right, rect.bottom + 4))
                finally:
                    gdi.SelectObject(wt.HDC(dc), wt.HANDLE(previous))
        finally:
            user.ReleaseDC(None, wt.HDC(dc))
        width = max(w for w, _ in sizes) + 2 * pad + 8
        height = sum(h for _, h in sizes) + (len(lines) + 1) * pad + 4
        if width > area.right - area.left or height > area.bottom - area.top:
            raise ValueError("preview would be clipped")
        if anchor:
            x, y = anchor[0], anchor[1] + pad
            if y + height > area.bottom:
                y -= height + 4 * pad
        else:
            rect = wt.RECT()
            if not user.GetWindowRect(target, ct.byref(rect)):
                raise OSError("target unavailable")
            x = (rect.left + rect.right - width) // 2
            y = rect.bottom - height - max(2 * pad, (rect.bottom - rect.top) // 10)
        x = max(area.left, min(x, area.right - width))
        y = max(area.top, min(y, area.bottom - height))
        if not active():
            return
        # WS_EX_NOACTIVATE | TOPMOST | TRANSPARENT. SS_NOPREFIX keeps '&' literal.
        hwnd = user.CreateWindowExW(0x08000028, "STATIC", "Mix · 翻译预览", 0x80800005,
                                    x, y, width, height, None, None, None, None)
        if not hwnd:
            raise OSError("cannot create preview")
        parent = wt.HWND(hwnd)
        # Fill the client area with the system background of a standard static.
        panel = user.CreateWindowExW(0, "STATIC", "", 0x50000080, 0, 0, width-2, height-2,
                                     parent, None, None, None)
        if not panel:
            raise OSError("cannot create preview panel")
        top = pad
        for line, (_, h), font in zip(lines, sizes, fonts):
            label = user.CreateWindowExW(0, "STATIC", line, 0x50002080, pad, top,
                                         width - 2 * pad - 2, h, wt.HWND(panel), None, None, None)
            if not label:
                raise OSError("cannot create preview text")
            user.SendMessageW(wt.HWND(label), 0x30, font, 1)  # WM_SETFONT
            top += h + pad
        if not active():
            return
        user.ShowWindow(parent, 4)  # SW_SHOWNOACTIVATE
        user.UpdateWindow(parent)
        if not user.IsWindowVisible(parent):
            raise OSError("hidden preview")
        shown()
        deadline = monotonic() + duration
        msg = wt.MSG()
        while monotonic() < deadline and not stopped.is_set():
            while user.PeekMessageW(ct.byref(msg), None, 0, 0, 1):
                user.TranslateMessage(ct.byref(msg))
                user.DispatchMessageW(ct.byref(msg))
            if not user.IsWindowVisible(parent) or not active():
                break
            stopped.wait(.08)
    finally:
        if hwnd:
            user.DestroyWindow(wt.HWND(hwnd))
        for font in fonts:
            gdi.DeleteObject(font)
