"""Qt widget events exercise our picker; no screenshot/OCR quality is claimed."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import numpy as np
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtTest import QSignalSpy, QTest
    from PySide6.QtWidgets import QApplication, QDialog
    from chat_capture.selector import RegionDialog, SelectionCanvas, choose_region
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, "optional PySide6 selector dependencies are not installed")
class SelectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.image = np.zeros((400, 800, 3), dtype=np.uint8)
        self.info = {"device_idx": 0, "output_idx": 0, "width": 800, "height": 400}
        self.widgets = []

    def tearDown(self):
        for widget in self.widgets:
            widget.close()
            widget.deleteLater()
        self.app.processEvents()

    def canvas(self):
        canvas = SelectionCanvas(self.image)
        canvas.resize(400, 400)
        canvas.show()
        self.widgets.append(canvas)
        self.app.processEvents()
        return canvas

    def drag(self, canvas, start, end):
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=QPoint(*start))
        QTest.mouseMove(canvas, QPoint(*end))
        QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=QPoint(*end))
        self.app.processEvents()

    def test_reverse_mouse_drag_over_letterboxed_image_maps_to_physical_pixels(self):
        canvas = self.canvas()
        self.drag(canvas, (200, 225), (50, 125))
        self.assertEqual(canvas.selection, {"left": 100, "top": 50, "width": 300, "height": 200})

    def test_drag_can_reach_image_edges_but_starting_in_letterbox_does_nothing(self):
        canvas = self.canvas()
        self.drag(canvas, (10, 10), (200, 225))
        self.assertIsNone(canvas.selection)
        self.drag(canvas, (100, 150), (500, 500))
        self.assertEqual(canvas.selection, {"left": 200, "top": 100, "width": 600, "height": 300})

    def test_resizing_canvas_preserves_physical_selection(self):
        canvas = self.canvas()
        self.drag(canvas, (50, 125), (200, 225))
        expected = canvas.selection
        canvas.resize(800, 400)
        self.app.processEvents()
        self.assertEqual(canvas.selection, expected)
        self.assertEqual(canvas.selection_rect().left(), 100)
        self.assertEqual(canvas.selection_rect().width(), 300)

    def test_clear_and_cancel_do_not_confirm(self):
        dialog = RegionDialog(self.image, self.info)
        self.widgets.append(dialog)
        dialog.show()
        self.app.processEvents()
        self.assertFalse(dialog.confirm_button.isEnabled())
        rect = dialog.canvas.image_rect()
        self.drag(dialog.canvas, (int(rect.left()+20), int(rect.top()+20)),
                  (int(rect.left()+200), int(rect.top()+120)))
        self.assertTrue(dialog.confirm_button.isEnabled())
        QTest.mouseClick(dialog.clear_button, Qt.MouseButton.LeftButton)
        self.assertIsNone(dialog.config())
        self.assertFalse(dialog.confirm_button.isEnabled())
        rejected = QSignalSpy(dialog.rejected)
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertEqual(rejected.count(), 1)

    def test_enter_confirms_selected_pixels(self):
        dialog = RegionDialog(self.image, self.info)
        self.widgets.append(dialog)
        dialog.show()
        self.app.processEvents()
        rect = dialog.canvas.image_rect()
        self.drag(dialog.canvas, (int(rect.left()+20), int(rect.top()+20)),
                  (int(rect.left()+200), int(rect.top()+120)))
        selected = dialog.canvas.selection
        accepted = QSignalSpy(dialog.accepted)
        QTest.keyClick(dialog, Qt.Key.Key_Return)
        self.assertEqual(accepted.count(), 1)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        config = dialog.config()
        self.assertEqual({key: config[key] for key in selected}, selected)
        self.assertEqual(config["output_width"], 800)

    def test_choose_region_cancel_returns_none(self):
        def cancel():
            for widget in self.app.topLevelWidgets():
                if widget.objectName() == "chatRegionDialog":
                    widget.reject()
        QTimer.singleShot(0, cancel)
        self.assertIsNone(choose_region(self.image, self.info))

    def test_inconsistent_image_descriptor_is_rejected(self):
        with self.assertRaises(ValueError):
            RegionDialog(self.image, {**self.info, "width": 1920})


if __name__ == "__main__":
    unittest.main()
