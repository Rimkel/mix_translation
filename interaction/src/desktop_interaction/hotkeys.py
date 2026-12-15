"""RegisterHotKey delivery and release gate; no input injection."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import itertools
import time
from collections.abc import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QObject, QTimer, Signal

from .win32 import WM_HOTKEY, keys_released, parse_hotkey, user32, window_identity

_ids = itertools.count(0x5100)


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, owner: "GlobalHotkey") -> None:
        super().__init__()
        self.owner = owner

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == WM_HOTKEY and int(msg.wParam) == self.owner.hotkey_id:
            self.owner._pressed()
            return True, 0
        return False, 0


class GlobalHotkey(QObject):
    status = Signal(str)
    error = Signal(str)
    waiting = Signal(bool)

    def __init__(self, combo: str = "Ctrl+Alt+F8", parent=None) -> None:
        super().__init__(parent)
        self.spec = parse_hotkey(combo)
        self.hotkey_id = next(_ids)
        self._registered = False
        self._pending = False
        self._callback: Callable[[], None] | None = None
        self._filter = _HotkeyFilter(self)
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._check_release)
        self._deadline = 0.0
        self._origin = None
        self._stable_ticks = 0

    @property
    def pending(self) -> bool:
        return self._pending

    def activate(self, callback: Callable[[], None]) -> bool:
        self.close()
        app = QCoreApplication.instance()
        if user32 is None or app is None:
            self.error.emit("全局热键需要 Windows 和正在运行的 Qt 应用")
            return False
        if not user32.RegisterHotKey(None, self.hotkey_id, self.spec.modifiers,
                                    self.spec.virtual_key):
            self.error.emit(f"热键注册失败（可能已被占用）：{self.spec.text} / Windows {ctypes.get_last_error()}")
            return False
        self._callback = callback
        self._registered = True
        app.installNativeEventFilter(self._filter)
        self.status.emit(f"全局热键已注册：{self.spec.text}")
        return True

    def _pressed(self) -> None:
        if not self._registered or self._pending:
            return
        self._origin = window_identity()
        if self._origin is None:
            self.error.emit("无法确定前台窗口，忽略热键")
            return
        self._pending = True
        self._stable_ticks = 0
        self._deadline = time.monotonic() + 5.0
        self.waiting.emit(True)
        self.status.emit("等待热键及修饰键释放")
        self._timer.start()

    def _finish_wait(self) -> None:
        self._timer.stop()
        self._pending = False
        self.waiting.emit(False)

    def cancel_wait(self) -> None:
        """Revoke the current release gate without invoking its callback.

        Registration remains active so a later deliberate press can start again.
        A queued timer timeout after this call has no authority to trigger work.
        """
        if self._pending:
            self._finish_wait()
        self._origin = None
        self._stable_ticks = 0

    def _check_release(self) -> None:
        if not self._pending:
            return
        if time.monotonic() >= self._deadline:
            self._finish_wait()
            self.error.emit("热键释放超时，本次操作已取消")
            return
        if window_identity() != self._origin:
            self._finish_wait()
            self.error.emit("等待热键释放时前台窗口改变，本次操作已取消")
            return
        if not keys_released(self.spec.virtual_key):
            self._stable_ticks = 0
            return
        self._stable_ticks += 1
        if self._stable_ticks < 2:
            return
        self._finish_wait()
        if self._callback is not None:
            self._callback()

    def close(self) -> None:
        self.cancel_wait()
        self._timer.stop()
        self._pending = False
        self._callback = None
        if self._registered:
            app = QCoreApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self._filter)
            if user32 is not None:
                user32.UnregisterHotKey(None, self.hotkey_id)
            self._registered = False
