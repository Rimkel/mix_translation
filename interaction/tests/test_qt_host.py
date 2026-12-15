"""Qt's real widgets under its offscreen platform; no desktop control occurs.

The native foreground guard is deliberately disabled only in this fixture.
These checks complement, and do not claim to replace, Windows desktop tests.
"""
import os
import unittest
from unittest.mock import Mock, patch

# No native window can be created by this test process's QApplication.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QVBoxLayout, QWidget

from desktop_interaction.backend import MockBackend
from desktop_interaction.core import Controller, UnsafeInput
from desktop_interaction.overlay import TranslationOverlay
from desktop_interaction.qt_adapter import DraftEditor, HostInputAdapter


class QtHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise unittest.SkipTest("Requires a separate QT_QPA_PLATFORM=offscreen process")

    def setUp(self):
        self.guard = patch("desktop_interaction.qt_adapter.IS_WINDOWS", False)
        self.guard.start()
        self.host = QWidget()
        layout = QVBoxLayout(self.host)
        self.editor = DraftEditor()
        self.other = QPushButton("other control")
        layout.addWidget(self.editor)
        layout.addWidget(self.other)
        self.adapter = HostInputAdapter(self.editor, self.host)
        self.sends, self.warnings, self.events = [], [], []
        self.editor.send_attempted.connect(self.sends.append)
        self.editor.warning.connect(self.warnings.append)
        self.host.show()
        self.host.activateWindow()
        self.editor.setFocus()
        self.app.processEvents()
        self.editor.setPlainText("  大家好  ")
        self.assertIs(QApplication.activeWindow(), self.host)
        self.assertTrue(self.editor.hasFocus())

    def tearDown(self):
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()
        self.guard.stop()

    def test_real_editor_read_translate_verify_restore_never_sends(self):
        original = self.editor.toPlainText()
        controller = Controller(self.adapter, MockBackend(translated_text="Hello, everyone!"),
                                emit=self.events.append)
        request = controller.request()
        self.assertIsNotNone(request)
        self.assertEqual(request["payload"]["original_text"], original)
        controller.tick()
        self.assertEqual(self.editor.toPlainText(), "Hello, everyone!")
        self.assertEqual(self.events[-1]["payload"]["outcome"], "applied")
        self.assertTrue(controller.restore())
        self.assertEqual(self.editor.toPlainText(), original)
        self.assertEqual(self.sends, [])

    def test_atomic_compare_refuses_new_edits(self):
        snapshot = self.adapter.read()
        self.editor.insertPlainText("用户新输入")
        new_text = self.editor.toPlainText()
        with self.assertRaisesRegex(UnsafeInput, "atomic_compare_failed"):
            self.adapter.replace(snapshot, "must not overwrite")
        self.assertEqual(self.editor.toPlainText(), new_text)
        self.assertEqual(self.sends, [])

    def test_restore_hotkey_modifiers_do_not_invalidate_applied_snapshot(self):
        original = self.editor.toPlainText()
        controller = Controller(self.adapter, MockBackend(), emit=self.events.append)
        controller.request()
        controller.tick()
        activity = self.adapter.read().activity
        for key in (Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift,
                    Qt.Key.Key_Meta, Qt.Key.Key_AltGr):
            QTest.keyPress(self.editor, key)
            QTest.keyRelease(self.editor, key)
        modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        QTest.keyClick(self.editor, Qt.Key.Key_F9, modifiers)
        self.assertEqual(self.adapter.read().activity, activity)
        self.assertTrue(controller.restore())
        self.assertEqual(self.editor.toPlainText(), original)
        self.assertEqual(self.sends, [])

    def test_navigation_after_apply_still_blocks_restore_even_if_text_matches(self):
        controller = Controller(self.adapter, MockBackend(), emit=self.events.append)
        controller.request()
        controller.tick()
        translation = self.editor.toPlainText()
        activity = self.adapter.read().activity
        QTest.keyClick(self.editor, Qt.Key.Key_Left)
        self.assertEqual(self.editor.toPlainText(), translation)
        self.assertGreater(self.adapter.read().activity, activity)
        self.assertFalse(controller.restore())
        self.assertEqual(self.editor.toPlainText(), translation)
        self.assertEqual(self.sends, [])

    def test_focus_control_switch_and_return_invalidates_snapshot(self):
        snapshot = self.adapter.read()
        self.other.setFocus()
        self.app.processEvents()
        with self.assertRaisesRegex(UnsafeInput, "not_focused"):
            self.adapter.read()
        self.editor.setFocus()
        self.app.processEvents()
        restored_focus = self.adapter.read()
        self.assertEqual(restored_focus.text, snapshot.text)
        self.assertGreater(restored_focus.activity, snapshot.activity)
        with self.assertRaisesRegex(UnsafeInput, "atomic_compare_failed"):
            self.adapter.replace(snapshot, "must not overwrite")

    def test_ime_preedit_blocks_read_without_committing_or_sending(self):
        original = self.editor.toPlainText()
        event = QInputMethodEvent("ni", [])
        QApplication.sendEvent(self.editor, event)
        self.assertTrue(self.editor.composing)
        with self.assertRaisesRegex(UnsafeInput, "ime_composition_active"):
            self.adapter.read()
        self.assertEqual(self.editor.toPlainText(), original)
        self.assertEqual(self.sends, [])
        end = QInputMethodEvent()
        QApplication.sendEvent(self.editor, end)
        self.assertFalse(self.editor.composing)
        self.assertEqual(self.adapter.read().text, original)

    def test_ime_preedit_then_cancel_still_invalidates_request(self):
        controller = Controller(self.adapter, MockBackend(), emit=self.events.append)
        controller.request()
        QApplication.sendEvent(self.editor, QInputMethodEvent("ni", []))
        QApplication.sendEvent(self.editor, QInputMethodEvent())
        controller.tick()
        self.assertEqual(self.events[-1]["payload"]["outcome"], "cancelled")
        self.assertEqual(self.editor.toPlainText(), "  大家好  ")
        self.assertEqual(self.sends, [])

    def test_multiline_mime_paste_is_blocked_and_single_line_is_allowed(self):
        original = self.editor.toPlainText()
        for separator in ("\n", "\r\n", "\x85", "\u2028", "\u2029"):
            with self.subTest(separator=repr(separator)):
                source = QMimeData()
                source.setText("line1" + separator + "line2")
                self.editor.insertFromMimeData(source)
                self.assertEqual(self.editor.toPlainText(), original)
        self.assertEqual(len(self.warnings), 5)
        source = QMimeData()
        source.setText("safe paste")
        self.editor.insertFromMimeData(source)
        self.assertIn("safe paste", self.editor.toPlainText())
        self.assertEqual(self.sends, [])

    def test_overlay_defaults_to_nonactivating_transparent_input_and_can_toggle(self):
        overlay = TranslationOverlay()
        try:
            flags = overlay.windowFlags()
            self.assertTrue(flags & Qt.WindowType.WindowTransparentForInput)
            self.assertTrue(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
            self.assertTrue(flags & Qt.WindowType.WindowStaysOnTopHint)
            self.assertTrue(overlay.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
            self.assertTrue(overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
            overlay.interaction_mode(True)
            self.assertFalse(overlay.windowFlags() & Qt.WindowType.WindowTransparentForInput)
            self.assertFalse(overlay.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
            self.assertFalse(overlay.grip.isHidden())
            overlay.interaction_mode(False)
            self.assertTrue(overlay.windowFlags() & Qt.WindowType.WindowTransparentForInput)
            self.assertTrue(overlay.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
            self.assertTrue(overlay.grip.isHidden())
        finally:
            overlay.close()
            overlay.deleteLater()
            self.app.processEvents()

    def test_candidate_choice_emits_target_without_writing_draft(self):
        overlay = TranslationOverlay()
        choices = []
        overlay.candidate_selected.connect(choices.append)
        original = self.editor.toPlainText()
        try:
            overlay.show_candidates([
                {"message_id": "m-en", "author_hint": "Alex", "language": "en"},
                {"message_id": "m-ja", "author_hint": "Hana", "language": "ja"},
            ])
            overlay.candidates.setCurrentRow(1)
            overlay.choose.click()
            self.assertEqual(choices, [{"message_id": "m-ja", "language": "ja"}])
            self.assertEqual(self.editor.toPlainText(), original)
            self.assertEqual(self.sends, [])
        finally:
            overlay.close()
            overlay.deleteLater()
            self.app.processEvents()

    def test_copy_reports_success_only_after_text_and_windows_ownership_match(self):
        clipboard = Mock()
        clipboard.text.return_value = "verified translation"
        clipboard.ownsClipboard.return_value = True
        with patch("desktop_interaction.qt_adapter.QApplication.clipboard", return_value=clipboard), \
             patch("desktop_interaction.qt_adapter.IS_WINDOWS", True):
            self.adapter.copy("verified translation")
        clipboard.setText.assert_called_once_with("verified translation")
        clipboard.text.assert_called_once_with()
        clipboard.ownsClipboard.assert_called_once_with()

    def test_copy_silent_failure_is_detected_when_clipboard_retains_old_text(self):
        clipboard = Mock()
        clipboard.text.return_value = "old clipboard content"
        with patch("desktop_interaction.qt_adapter.QApplication.clipboard", return_value=clipboard):
            with self.assertRaisesRegex(UnsafeInput, "clipboard_write_not_verified"):
                self.adapter.copy("new translation")
        clipboard.setText.assert_called_once_with("new translation")

    def test_copy_same_text_without_windows_ownership_is_not_claimed_successful(self):
        clipboard = Mock()
        clipboard.text.return_value = "same text already there"
        clipboard.ownsClipboard.return_value = False
        with patch("desktop_interaction.qt_adapter.QApplication.clipboard", return_value=clipboard), \
             patch("desktop_interaction.qt_adapter.IS_WINDOWS", True):
            with self.assertRaisesRegex(UnsafeInput, "clipboard_write_not_verified"):
                self.adapter.copy("same text already there")
        clipboard.ownsClipboard.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
