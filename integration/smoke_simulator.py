"""Check the standalone player's chat UI offscreen. No capture or translation process."""
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "capture/src"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from chat_capture.simulator_app import SimulatorWindow


def main():
    app = QApplication.instance() or QApplication([])
    assert app.platformName() == "offscreen"
    run = ROOT / "integration/runs" / ("simulator-check-" + uuid4().hex[:12])
    run.mkdir(parents=True)
    checks = []
    player = SimulatorWindow()

    def lines():
        snapshot = player.renderer.snapshot(player.seconds)
        return [line["original_text"] for line in snapshot["visible_lines"]]

    try:
        player.resize(1360, 860)
        player.show()
        player.seek(25)
        player.activateWindow()
        editor = player.canvas.editor
        editor.setFocus()
        app.processEvents()
        assert editor.isVisible() and editor.hasFocus() and not editor.text()
        assert not hasattr(player, "composer") and not hasattr(player, "ocr")
        assert not any(module in sys.modules for module in
                       ("desktop_interaction", "chat_capture.simulator_ocr", "rapidocr", "onnxruntime"))
        checks.append("standalone player with blank local editor and no OCR or translation UI")

        snapshot = player.renderer.snapshot(player.seconds)
        x, y, width, height = snapshot["chat_rect"]
        scene_width, scene_height = snapshot["reference_size"]
        assert x + width < scene_width / 2 and y < scene_height / 2 < y + height
        assert lines()
        checks.append("timed chat is visible in the left center")

        before = lines()
        QTest.keyClicks(editor, "hello there")
        assert not player.playing and lines() == before
        QTest.keyClick(editor, Qt.Key.Key_Return)
        assert not editor.text() and lines()[-1] == "我: hello there"
        checks.append("Enter posts local text into chat and clears the editor")

        before = lines()
        app.sendEvent(editor, QInputMethodEvent("nihao", []))
        assert lines() == before
        final = QInputMethodEvent()
        final.setCommitString("你好")
        app.sendEvent(editor, final)
        assert editor.text() == "你好" and lines() == before
        QTest.keyClick(editor, Qt.Key.Key_Return)
        assert not editor.text() and lines()[-1] == "我: 你好"
        checks.append("IME preedit and committed text wait for manual local send")
        app.processEvents()
        assert player.grab().save(str(run / "preview.png"))
    finally:
        player.close()
        player.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

    report = dict(checks=checks, gui="Qt offscreen", screen_capture_used=False,
                  translation_service_used=False, os_foreground_tested=False)
    (run / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Passed {len(checks)} checks. {run}")


if __name__ == "__main__":
    main()
