"""Read-only feed UI and geometry tests. No native input or screen access."""
from contextlib import redirect_stderr
from io import StringIO
import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QRect, QSize
from PySide6.QtWidgets import QApplication

from desktop_interaction.feed_window import FeedWindow, _placement, main
from desktop_interaction.protocol import new_event


URL = "http://127.0.0.1:8765/translations"


class FeedWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise unittest.SkipTest("Run feed widget tests under QT_QPA_PLATFORM=offscreen")

    def dispose(self, window):
        # Both top-level windows can have outstanding offscreen focus changes
        # after interaction_mode recreates the native window. Flush them while
        # both wrappers still exist, then delete only this test's two widgets.
        window.close()
        self.app.processEvents()
        for widget in (window.overlay, window):
            widget.deleteLater()
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def viewer(self, regions=()):
        excluded = patch("desktop_interaction.feed_window.CaptureExclusion.regions",
                         return_value=list(regions))
        self.regions = excluded.start()
        self.addCleanup(excluded.stop)
        window = FeedWindow("test", URL)
        self.addCleanup(self.dispose, window)
        return window

    def test_cli_rejects_missing_capture_file_before_showing_either_window(self):
        stderr = StringIO()
        with redirect_stderr(stderr):
            self.assertEqual(main(["--session", "test", "--translations-url", URL,
                                   "--capture-region-file", "no-such-capture-file.json"]), 2)
        self.assertIn("重新框选", stderr.getvalue())

    def test_ime_handshake_display_is_distinct_from_feed_status(self):
        for state, text in (("ready", "已连接"), ("outdated", "需更新"), ("unavailable", "未连接")):
            with self.subTest(state=state), patch.dict(os.environ, MIX_IME_STATUS=state):
                window = self.viewer()
                self.assertIn(text, window.ime_status.text())
                self.assertIn("公屏译文", window.status.text())

    def test_screen_fully_occupied_fails_without_starting_feed(self):
        with patch("desktop_interaction.feed_window.TranslationFeedClient") as client:
            with self.assertRaisesRegex(ValueError, "空间"):
                self.viewer([screen.geometry() for screen in self.app.screens()])
            client.assert_not_called()

    def test_rejects_remote_credentials_and_unrelated_routes(self):
        for invalid in ("https://example.invalid/translations", "http://user@127.0.0.1:123/translations",
                        "http://127.0.0.1:65536/translations", "http://127.0.0.1:123/events"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                FeedWindow("test", invalid)

    def test_placement_uses_second_monitor_and_minimum_size_when_necessary(self):
        areas = [QRect(0, 0, 1920, 1080), QRect(-340, -40, 340, 404)]
        control, overlay = _placement(areas, [areas[0]], QSize(340, 84), QSize(380, 340), QSize(340, 320))
        self.assertTrue(areas[1].contains(control))
        self.assertTrue(areas[1].contains(overlay))
        self.assertFalse(control.intersects(overlay))

    def test_user_restores_after_overlap_and_exit_closes_feed_and_overlay(self):
        area = self.app.primaryScreen().availableGeometry()
        blocked = QRect(area.topRight().x() - 99, area.top(), 100, 100)
        window = self.viewer([blocked])
        with patch.object(window.feed, "poll"):
            window.start()
            self.app.processEvents()
            self.assertTrue(window.isVisible())
            self.assertTrue(window.overlay.isVisible())
            self.assertFalse(window.frameGeometry().intersects(blocked))
            self.assertFalse(window.overlay.frameGeometry().intersects(blocked))
            self.assertFalse(window.overlay.frameGeometry().intersects(window.frameGeometry()))
            window.interactive.click()
            self.assertTrue(window.overlay.is_interactive)
            window.overlay.move(blocked.topLeft())
            self.assertFalse(window.overlay.isVisible())
            window._poll()
            self.assertIn("恢复悬浮窗", window.status.text())
            window.restore.click()
            self.assertTrue(window.overlay.isVisible())
            self.assertFalse(window.overlay.frameGeometry().intersects(blocked))
            window.overlay.move(window.frameGeometry().topLeft())
            self.assertFalse(window.overlay.isVisible())
            window.restore.click()
            self.assertTrue(window.overlay.isVisible())
            window.exit_button.click()
            self.assertFalse(window.isVisible())
            self.assertFalse(window.overlay.isVisible())
            self.assertFalse(window.timer.isActive())
            self.assertTrue(window.feed._closed)

    def test_display_change_that_removes_safe_space_stops_viewer(self):
        window = self.viewer()
        messages = []
        window.failed.connect(messages.append)
        window.start()
        self.regions.return_value = [screen.geometry() for screen in self.app.screens()]
        window._poll()
        self.assertFalse(window.isVisible())
        self.assertFalse(window.overlay.isVisible())
        self.assertTrue(window.feed._closed)
        self.assertIn("缩小", messages[0])

    def test_control_window_cannot_be_moved_into_capture(self):
        blocked = QRect(self.app.primaryScreen().availableGeometry().topLeft(), QSize(100, 100))
        window = self.viewer([blocked])
        window.start()
        window.move(blocked.topLeft())
        self.assertFalse(window.isVisible())
        self.assertFalse(window.overlay.isVisible())
        self.assertTrue(window.feed._closed)

    def test_feed_recovers_connection_status_without_waiting_for_new_messages(self):
        window = self.viewer()
        window.start()
        with patch.object(window.feed, "poll"):
            window.feed.instance_id = "known"
            window.feed.notify("公屏通信暂不可用：http_network_error；将自动重连")
            window._poll()
            self.assertIn("重连", window.status.text())
            window.feed.notify("公屏通信已恢复")
            window._poll()
            self.assertIn("已连接", window.status.text())

    def test_only_received_chat_is_displayed_and_connection_is_visible(self):
        window = self.viewer()
        chat = new_event("chat.translated", "test", None, {
            "source_message_id": "one", "source_revision": 1, "translated_text": "一起吃饭",
            "detected_source_language": "en", "target_language": "zh-CN", "status": "ready",
        })
        data = {"cursor": 1, "instance_id": "one", "events": [chat]}
        with patch.object(window.feed, "_get", return_value=("events", data)):
            window.start()
            self.assertIn("正在连接", window.status.text())
            end = time.monotonic() + 3
            while not window.overlay.messages.count() and time.monotonic() < end:
                self.app.processEvents()
                time.sleep(.005)
            self.assertIn("已连接", window.status.text())
            self.assertEqual(window.overlay.messages.count(), 1)
            self.assertIn("一起吃饭", window.overlay.messages.item(0).text())
            self.assertFalse(hasattr(window, "editor"))
            window.close()

    def test_failure_with_no_detected_language_is_displayed(self):
        window = self.viewer()
        window.feed.callback(new_event("chat.translated", "test", None, {
            "source_message_id": "unknown", "source_revision": 1, "translated_text": None,
            "detected_source_language": None, "target_language": "zh-CN", "status": "failed",
            "error": {"code": "MODEL_ERROR", "message": "未知语言"},
        }))
        self.assertIn("未知语言", window.overlay.messages.item(0).text())
