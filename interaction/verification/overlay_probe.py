"""Run on the real Windows desktop; probe only this process's overlay.

No injected input and no activation of other apps. Writes a JSON evidence file.
The native hit-test is useful evidence, not a claim of all-game compatibility.
"""
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import platform
import sys
from datetime import datetime, timezone

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from desktop_interaction.overlay import TranslationOverlay
from desktop_interaction.win32 import foreground_window, user32


def main():
    if user32 is None:
        raise SystemExit("Windows required")
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("native-overlay.json")
    app = QApplication([])
    overlay = TranslationOverlay()
    rect = app.primaryScreen().availableGeometry()
    overlay.move(rect.right() - overlay.width() - 20, rect.top() + 30)
    overlay.messages.addItem("Native overlay probe · 此窗口不会读取或写入其他程序")
    get_style = user32.GetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p) == 8 else user32.GetWindowLongW
    get_style.argtypes = [wintypes.HWND, ctypes.c_int]
    get_style.restype = ctypes.c_ssize_t
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    before = foreground_window()
    evidence = {"created_at": datetime.now(timezone.utc).isoformat(), "platform": platform.platform(),
                "python": platform.python_version(), "foreground_before": before}

    def probe():
        hwnd = int(overlay.winId())
        style = get_style(hwnd, -20)
        center = overlay.frameGeometry().center()
        hit = int(user32.WindowFromPoint(wintypes.POINT(center.x(), center.y())) or 0)
        evidence.update({"overlay_hwnd": hwnd, "default_extended_style": hex(style),
                         "layered": bool(style & 0x80000), "transparent_input": bool(style & 0x20),
                         "no_activate": bool(style & 0x8000000),
                         "foreground_after_show": foreground_window(),
                         "window_at_overlay_center": hit, "hit_test_passes_through": hit != hwnd})
        overlay.interaction_mode(True)
        QTimer.singleShot(200, interactive)

    def interactive():
        style = get_style(int(overlay.winId()), -20)
        evidence.update({"interactive_extended_style": hex(style),
                         "interactive_accepts_input": not bool(style & 0x20)})
        evidence["passed"] = all((evidence["layered"], evidence["transparent_input"],
                                  evidence["no_activate"], evidence["hit_test_passes_through"],
                                  evidence["foreground_after_show"] == before,
                                  evidence["interactive_accepts_input"]))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        overlay.close()
        app.exit(0 if evidence["passed"] else 1)

    overlay.show()
    QTimer.singleShot(300, probe)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
