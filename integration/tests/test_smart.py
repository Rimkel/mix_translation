"""Offscreen manager integration with real child pipes and no desktop pixels."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from integration import smart


REGION = {"config_version": "1", "coordinate_space": "output_pixels", "backend": "dxcam",
          "left": 0, "top": 0, "width": 100, "height": 100, "output_width": 800, "output_height": 600,
          "device_idx": 0, "output_idx": 0, "created_at": "2026-12-16T01:00:00+08:00",
          "target_window": {"hwnd": 123, "pid": 456}}
SERVICE = {"url": "http://127.0.0.1:12345", "instance_id": "instance"}
SETTINGS = {"self_authors": "我,Nick", "ocr_languages": "base,ko", "opacity": 85}


class SmartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise unittest.SkipTest("Use QT_QPA_PLATFORM=offscreen")

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.root = Path(folder)
        (self.root / "capture").mkdir()
        self.selection = self.root / "selection"
        self.confirm()
        src = smart.ROOT / "capture/src"
        # The selector stub waits for a test action. The OCR stub uses the
        # real control/visibility classes with fake, always-identical frames.
        (self.root / "capture/run.py").write_text(
            "import os, sys, time\nfrom pathlib import Path\n"
            "assert 'DEEPSEEK_API_KEY' not in os.environ\n"
            "assert 'Nick' not in str(sys.argv)\n"
            f"sys.path.insert(0, {str(src)!r})\n"
            f"selection = Path({str(self.selection)!r})\n"
            "assert '--managed' in sys.argv\n"
            "if sys.argv[1] == 'select-region':\n"
            "    from chat_capture.managed import watch_picker\n"
            "    watch_picker()\n"
            "    while not selection.exists(): time.sleep(.01)\n"
            "    sys.stdout.write(selection.read_text())\n"
            "    raise SystemExit(0)\n"
            "assert sys.argv[1] == 'live'\n"
            "assert 'base,ko' in sys.argv and 'balanced' in sys.argv\n"
            "from chat_capture.live import GracefulStop\n"
            "from chat_capture.managed import LiveControl\n"
            "from chat_capture.visibility import VisibleCapture, Window\n"
            "stop = GracefulStop()\ncontrol = LiveControl(stop)\n"
            "region = control.connect()\n"
            "class Source:\n"
            "    def window_snapshot(self):\n"
            "        if selection.with_name('covered').exists(): return []\n"
            "        return [Window(123,456,(0,0,800,600))]\n"
            "    def grab(self, *args, **kwargs): return []\n"
            "guard = VisibleCapture(Source(), region, {})\n"
            "while not stop.requested:\n    control.grab(guard)\n    time.sleep(.02)\n", encoding="utf8")
        self.enterContext(patch.object(smart, "ROOT", self.root))
        self.enterContext(patch.dict(os.environ, DEEPSEEK_API_KEY="must-not-leak"))
        self.python = self.enterContext(patch.object(smart, "python_for", return_value=sys.executable))
        self.target = self.enterContext(patch.object(smart, "_target_alive", return_value=True))
        self.enterContext(patch("desktop_interaction.feed_window.CaptureExclusion.regions", return_value=[]))
        self.enterContext(patch("desktop_interaction.feed_window.TranslationFeedClient.poll"))
        self.ensure = Mock(return_value=dict(SERVICE))
        self.session = smart.SmartSession(self.ensure, lambda: SETTINGS)
        self.addCleanup(self.cleanup_session)

    def cleanup_session(self):
        self.session.close()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def confirm(self):
        self.selection.write_text(json.dumps(REGION))

    def await_result(self, ready):
        deadline = time.monotonic() + 5
        while not ready() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertTrue(ready(), self.session.snapshot())

    def await_state(self, state):
        self.await_result(lambda: self.session.snapshot()["state"] == state)
        return self.session.snapshot()

    def start(self):
        self.session.toggle()
        self.await_state("consent")
        self.python.assert_not_called()
        dialog = self.session._dialog
        self.assertIn("DeepSeek", dialog.informativeText())
        next(button for button in dialog.buttons() if "继续" in button.text()).click()

    def test_consent_and_cancel_do_not_start_java_or_ocr(self):
        self.assertFalse(self.session.snapshot()["active"])
        self.session.toggle()
        self.session._dialog.reject()
        self.await_state("off")
        self.python.assert_not_called()
        self.selection.write_text("")
        self.start()
        self.await_state("off")
        self.ensure.assert_not_called()
        self.assertIsNone(self.session._control)

    def test_capture_hide_cover_cancel_replace_and_stop(self):
        self.start()
        first = self.await_state("capturing")
        self.assertTrue(first["active"])
        self.assertFalse(first["paused"])
        self.assertEqual((first["hwnd"], first["pid"]), (123, 456))
        self.assertEqual(first["instance_id"], "instance")
        self.assertTrue(first["session_id"].startswith("smart-"))
        feed = self.session._window.feed
        control = self.session._control
        self.assertEqual(feed.session_id, first["session_id"])
        self.session.toggle_hidden()
        self.assertIn("采集中 · 悬浮窗已隐藏", self.session.snapshot()["message"])
        self.session._window._poll()
        self.assertFalse(self.session._window.isVisible())
        self.assertFalse(control.stop.is_set())
        self.session.restore()
        self.assertTrue(self.session._window.overlay.isVisible())
        covered = self.root / "covered"
        covered.touch()
        self.assertTrue(self.await_state("blocked")["paused"])
        covered.unlink()
        self.assertEqual(self.await_state("capturing")["session_id"], first["session_id"])
        self.selection.unlink()
        self.session.reselect()
        self.await_result(lambda: self.session._picker is not None)
        self.assertEqual(control.status, "paused")
        self.assertTrue(self.session.snapshot()["paused"])
        self.selection.write_text("")
        self.assertEqual(self.await_state("capturing")["session_id"], first["session_id"])
        self.assertIs(control, self.session._control)
        self.assertIs(feed, self.session._window.feed)
        self.confirm()
        self.session.reselect()
        second = self.await_state("capturing")
        self.assertNotEqual(first["session_id"], second["session_id"])
        self.assertTrue(feed._closed)
        self.assertTrue(control.stop.is_set())
        latest = self.session._control
        self.session._window.exit_button.click()
        self.assertTrue(latest.stop.is_set())
        self.assertFalse(self.await_state("off")["active"])
        self.assertIsNone(self.session.snapshot()["session_id"])
        self.assertIsNone(self.session._window)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["capture", "selection"])

    def test_stop_while_selecting_or_waiting_ignores_late_confirmation(self):
        self.selection.unlink()
        self.start()
        self.await_result(lambda: self.session._picker is not None)
        self.session.toggle()
        self.confirm()
        self.await_state("off")
        self.ensure.assert_not_called()
        self.ensure.return_value = None
        self.session.toggle()
        self.await_state("preparing")
        self.session.stop()
        self.ensure.return_value = SERVICE
        self.session._tick()
        self.assertIsNone(self.session._control)
        self.assertFalse(self.session.snapshot()["active"])

    def test_invalid_window_and_service_change_revoke_the_old_session(self):
        self.start()
        first = self.await_state("capturing")
        control = self.session._control
        self.target.return_value = False
        invalid = self.await_state("invalid")
        self.assertTrue(control.stop.is_set())
        self.assertIn("重新框选", invalid["message"])
        self.assertTrue(invalid["paused"])
        self.target.return_value = True
        self.session.reselect()
        self.assertNotEqual(self.await_state("capturing")["session_id"], first["session_id"])
        self.ensure.return_value = dict(SERVICE, instance_id="new")
        self.assertFalse(self.await_state("failed")["active"])
        self.assertIsNone(self.session._window)

    def test_no_component_or_failed_model_has_no_fallback_capture(self):
        self.python.side_effect = RuntimeError("not installed")
        self.start()
        self.assertIn("未安装", self.await_state("failed")["message"])
        self.ensure.assert_not_called()
        self.python.side_effect = None
        self.ensure.side_effect = RuntimeError("模型未配置")
        self.session.toggle()
        self.assertIn("模型未配置", self.await_state("failed")["message"])
        self.assertIsNone(self.session._control)
