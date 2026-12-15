"""Qt widgets plus real loopback feed; native hotkeys/desktop access are stubbed."""
import os
from pathlib import Path
from contextlib import contextmanager
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from desktop_interaction.app import TestHost as ChatHost, parser
from desktop_interaction.external_app import ExternalClient
from test_translation_feed import batch, chat, feed_server


@contextmanager
def local_directory():
    directory = Path(__file__).resolve().parents[1] / ".test-tmp" / uuid4().hex
    directory.mkdir(parents=True)
    try:
        yield directory
    finally:
        for child in directory.iterdir():
            child.unlink()
        directory.rmdir()


class NoNativeHotkey(QObject):
    status, error, waiting = Signal(str), Signal(str), Signal(bool)
    def __init__(self, combo, parent=None):
        super().__init__(parent)
    def activate(self, callback):
        pass
    def close(self):
        pass
    def cancel_wait(self):
        pass


class FeedHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise unittest.SkipTest("Requires offscreen Qt")

    def test_http_host_displays_feed_without_demo_or_draft_authority(self):
        with local_directory() as directory, feed_server(lambda q, n: (200, batch([chat()]))) as (_, url), \
                patch("desktop_interaction.app.GlobalHotkey", NoNativeHotkey):
            args = parser().parse_args(["--backend-url", url.replace("translations", "events"),
                "--translations-url", url, "--session", "feed-session", "--initial-draft", "用户新草稿",
                "--jsonl", str(Path(directory) / "out.jsonl")])
            host = ChatHost(args)
            host.timer.stop()
            try:
                host.show()
                self.app.processEvents()
                self.assertEqual(host.overlay.messages.count(), 0)
                self.assertFalse(host.mode.isEnabled())
                with patch.object(host.adapter, "replace", wraps=host.adapter.replace) as replace:
                    deadline = time.monotonic() + 3
                    while host.overlay.messages.count() == 0 and time.monotonic() < deadline:
                        host.tick()
                        time.sleep(.003)
                    self.assertEqual(host.overlay.messages.count(), 1)
                    self.assertEqual(host.editor.toPlainText(), "用户新草稿")
                    self.assertEqual(host.send_count, 0)
                    self.assertIsNone(host.controller.pending)
                    replace.assert_not_called()
            finally:
                host.close()
                host.overlay.deleteLater()
                host.deleteLater()
                self.app.processEvents()

    def test_external_overlay_feed_does_not_grant_unverified_input_access(self):
        with local_directory() as directory, feed_server(lambda q, n: (200, batch([chat()]))) as (_, url), \
                patch("desktop_interaction.external_app.GlobalHotkey", NoNativeHotkey), \
                patch("desktop_interaction.activity.WindowsActivityMonitor") as monitor, \
                patch("desktop_interaction.uia_adapter.NativeUiaProvider") as provider:
            args = Mock(target_hwnd=123, allow_exe=[], english_non_ime=False, trace=None,
                        backend_url=None, mode="fixed", translation="mock", delay=0,
                        session="feed-session", timeout=8, native_language="ja", token_env="ABSENT_FEED_TEST_TOKEN",
                        translations_url=url, network_timeout=1, capture_rect=[], capture_region_file=None,
                        jsonl=Path(directory) / "out.jsonl")
            client = ExternalClient(args)
            client.timer.stop()
            try:
                self.assertEqual(client.controller.native_language, "ja")
                deadline = time.monotonic() + 3
                while client.overlay.messages.count() == 0 and time.monotonic() < deadline:
                    client.tick()
                    time.sleep(.003)
                self.assertEqual(client.overlay.messages.count(), 1)
                self.assertIsNone(client.adapter.delegate)
                provider.return_value.bind_focused.assert_not_called()
                provider.return_value.set_value.assert_not_called()
            finally:
                client.close()
                client.overlay.deleteLater()
                client.deleteLater()
                self.app.processEvents()
