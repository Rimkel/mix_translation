"""Local Windows input history for an explicitly bound external UIA editor.

Start and close this on a thread with a live Win32/Qt message loop. Callbacks do
no COM work, logging, input injection, or GetAsyncKeyState reads. They retain
only counters and pressed virtual keys, never typed characters. This is a
conservative guard, not an atomic cross-process compare-and-swap guarantee.

IME handling is deliberately narrow: the default denies external operations.
An explicit English/non-IME profile still requires the target focused HWND's
IMM composition buffer to be known empty. Chinese/TSF/unknown layouts are not
treated as idle just because IMM failed to expose a context.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading

from .core import UnsafeInput
from .win32 import IS_WINDOWS, user32, imm32


WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_FOCUS = 0x8005
WINEVENT_OUTOFCONTEXT = 0
GA_ROOT = 2
GCS_COMPSTR = 8
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
MOUSE_ACTIONS = frozenset(range(0x201, 0x20F))
CTRL_KEYS = frozenset((0x11, 0xA2, 0xA3))
ALT_KEYS = frozenset((0x12, 0xA4, 0xA5))
SHIFT_META_KEYS = frozenset((0x10, 0xA0, 0xA1, 0x5B, 0x5C))
MODIFIER_KEYS = CTRL_KEYS | ALT_KEYS | SHIFT_META_KEYS

_CALLBACK = ctypes.WINFUNCTYPE if hasattr(ctypes, "WINFUNCTYPE") else ctypes.CFUNCTYPE
HOOKPROC = _CALLBACK(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
WINEVENTPROC = _CALLBACK(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                       wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                ("rcCaret", wintypes.RECT)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


if IS_WINDOWS:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HANDLE
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
                                      WINEVENTPROC, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    user32.SetWinEventHook.restype = wintypes.HANDLE
    user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
    user32.UnhookWinEvent.restype = wintypes.BOOL
    user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
    user32.GetLastInputInfo.restype = wintypes.BOOL
    user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
    user32.GetKeyboardLayout.restype = wintypes.HANDLE
    user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
    user32.GetGUIThreadInfo.restype = wintypes.BOOL
    imm32.ImmIsIME.argtypes = [wintypes.HANDLE]
    imm32.ImmIsIME.restype = wintypes.BOOL
else:
    kernel32 = None


class WindowsActivityMonitor:
    """Global history only; it never selects, reads or writes an input control."""
    def __init__(self, *, allow_english_non_ime=False, user_api=None, imm_api=None, kernel_api=None):
        self._user = user32 if user_api is None else user_api
        self._imm = imm32 if imm_api is None else imm_api
        self._kernel = kernel32 if kernel_api is None else kernel_api
        self.allow_english_non_ime = bool(allow_english_non_ime)
        self._owner = threading.get_ident()
        self._epoch = 0
        self._active = False
        self._fault = None
        self._handles = []
        self._down = set()
        self._ignored_hotkeys = set()
        self._input_serial = 0
        self._checked_serial = 0
        self._checked_input_tick = None
        self._foreground = 0
        self._focus = None
        self._keyboard_callback = HOOKPROC(self._keyboard_hook)
        self._mouse_callback = HOOKPROC(self._mouse_hook)
        self._event_callback = WINEVENTPROC(self._window_event)

    @property
    def active(self):
        return self._active and self._fault is None

    def _same_thread(self):
        if threading.get_ident() != self._owner:
            raise UnsafeInput("activity_monitor_wrong_thread")

    def _last_input_tick(self):
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not self._user.GetLastInputInfo(ctypes.byref(info)):
            raise UnsafeInput("activity_monitor_health_unknown")
        return int(info.dwTime)

    def start(self):
        self._same_thread()
        self.close()
        self._fault = None
        if self._user is None or self._imm is None or self._kernel is None:
            self._fault = "activity_monitor_unavailable"
            return False
        try:
            # This is outside a hook callback. Seed keys already held at startup.
            # Seed side-specific modifier keys only. Windows reports both the
            # generic and side-specific state, but hook releases use the side
            # VK; retaining the generic alias would leave a phantom held key.
            self._down = {key for key in range(8, 256) if key not in (0x10, 0x11, 0x12)
                          if self._user.GetAsyncKeyState(key) & 0x8000}
            self._ignored_hotkeys.clear()
            self._checked_input_tick = self._last_input_tick()
            self._checked_serial = self._input_serial
            self._foreground = int(self._user.GetForegroundWindow() or 0)
            self._focus = None
            module = self._kernel.GetModuleHandleW(None)
            for hook, callback in ((WH_KEYBOARD_LL, self._keyboard_callback),
                                   (WH_MOUSE_LL, self._mouse_callback)):
                handle = self._user.SetWindowsHookExW(hook, callback, module, 0)
                if not handle:
                    raise UnsafeInput("activity_monitor_hook_registration_failed")
                self._handles.append(("input", handle))
            for event in (EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_FOCUS):
                handle = self._user.SetWinEventHook(event, event, None, self._event_callback, 0, 0,
                                                     WINEVENT_OUTOFCONTEXT)
                if not handle:
                    raise UnsafeInput("activity_monitor_event_registration_failed")
                self._handles.append(("event", handle))
            self._active = True
            return True
        except Exception as exc:
            self.close()
            self._fault = str(exc)
            return False

    def close(self):
        self._same_thread()
        if self._active:
            # Reusing this monitor must never make a snapshot taken before an
            # unobserved interval valid again, even if its text is identical.
            self._epoch += 1
        self._active = False
        for kind, handle in reversed(self._handles):
            try:
                if kind == "input":
                    self._user.UnhookWindowsHookEx(handle)
                else:
                    self._user.UnhookWinEvent(handle)
            except Exception:
                pass
        self._handles.clear()

    def _keyboard_hook(self, code, message, pointer):
        try:
            if self.active and code >= 0:
                data = ctypes.cast(pointer, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                self._input_serial += 1
                self._keyboard_event(int(message), int(data.vkCode))
        except Exception:
            self._fault = "activity_monitor_callback_failed"
        return self._user.CallNextHookEx(None, code, message, pointer)

    def _keyboard_event(self, message, key):
        down = message in (WM_KEYDOWN, WM_SYSKEYDOWN)
        up = message in (WM_KEYUP, WM_SYSKEYUP)
        if not down and not up:
            return
        if down:
            self._down.add(key)
        if key not in MODIFIER_KEYS:
            is_hotkey = (down and 0x70 <= key <= 0x7A and self._down & CTRL_KEYS and
                         self._down & ALT_KEYS and not self._down & SHIFT_META_KEYS)
            if is_hotkey:
                self._ignored_hotkeys.add(key)
            elif key not in self._ignored_hotkeys:
                self._epoch += 1
        if up:
            self._down.discard(key)
            self._ignored_hotkeys.discard(key)

    def _mouse_hook(self, code, message, pointer):
        try:
            if self.active and code >= 0:
                self._input_serial += 1  # Motion is a health signal, not an edit.
                if int(message) in MOUSE_ACTIONS:
                    self._epoch += 1
        except Exception:
            self._fault = "activity_monitor_callback_failed"
        return self._user.CallNextHookEx(None, code, message, pointer)

    def _window_event(self, _hook, event, hwnd, _object, _child, _thread, _time):
        try:
            if not self.active:
                return
            if event == EVENT_SYSTEM_FOREGROUND:
                hwnd = int(hwnd or 0)
                if hwnd != self._foreground:
                    self._foreground = hwnd
                    self._epoch += 1
            elif event == EVENT_OBJECT_FOCUS:
                focus = (int(hwnd or 0), int(_object), int(_child), int(_thread))
                if focus != self._focus:
                    self._focus = focus
                    self._epoch += 1
        except Exception:
            self._fault = "activity_monitor_callback_failed"

    def current_epoch(self):
        self._same_thread()
        if not self.active:
            raise UnsafeInput(self._fault or "activity_monitor_inactive")
        try:
            tick = self._last_input_tick()
            # GetLastInputInfo is only a hook-health cross-check. It never
            # substitutes for the event history used to detect edit-and-undo.
            if tick != self._checked_input_tick and self._input_serial == self._checked_serial:
                self._fault = "activity_monitor_lost"
                raise UnsafeInput(self._fault)
            self._checked_input_tick, self._checked_serial = tick, self._input_serial
            return self._epoch
        except Exception as exc:
            if self._fault is None:
                self._fault = str(exc)
            raise UnsafeInput(self._fault) from exc

    def composition_diagnostics(self, hwnd):
        """Read-only explanation of the same conservative composition guard.

        Unknown native values stay unknown. This never changes the input
        language, asks an IME to complete, or makes an unsupported profile safe.
        """
        result = {"active": self.active, "allow_profile": self.allow_english_non_ime,
                  "held_count": len(self._down), "hkl_hex": None, "is_ime": None,
                  "focus_hwnd": 0, "context_present": False, "composition_bytes": None,
                  "known_idle": False}
        if not self.active:
            return {**result, "reason": self._fault or "activity_monitor_inactive"}
        try:
            self.current_epoch()
            if not hwnd or not self._user.IsWindow(hwnd):
                return {**result, "reason": "invalid_window"}
            process = wintypes.DWORD()
            thread = int(self._user.GetWindowThreadProcessId(hwnd, ctypes.byref(process)))
            result.update(thread_id=thread, process_id=int(process.value))
            if not thread:
                return {**result, "reason": "target_thread_unknown"}
            layout = int(self._user.GetKeyboardLayout(thread) or 0)
            result.update(hkl_hex=hex(layout), is_ime=bool(self._imm.ImmIsIME(layout)) if layout else None)
            # Keep collecting read-only evidence even if a policy decision is
            # already certain (e.g. ImmIsIME=True on an English HKL). This lets
            # compatibility reports distinguish layout policy from missing IMM
            # context, without relaxing either decision.
            native_reason = None
            info = GUITHREADINFO()
            info.cbSize = ctypes.sizeof(info)
            if not self._user.GetGUIThreadInfo(thread, ctypes.byref(info)) or not info.hwndFocus:
                native_reason = "focused_window_unknown"
            else:
                focus_root = int(self._user.GetAncestor(info.hwndFocus, GA_ROOT) or 0)
                target_root = int(self._user.GetAncestor(hwnd, GA_ROOT) or 0)
                result.update(focus_hwnd=int(info.hwndFocus), focus_root=focus_root, target_root=target_root)
                if not focus_root or not target_root or focus_root != target_root:
                    native_reason = "focus_root_mismatch"
                context = self._imm.ImmGetContext(info.hwndFocus)
                result["context_present"] = bool(context)
                if not context:
                    native_reason = native_reason or "composition_context_unknown"
                else:
                    try:
                        length = int(self._imm.ImmGetCompositionStringW(context, GCS_COMPSTR, None, 0))
                        result["composition_bytes"] = length if length >= 0 else None
                        if length != 0:
                            native_reason = native_reason or (
                                "composition_active" if length > 0 else "composition_length_unknown")
                    finally:
                        self._imm.ImmReleaseContext(info.hwndFocus, context)
            if not self.allow_english_non_ime:
                reason = "english_non_ime_profile_not_enabled"
            elif self._down:
                reason = "keys_still_held"
            elif not layout:
                reason = "layout_unknown"
            elif (layout & 0x3FF) != 0x09:
                reason = "non_english_layout"
            elif result["is_ime"]:
                reason = "ime_layout_not_supported"
            else:
                reason = native_reason or "known_empty"
            result.update(reason=reason, known_idle=reason == "known_empty")
            return result
        except Exception as exc:
            return {**result, "active": self.active, "reason": "native_query_failed:" + str(exc)}

    def composition_known_idle(self, hwnd):
        return self.composition_diagnostics(hwnd)["known_idle"]

    def composition_check_ready(self):
        """Whether UIA composition evidence may be checked, NOT proof of idle.

        The caller must independently prove a supported UIA composition pattern
        is empty, or use the conservative IMM guard. True alone is never write
        permission and does not inspect or finish an IME composition.
        """
        try:
            self._same_thread()
            self.current_epoch()
            return self.active and not self._down
        except Exception:
            return False
