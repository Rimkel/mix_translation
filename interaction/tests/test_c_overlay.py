"""C's real Qt layout and geometry guards; offscreen, never drives a desktop."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from desktop_interaction.overlay import TranslationOverlay
from desktop_interaction.protocol import new_event


def mouse_move(widget, local, global_point):
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(local), QPointF(global_point),
                        Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)


class OverlayCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise unittest.SkipTest("Needs a separate offscreen process")

    def setUp(self):
        self.overlay = TranslationOverlay()
        self.overlay.move(100, 100)

    def tearDown(self):
        self.overlay.close()
        self.overlay.deleteLater()
        self.app.processEvents()

    def test_default_display_has_no_focus_or_input_and_toggle_keeps_geometry(self):
        self.overlay.show()
        before = self.overlay.geometry()
        self.overlay.interaction_mode(True)
        self.assertEqual(self.overlay.geometry(), before)
        self.assertTrue(self.overlay.is_interactive)
        self.assertEqual(self.overlay.windowFlags() & Qt.WindowType.WindowType_Mask,
                         Qt.WindowType.Window)
        self.assertEqual(self.overlay.windowTitle(), "译文悬浮窗 · 交互模式")
        self.assertFalse(self.overlay.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        self.overlay.interaction_mode(False)
        self.assertEqual(self.overlay.geometry(), before)
        self.assertEqual(self.overlay.windowFlags() & Qt.WindowType.WindowType_Mask,
                         Qt.WindowType.Tool)
        self.assertTrue(self.overlay.windowFlags() & Qt.WindowType.WindowTransparentForInput)
        self.assertTrue(self.overlay.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(self.overlay.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))

    def test_translucent_panel_renders_one_dark_readable_alpha_layer(self):
        self.overlay.show()
        self.app.processEvents()
        image = self.overlay.grab().toImage()
        # The lower center margin contains no text or child control. Pixel RGB
        # must be the painted dark panel, not the white desktop or text color.
        pixel = image.pixelColor(image.width() // 2, image.height() - 5)
        self.assertGreater(pixel.alpha(), 0)
        self.assertLess(pixel.alpha(), 255)
        self.assertLess(pixel.red(), 40)
        self.assertLess(pixel.green(), 50)
        self.assertLess(pixel.blue(), 65)
        self.assertAlmostEqual(pixel.alpha(), 210, delta=1)
        center = self.overlay.messages.viewport().mapTo(
            self.overlay, self.overlay.messages.viewport().rect().center())
        content_pixel = image.pixelColor(center)
        self.assertLess(content_pixel.red(), 40)
        self.assertLess(content_pixel.green(), 50)
        self.assertLess(content_pixel.blue(), 65)
        self.assertAlmostEqual(content_pixel.alpha(), 210, delta=1)

    def test_chat_update_leaves_existing_editor_focus(self):
        host = QWidget()
        layout = QVBoxLayout(host)
        editor = QLineEdit("untouched draft")
        layout.addWidget(editor)
        # The offscreen plugin does not implement WindowDoesNotAcceptFocus at
        # show time; native display focus is checked in the desktop run.
        self.overlay.show()
        host.show()
        host.activateWindow()
        editor.setFocus()
        self.app.processEvents()
        try:
            self.overlay.chat(new_event("chat.translated", "c-test", None, {
                "source_message_id": "m1", "source_revision": 1,
                "translated_text": "只显示", "target_language": "zh-CN",
                "detected_source_language": "en", "status": "ready",
                "author": "Alex", "original_text": "Display only",
            }))
            self.app.processEvents()
            self.assertIs(QApplication.activeWindow(), host)
            self.assertTrue(editor.hasFocus())
            self.assertEqual(editor.text(), "untouched draft")
            self.assertIn("Alex", self.overlay.messages.item(0).text())
            self.assertIn("Display only", self.overlay.messages.item(0).text())
        finally:
            host.close()
            host.deleteLater()

    def test_title_drag_moves_window_and_passive_title_does_not_consume_mouse(self):
        self.overlay.interaction_mode(True)
        self.app.processEvents()
        self.assertTrue(self.overlay.title.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        point = self.overlay.title.geometry().center()
        before = self.overlay.pos()
        start = self.overlay.mapToGlobal(point)
        QTest.mousePress(self.overlay, Qt.MouseButton.LeftButton, pos=point)
        mouse_move(self.overlay, point + QPoint(70, 40), start + QPoint(70, 40))
        QTest.mouseRelease(self.overlay, Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(self.overlay.pos(), before + QPoint(70, 40))

    def test_message_revision_updates_existing_row_and_old_replay_cannot_replace_it(self):
        def event(revision, text, message="m1"):
            return new_event("chat.translated", "session", None, {
                "source_message_id": message, "source_revision": revision, "translated_text": text,
                "target_language": "zh-CN", "detected_source_language": "en", "status": "ready"})
        first = event(1, "旧OCR")
        self.overlay.chat(first)
        self.overlay.chat(event(1, "相同文本的新消息", "m2"))
        self.overlay.chat(event(2, "纠正后的译文"))
        self.overlay.chat(first)
        self.overlay.chat(event(2, "同版本重放"))
        self.assertEqual(self.overlay.messages.count(), 2)
        self.assertIn("纠正后的译文", self.overlay.messages.item(0).text())
        self.assertNotIn("旧OCR", self.overlay.messages.item(0).text())
        self.assertIn("m2", self.overlay.messages.item(1).text())

    def test_default_mode_cannot_start_a_drag(self):
        self.overlay.show()
        before = self.overlay.pos()
        point = QPoint(20, 20)
        QTest.mousePress(self.overlay, Qt.MouseButton.LeftButton, pos=point)
        mouse_move(self.overlay, point + QPoint(50, 30), self.overlay.mapToGlobal(point) + QPoint(50, 30))
        QTest.mouseRelease(self.overlay, Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(self.overlay.pos(), before)

    def test_grip_resizes_and_enforces_minimum_without_collapsing_candidates(self):
        self.overlay.show_candidates([{"message_id": "ja", "author_hint": "Hana", "language": "ja"}])
        self.overlay.interaction_mode(True)
        self.app.processEvents()
        grip = self.overlay.grip
        point = grip.rect().center()
        start = grip.mapToGlobal(point)
        before = self.overlay.size()
        QTest.mousePress(grip, Qt.MouseButton.LeftButton, pos=point)
        mouse_move(grip, point + QPoint(80, 60), start + QPoint(80, 60))
        QTest.mouseRelease(grip, Qt.MouseButton.LeftButton, pos=point)
        self.assertEqual(self.overlay.size(), before + QSize(80, 60))
        point, start = grip.rect().center(), grip.mapToGlobal(grip.rect().center())
        QTest.mousePress(grip, Qt.MouseButton.LeftButton, pos=point)
        mouse_move(grip, point - QPoint(1000, 1000), start - QPoint(1000, 1000))
        QTest.mouseRelease(grip, Qt.MouseButton.LeftButton, pos=point)
        self.assertGreaterEqual(self.overlay.width(), 340)
        self.assertGreaterEqual(self.overlay.height(), 320)
        self.assertFalse(self.overlay.candidates.isHidden())
        self.assertFalse(self.overlay.choose.isHidden())
        self.assertGreater(self.overlay.candidates.height(), 0)

    def test_move_into_capture_hides_synchronously_without_waiting_for_timer(self):
        self.overlay.set_capture_regions([QRect(600, 100, 100, 100)])
        self.overlay.show()
        self.assertTrue(self.overlay.isVisible())
        self.overlay.move(550, 100)
        self.assertFalse(self.overlay.isVisible())
        self.assertFalse(self.overlay.state_snapshot()["safe"])
        self.overlay.move(100, 100)
        self.assertTrue(self.overlay.isVisible())
        self.assertTrue(self.overlay.state_snapshot()["safe"])

    def test_resize_into_capture_hides_and_resize_away_restores(self):
        self.overlay.show()
        size = self.overlay.size()
        self.overlay.set_capture_regions([QRect(self.overlay.frameGeometry().right() + 1, 100, 100, 100)])
        self.assertTrue(self.overlay.isVisible())
        self.overlay.resize(size.width() + 1, size.height())
        self.assertFalse(self.overlay.isVisible())
        self.overlay.resize(size)
        self.assertTrue(self.overlay.isVisible())

    def test_unsafe_show_and_interactive_toggle_never_expose_capture_overlap(self):
        events = []

        class Watch(QObject):
            def eventFilter(inner, watched, event):
                if event.type() == QEvent.Type.Show:
                    events.append(watched.frameGeometry())
                return False

        watch = Watch(self.overlay)
        self.overlay.installEventFilter(watch)
        self.overlay.set_capture_regions([QRect(self.overlay.frameGeometry())])
        self.overlay.show()
        self.overlay.interaction_mode(True)
        self.assertFalse(self.overlay.isVisible())
        self.assertEqual(events, [])
        self.overlay.set_capture_regions([])
        self.assertTrue(self.overlay.isVisible())

    def test_new_capture_region_immediately_hides_and_explicit_hide_stays_hidden(self):
        self.overlay.show()
        self.overlay.set_capture_regions([QRect(self.overlay.frameGeometry())])
        self.assertFalse(self.overlay.isVisible())
        self.overlay.hide()
        self.overlay.set_capture_regions([])
        self.assertFalse(self.overlay.isVisible())
        self.overlay.show()
        self.assertTrue(self.overlay.isVisible())

    def test_candidate_diagnostic_copy_cannot_mutate_displayed_selection(self):
        choices = []
        self.overlay.candidate_selected.connect(choices.append)
        candidates = [{"message_id": "ja", "author_hint": "Hana", "language": "ja"}]
        self.overlay.show_candidates(candidates)
        candidates[0]["language"] = "en"
        diagnostic = self.overlay.state_snapshot()
        diagnostic["candidates"][0]["language"] = "en"
        self.overlay.candidates.setCurrentRow(0)
        self.overlay.choose.click()
        self.assertEqual(choices, [{"message_id": "ja", "language": "ja"}])


if __name__ == "__main__":
    unittest.main()
