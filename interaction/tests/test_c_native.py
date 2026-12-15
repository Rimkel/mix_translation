"""Mocked read-only Win32 queries. No desktop input or activation occurs."""
import ctypes
import unittest
from unittest.mock import Mock, patch

from desktop_interaction import win32


class NativeOverlayTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.IsWindow.return_value = True
        self.api.IsWindowVisible.return_value = True
        self.api.GetWindowLongPtrW.return_value = 0x08080020
        self.api.GetWindowLongW.return_value = 0x08080020
        self.api.GetForegroundWindow.return_value = 77
        self.api.WindowFromPoint.return_value = 22
        self.api.GetAncestor.side_effect = lambda hwnd, flags: {11: 11, 22: 22, 33: 11}.get(hwnd, 0)

        def bounds(hwnd, pointer):
            rect = pointer._obj
            rect.left, rect.top, rect.right, rect.bottom = 100, 200, 500, 600
            return True
        self.api.GetWindowRect.side_effect = bounds

    def snapshot(self, point=None):
        with patch.object(win32, "user32", self.api):
            return win32.native_overlay_snapshot(11, point)

    def test_no_win32_is_explicitly_unavailable(self):
        with patch.object(win32, "user32", None):
            actual = win32.native_overlay_snapshot(11)
        self.assertFalse(actual["available"])
        self.assertFalse(actual["hit_passes_through"])
        self.assertEqual(actual["reason"], "not_windows")

    def test_invalid_window_has_no_success_flags(self):
        self.api.IsWindow.return_value = False
        actual = self.snapshot()
        self.assertFalse(actual["available"])
        self.assertFalse(actual["hit_passes_through"])
        self.api.GetWindowLongPtrW.assert_not_called()
        self.api.GetWindowLongW.assert_not_called()

    def test_default_point_uses_win32_rect_center_and_reports_flags(self):
        actual = self.snapshot()
        self.assertTrue(actual["available"])
        self.assertTrue(actual["layered"])
        self.assertTrue(actual["transparent_input"])
        self.assertTrue(actual["no_activate"])
        self.assertEqual(actual["point"], [300, 400])
        self.assertEqual(actual["window_rect"], [100, 200, 500, 600])
        self.assertEqual(actual["foreground_hwnd"], 77)
        self.assertTrue(actual["hit_test_available"])
        self.assertTrue(actual["hit_passes_through"])
        point = self.api.WindowFromPoint.call_args.args[0]
        self.assertEqual((point.x, point.y), (300, 400))

    def test_explicit_point_does_not_mix_qt_geometry(self):
        actual = self.snapshot((250, 300))
        self.assertEqual(actual["point"], [250, 300])
        self.assertTrue(actual["hit_passes_through"])

    def test_point_outside_overlay_does_not_prove_passthrough(self):
        actual = self.snapshot((-130, 250))
        self.assertFalse(actual["hit_passes_through"])
        self.assertFalse(actual["point_within_overlay"])
        self.api.WindowFromPoint.assert_not_called()

    def test_hidden_window_does_not_prove_passthrough(self):
        self.api.IsWindowVisible.return_value = False
        actual = self.snapshot()
        self.assertFalse(actual["visible"])
        self.assertFalse(actual["hit_passes_through"])
        self.api.WindowFromPoint.assert_not_called()

    def test_hit_on_overlay_own_child_is_not_passthrough(self):
        self.api.WindowFromPoint.return_value = 33
        actual = self.snapshot()
        self.assertTrue(actual["hit_test_available"])
        self.assertEqual(actual["point_window"], 33)
        self.assertEqual(actual["point_root"], 11)
        self.assertFalse(actual["hit_passes_through"])

    def test_hit_on_overlay_itself_is_not_passthrough(self):
        self.api.WindowFromPoint.return_value = 11
        self.assertFalse(self.snapshot()["hit_passes_through"])

    def test_missing_hit_or_root_is_not_success(self):
        for hit in (0, 999):
            with self.subTest(hit=hit):
                self.api.WindowFromPoint.return_value = hit
                actual = self.snapshot()
                self.assertFalse(actual["hit_test_available"])
                self.assertFalse(actual["hit_passes_through"])

    def test_failed_geometry_does_not_claim_passthrough(self):
        self.api.GetWindowRect.side_effect = None
        self.api.GetWindowRect.return_value = False
        actual = self.snapshot()
        self.assertEqual(actual["reason"], "window_rect_unavailable")
        self.assertFalse(actual["hit_passes_through"])
        self.api.WindowFromPoint.assert_not_called()

    def test_zero_extended_style_is_valid_if_last_error_clear(self):
        self.api.GetWindowLongPtrW.return_value = 0
        self.api.GetWindowLongW.return_value = 0
        actual = self.snapshot()
        self.assertTrue(actual["available"])
        self.assertFalse(actual["transparent_input"])
        self.assertFalse(actual["no_activate"])

    def test_style_read_last_error_is_not_success(self):
        def fail(hwnd, index):
            ctypes.set_last_error(5)
            return 0
        self.api.GetWindowLongPtrW.side_effect = fail
        self.api.GetWindowLongW.side_effect = fail
        actual = self.snapshot()
        self.assertFalse(actual["available"])
        self.assertEqual(actual["reason"], "style_read_failed")
        self.assertFalse(actual["hit_passes_through"])

    def test_no_input_or_activation_api_is_used(self):
        self.snapshot()
        for name in ("SetForegroundWindow", "SendInput", "PostMessageW", "SetWindowLongPtrW"):
            getattr(self.api, name).assert_not_called()


if __name__ == "__main__":
    unittest.main()
