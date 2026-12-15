"""Show a local diagnostic host using a saved ROI, without OCR or API calls."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from desktop_interaction.app import TestHost, parser
from desktop_interaction.protocol import new_event


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--region", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--duration", type=int, default=90)
    settings = cli.parse_args()
    settings.output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    args = parser().parse_args([
        "--capture-region-file", str(settings.region),
        "--backend-url", "http://127.0.0.1:1/events", "--network-timeout", "0.2",
        "--session", "overlay-diagnostic", "--jsonl", str(settings.output / "events.jsonl"),
    ])
    host = TestHost(args)
    host.setWindowTitle("悬浮窗显示诊断 · 未启动采集和翻译 API")
    host.translation_hotkey.close()
    host.restore_hotkey.close()
    host.shortcut_label.setText("显示诊断：快捷键已关闭，不读取游戏、不调用翻译 API")
    host.controller.receive(new_event("chat.translated", "overlay-diagnostic", None, {
        "source_message_id": "diagnostic-message", "source_revision": 1,
        "translated_text": "这是悬浮窗显示诊断，看到这条文字表示窗口已显示。",
        "target_language": "zh-CN", "detected_source_language": "zh-CN", "status": "ready",
    }))
    host.show()

    def save():
        state = host.trace_snapshot()
        state["screens"] = [{"name": screen.name(), "ratio": screen.devicePixelRatio(),
                              "geometry": [screen.geometry().x(), screen.geometry().y(),
                                           screen.geometry().width(), screen.geometry().height()]}
                             for screen in app.screens()]
        state["status"] = host.log.toPlainText()
        (settings.output / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    timer = QTimer()
    timer.timeout.connect(save)
    timer.start(500)
    QTimer.singleShot(settings.duration * 1000, host.close)
    result = app.exec()
    save()
    return result


if __name__ == "__main__":
    raise SystemExit(main())
