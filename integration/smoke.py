"""Cross-process test: capture CLI -> Java HTTP -> real desktop transport/widgets.

Qt runs offscreen. Only the OS foreground check is bypassed in this test; no
external window, keyboard injection, real game, or paid API is exercised.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "interaction/src")]
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
from desktop_interaction.core import Controller, State
from desktop_interaction.http_backend import HttpBackendClient
from desktop_interaction.overlay import TranslationOverlay
from desktop_interaction.qt_adapter import DraftEditor, HostInputAdapter
from desktop_interaction.translation_feed import TranslationFeedClient
from integration.capture_bridge import run_bridge
from integration.service import JavaService, NO_WINDOW, python_for


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def wait_until(app, predicate, tick, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        tick()
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError("Integration condition did not complete before the deadline")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--real-ocr", action="store_true")
    p.add_argument("--ocr-mode", choices=("balanced", "full"), default="balanced")
    args = p.parse_args(argv)
    run_dir = ROOT / "integration/runs" / (datetime.now().strftime("smoke-%Y%m%d-%H%M%S-") + uuid4().hex[:8])
    run_dir.mkdir(parents=True)
    session = "smoke-" + uuid4().hex[:10]
    report = {"passed": False, "source": "real-ocr" if args.real_ocr else "fixture-boxes",
              "model": "java-mock", "ui": "Qt-offscreen", "native_game_tested": False, "checks": []}
    app = QApplication.instance() or QApplication([])
    backend = feed = host = overlay = None
    try:
        capture_python = python_for("capture")
        if args.real_ocr:
            report["ocr_mode"] = args.ocr_mode
            subprocess.run([str(capture_python), str(ROOT / "integration/create_ocr_fixture.py"),
                            str(run_dir / "pixels")], check=True, creationflags=NO_WINDOW)
            capture_args = [str(ROOT / "capture/run.py"), "replay", str(run_dir / "pixels/manifest.json"),
                            "--session-id", session, "--ocr-mode", args.ocr_mode]
        else:
            capture_args = [str(ROOT / "capture/run.py"), "fixture", str(ROOT / "integration/fixtures/demo-boxes.jsonl"),
                            "--session-id", session]
        with JavaService(run_dir) as service, patch("desktop_interaction.qt_adapter.IS_WINDOWS", False):
            counts = run_bridge(backend_url=service.url + "/events", session_id=session,
                                journal=run_dir / "observed.jsonl", response_journal=run_dir / "translated.jsonl",
                                capture_python=capture_python, capture_args=capture_args, timeout=10, batch_size=3)
            observed = [json.loads(line) for line in (run_dir / "observed.jsonl").read_text(encoding="utf-8").splitlines()]
            check(len(observed) == 2, "Two distinct captured messages were expected")
            check(all(e["payload"]["source"] == ("ocr" if args.real_ocr else "fixture") for e in observed), "Capture source label changed")
            report["capture"] = counts
            report["checks"].append("capture CLI -> durable journal -> Java HTTP")

            host = QWidget()
            editor = DraftEditor()
            layout = QVBoxLayout(host)
            layout.addWidget(editor)
            overlay = TranslationOverlay()
            display, emitted, notices, sends = [], [], [], []
            backend = HttpBackendClient(service.url + "/events", timeout=5, notify=notices.append)

            def emit(event):
                emitted.append(event)
                if event["type"] == "draft.result":
                    backend.publish(event)

            def show_chat(event):
                display.append(event)
                overlay.chat(event)

            controller = Controller(HostInputAdapter(editor, host), backend, session_id=session,
                                    emit=emit, display_chat=show_chat, notify=notices.append, timeout=8)
            feed = TranslationFeedClient(service.url + "/translations", session, controller.receive,
                                         timeout=5, interval=.05, notify=notices.append)
            host.show()
            host.activateWindow()
            editor.setFocus()
            app.processEvents()
            editor.send_attempted.connect(sends.append)
            editor.setPlainText("吃完饭再一起玩。")
            wait_until(app, lambda: len(display) == 2, feed.poll)
            check(all(e["payload"]["status"] == "ready" for e in display), "The real OCR text must translate via the fixed Java dictionary")
            check(overlay.messages.count() == 2, "Overlay did not receive both translations")
            check(editor.toPlainText() == "吃完饭再一起玩。", "Chat feed modified the draft")
            report["checks"].append("Java feed -> Python client -> overlay, display only")

            # An uncertain POST may be replayed with identical event IDs.
            run_bridge(backend_url=service.url + "/events", session_id=session,
                       journal=run_dir / "retry-journal.jsonl", input_path=run_dir / "observed.jsonl", timeout=5,
                       batch_size=3)
            replay = feed._get(feed.cursor, feed.instance_id)[1]
            check(replay["events"] == [], "Idempotent retry published duplicate display events")
            report["checks"].append("same event retry preserves exactly one display result")

            request = controller.request()
            check(request is not None, "Focused editor could not be read")
            wait_until(app, lambda: controller.pending.terminal, controller.tick)
            proposal = controller.pending.proposal
            check(proposal["payload"]["status"] == "ready", "Java did not produce a ready contextual draft")
            check(proposal["payload"]["target"]["message_id"] == observed[0]["payload"]["message_id"], "Reply target was not the dinner message")
            check(editor.toPlainText() == "Let's play together after you finish eating.", "Protected draft replacement failed")
            check(emitted[-1]["payload"]["outcome"] == "applied", "Application outcome was not reported")
            wait_until(app, lambda: "HTTP result delivered" in notices, backend.poll)
            check(controller.restore(), "Original draft could not be safely restored")
            check(editor.toPlainText() == "吃完饭再一起玩。", "Restore did not preserve original text")
            report["checks"].append("draft request -> Java contextual selection -> guarded Qt replacement -> result ack -> restore")

            editor.setPlainText("好")
            controller.request()
            wait_until(app, lambda: controller.state == State.SELECTION, controller.tick)
            check(editor.toPlainText() == "好", "Ambiguous response modified the editor")
            check(len(controller.pending.proposal["payload"]["candidates"]) == 2, "Expected two candidates")
            controller.request({"message_id": observed[1]["payload"]["message_id"], "language": "ja"})
            wait_until(app, lambda: controller.pending.terminal, controller.tick)
            check(editor.toPlainText() == "わかった。", "Explicit Japanese selection failed")
            report["checks"].append("ambiguous reply -> no replacement -> explicit target -> Japanese draft")

            editor.setPlainText("吃完饭再一起玩。")
            controller.request()
            editor.setPlainText("用户继续输入的新内容")
            wait_until(app, lambda: controller.pending.terminal, controller.tick)
            deadline = time.monotonic() + .3
            while time.monotonic() < deadline:
                controller.tick()
                app.processEvents()
                time.sleep(.005)
            check(editor.toPlainText() == "用户继续输入的新内容", "Late proposal overwrote a changed draft")
            check(emitted[-1]["payload"]["outcome"] == "cancelled", "Changed draft was not cancelled")
            check(sends == [], "Integration must never send the chat")
            report["checks"].append("late response cannot overwrite user edits; no send events")
            report["passed"] = True
    except Exception as exc:
        report["error"] = str(exc)
    finally:
        if feed:
            feed.close(wait=True)
        if backend:
            backend.close(wait=True)
        if overlay:
            overlay.close()
        if host:
            host.close()
        app.processEvents()
        (run_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "checks": len(report["checks"]),
                      "report": str(run_dir / "report.json"), "error": report.get("error")}, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
