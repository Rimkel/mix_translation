"""Desktop actions only. IME editing shortcuts belong to TSF."""
import ctypes as ct
from ctypes import wintypes as wt

from PySide6.QtCore import QAbstractNativeEventFilter, QTimer

from interaction.ime.pime.mix_control import chord

GLOBAL = ("session", "reselect", "hide")


def native_code(value):
    parts = chord(value).split("+")
    flags = 0x4000 | 2 | int("Alt" in parts) | (4 if "Shift" in parts else 0)
    key = parts[-1]
    return flags, ord(key) if len(key) == 1 else 111 + int(key[1:])


class Shortcuts(QAbstractNativeEventFilter):
    def __init__(self, callback, user=None):
        super().__init__()
        self.user = user or ct.windll.user32
        self.callback = callback
        self.bindings = {}
        self.actions = {}

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b"windows_dispatcher_MSG", b"windows_generic_MSG"):
            msg = wt.MSG.from_address(int(message))
            if msg.message == 0x312 and msg.wParam in self.actions:
                action = self.actions[msg.wParam]
                QTimer.singleShot(0, lambda: self.callback(action))
                return True, 0
        return False, 0

    def change(self, keys, commit=lambda: None):
        # Reserve only additional chords. Existing registrations (including
        # swaps) remain live until every reservation and the disk write succeed.
        wanted = {keys[k]: k for k in GLOBAL if keys[k]}
        extra = {}
        try:
            for key in wanted.keys() - self.bindings.keys():
                ident = next(i for i in range(0x5100, 0x5200)
                             if i not in self.actions and i not in extra.values())
                if not self.user.RegisterHotKey(None, ident, *native_code(key)):
                    raise ValueError(f"{key} 已被占用，请更换组合或禁用此全局键")
                extra[key] = ident
            commit()
        except Exception:
            for ident in extra.values():
                self.user.UnregisterHotKey(None, ident)
            raise
        for key in self.bindings.keys() - wanted.keys():
            self.user.UnregisterHotKey(None, self.bindings.pop(key))
        self.bindings.update(extra)
        self.actions = {self.bindings[k]: action for k, action in wanted.items()}

    def close(self):
        self.change(dict.fromkeys(GLOBAL, ""))
