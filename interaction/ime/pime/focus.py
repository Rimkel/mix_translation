"""Native TSF guard. Observe window changes only, never keyboard input or text."""
import ctypes as ct
from ctypes import wintypes as wt
import os
import threading
from time import monotonic
from typing import NamedTuple


class InputTarget(NamedTuple):
    hwnd: int
    pid: int
    focus: int
    allow_translation: bool
    epoch: int = 0


class _GuiThreadInfo(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("flags", wt.DWORD),
                ("active", wt.HWND), ("focus", wt.HWND), ("capture", wt.HWND),
                ("menu", wt.HWND), ("move", wt.HWND), ("caret", wt.HWND),
                ("rect", wt.RECT)]


def input_target(hwnd, pid, focus, name, style, control_pid):
    """Scope a user-initiated TSF composition, never authorize external input."""
    if not hwnd or not focus or not pid or not control_pid or not name:
        return None
    # The low bits of custom windows are not Win32 EDIT styles. Custom
    # controls must disable their IME context for sensitive input themselves.
    editor = name.lower() == "edit" or name.lower().startswith("richedit")
    if editor and style & (0x20 | 0x800):
        return None
    # One HWND may host multiple TSF editors. The focus epoch below catches
    # reported changes within a window. Never bridge separate process owners.
    return InputTarget(hwnd, control_pid, focus, pid == control_pid)


class FocusHistory:
    """PIME has no RPC for a focus round trip. Keep an epoch per backend."""
    def __init__(self, epoch=0):
        self.epoch = epoch
        self.retry_at = monotonic() + 1.0
        self.started = threading.Event()
        self.thread = threading.Thread(target=self._listen, daemon=True)
        try:
            self.thread.start()
        except (RuntimeError, OSError):
            return
        # Do not stall every keystroke when Windows cannot install the hooks.
        self.started.wait(.1)

    def _listen(self):
        user = ct.windll.user32
        callback_type = ct.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG,
                                       wt.LONG, wt.DWORD, wt.DWORD)

        @callback_type
        def changed(*_):
            self.epoch += 1

        user.SetWinEventHook.restype = wt.HANDLE
        hooks = []
        try:
            for event in (3, 0x8005):  # EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_FOCUS
                handle = user.SetWinEventHook(event, event, None, changed, 0, 0, 0)
                if not handle:
                    return
                hooks.append(handle)
            msg = wt.MSG()
            self.started.set()
            while user.GetMessageW(ct.byref(msg), None, 0, 0) > 0:
                user.TranslateMessage(ct.byref(msg))
                user.DispatchMessageW(ct.byref(msg))
        finally:
            self.started.clear()
            for hook in hooks:
                user.UnhookWinEvent(wt.HANDLE(hook))

    def snapshot(self):
        if not self.started.is_set() or not self.thread.is_alive():
            return None
        version = self.epoch
        target = focused_editor()
        if target and version == self.epoch and self.started.is_set() and self.thread.is_alive():
            return target._replace(epoch=version)
        return None


def focused_editor():
    user = ct.windll.user32
    user.GetForegroundWindow.restype = wt.HWND
    hwnd = user.GetForegroundWindow()
    if not hwnd:
        return None
    pid, control_pid = wt.DWORD(), wt.DWORD()
    thread = user.GetWindowThreadProcessId(wt.HWND(hwnd), ct.byref(pid))
    info = _GuiThreadInfo()
    info.size = ct.sizeof(info)
    if not thread or not user.GetGUIThreadInfo(thread, ct.byref(info)):
        return None
    # GUI_INMOVESIZE, GUI_INMENUMODE, GUI_SYSTEMMENUMODE, GUI_POPUPMENUMODE
    if not info.focus or info.active != hwnd or info.flags & 0x1E:
        return None
    is_child = bool(user.IsChild(wt.HWND(hwnd), wt.HWND(info.focus)))
    if info.focus != hwnd and not is_child:
        return None
    user.GetWindowThreadProcessId(wt.HWND(info.focus), ct.byref(control_pid))
    name = ct.create_unicode_buffer(128)
    if not user.GetClassNameW(wt.HWND(info.focus), name, len(name)):
        return None
    if not user.IsWindowEnabled(wt.HWND(info.focus)) or not user.IsWindowVisible(wt.HWND(info.focus)):
        return None
    style = user.GetWindowLongW(wt.HWND(info.focus), -16)
    target = input_target(hwnd, pid.value, info.focus, name.value, style, control_pid.value)
    if user.GetForegroundWindow() == hwnd:
        return target
    return None


_history = None


def current_target():
    global _history
    if os.name != "nt":
        return None
    if _history is None:
        _history = FocusHistory()
    elif not _history.thread.is_alive():
        if monotonic() < _history.retry_at:
            return None
        # RPC dispatch is serial. A dead listener's epoch is final, and the
        # unobserved interval must revoke every client's old focus binding.
        _history = FocusHistory(_history.epoch + 1)
    return _history.snapshot()
