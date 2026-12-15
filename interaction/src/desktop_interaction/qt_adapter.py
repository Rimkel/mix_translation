"""Verified in-process adapter for an explicitly bound Qt draft editor."""
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from .core import Snapshot, UnsafeInput, single_line
from .win32 import IS_WINDOWS, foreground_window, window_identity


class DraftEditor(QPlainTextEdit):
    send_attempted = Signal(str)
    warning = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.composing = False
        self.setAccessibleName("受控聊天草稿输入框")
        self.setPlaceholderText("在这里输入中文草稿，再按 Ctrl+Alt+F8。Enter 会在本地模拟发送，自动路径绝不会按 Enter。")

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            if self.composing:
                super().keyPressEvent(event)
                return
            self.send_attempted.emit(self.toPlainText())
            self.clear()
            return
        super().keyPressEvent(event)

    def insertFromMimeData(self, source):
        if not single_line(source.text()):
            self.warning.emit("已拦截多行粘贴；请检查内容后逐行处理")
            return
        super().insertFromMimeData(source)


class HostInputAdapter:
    """No clipboard capture, simulated keys, or foreground app discovery.

    This adapter is bound to one trusted DraftEditor instance, never arbitrary
    Qt widgets or another process. The GUI thread performs compare+write without
    yielding, making its test-host critical section deterministic.
    """
    def __init__(self, editor: DraftEditor, host):
        from PySide6.QtCore import QObject

        class ActivityFilter(QObject):
            def eventFilter(inner, watched, event):
                if watched is editor:
                    if event.type() in (QEvent.Type.FocusOut, QEvent.Type.InputMethod,
                                        QEvent.Type.MouseButtonPress):
                        self.activity += 1
                    elif event.type() == QEvent.Type.KeyPress:
                        # RegisterHotKey usually consumes this; exclude it if Qt also sees it.
                        modifier_only = event.key() in (Qt.Key.Key_Control, Qt.Key.Key_Alt,
                                                       Qt.Key.Key_Shift, Qt.Key.Key_Meta, Qt.Key.Key_AltGr)
                        if not modifier_only and not (Qt.Key.Key_F1 <= event.key() <= Qt.Key.Key_F11 and
                                event.modifiers() & Qt.KeyboardModifier.ControlModifier and
                                event.modifiers() & Qt.KeyboardModifier.AltModifier):
                            self.activity += 1
                if watched is host and event.type() == QEvent.Type.WindowDeactivate:
                    self.activity += 1
                return False

        self.editor, self.host = editor, host
        self.activity = 0
        self._filter = ActivityFilter(editor)
        editor.installEventFilter(self._filter)
        host.installEventFilter(self._filter)
        editor.textChanged.connect(self._changed)

    def _changed(self):
        self.activity += 1

    def read(self):
        if QApplication.activeWindow() is not self.host or not self.editor.hasFocus():
            raise UnsafeInput("configured_host_input_not_focused")
        if self.editor.composing:
            raise UnsafeInput("ime_composition_active")
        hwnd = int(self.host.winId())
        if IS_WINDOWS and foreground_window() != hwnd:
            raise UnsafeInput("foreground_window_changed")
        identity = window_identity(hwnd) if IS_WINDOWS else hwnd
        if identity is None:
            raise UnsafeInput("window_identity_unavailable")
        return Snapshot(self.editor.toPlainText(), str(identity), str(id(self.editor)), self.activity)

    def replace(self, expected, text):
        if not single_line(text):
            raise UnsafeInput("multiline_write_blocked")
        if self.read() != expected:
            raise UnsafeInput("atomic_compare_failed")
        self.editor.setPlainText(text)
        cursor = self.editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.editor.setTextCursor(cursor)
        return self.read()

    def copy(self, text):
        # An explicit user action changes the clipboard; no automatic clipboard
        # mutation, backup, or restoration is needed by this adapter.
        clipboard = QApplication.clipboard()
        clipboard.setText(text)
        if clipboard.text() != text or (IS_WINDOWS and not clipboard.ownsClipboard()):
            raise UnsafeInput("clipboard_write_not_verified")
