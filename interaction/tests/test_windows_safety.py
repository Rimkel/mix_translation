import unittest
from unittest.mock import Mock, patch

from desktop_interaction import win32

try:
    from desktop_interaction import hotkeys
except ImportError:
    hotkeys = None


class HotkeySafetyTests(unittest.TestCase):
    def test_only_safe_function_key_chords(self):
        for key in range(1, 12):
            spec = win32.parse_hotkey(f"Ctrl+Alt+F{key}")
            self.assertEqual(spec.virtual_key, 0x70 + key - 1)
            self.assertTrue(spec.modifiers & win32.MOD_NOREPEAT)
        self.assertEqual(win32.parse_hotkey(" alt + CTRL + f8 ").text, "Ctrl+Alt+F8")

    def test_rejects_send_and_reserved_chords(self):
        for combo in ("Enter", "Ctrl+Enter", "Shift+Enter", "Ctrl+Alt+Enter",
                      "Ctrl+Alt+Return", "Ctrl+Alt+F12", "Ctrl+Alt+F0",
                      "Ctrl+Shift+F8", "Ctrl+Alt+F8+Enter", "Ctrl+Ctrl+F8",
                      "Ctrl+Alt+A", "Ctrl+Alt+F01", None):
            with self.subTest(combo=combo), self.assertRaises(ValueError):
                win32.parse_hotkey(combo)

    def test_release_checks_all_modifiers_and_only_high_bit(self):
        fake = Mock()
        fake.GetForegroundWindow.return_value = 1
        fake.GetAsyncKeyState.return_value = 1  # Low historical bit is ignored.
        with patch.object(win32, "user32", fake):
            self.assertTrue(win32.keys_released(0x77))
            self.assertEqual(fake.GetAsyncKeyState.call_count, 6)
            fake.GetAsyncKeyState.return_value = -32768
            self.assertFalse(win32.keys_released(0x77))

    def test_release_unknown_is_not_released(self):
        with patch.object(win32, "user32", None):
            self.assertFalse(win32.keys_released(0x77))
            self.assertIsNone(win32.window_identity())
            self.assertIsNone(win32.ime_composition(1))

    def test_identity_contains_process_and_thread(self):
        fake = Mock()
        fake.GetForegroundWindow.return_value = 123
        fake.IsWindow.return_value = 1

        def fill(hwnd, pointer):
            pointer._obj.value = 456
            return 789

        fake.GetWindowThreadProcessId.side_effect = fill
        with patch.object(win32, "user32", fake):
            self.assertEqual(win32.window_identity(), win32.WindowIdentity(123, 456, 789))


@unittest.skipIf(hotkeys is None, "PySide6 is an optional GUI test dependency")
class ReleaseGateTests(unittest.TestCase):
    """The real QObject release gate with mocked OS reads; no desktop input."""
    def setUp(self):
        self.hotkey = hotkeys.GlobalHotkey()
        self.hotkey._timer = Mock()
        self.hotkey._registered = True
        self.callback = Mock()
        self.hotkey._callback = self.callback
        self.identity = win32.WindowIdentity(1, 2, 3)

    def test_callback_requires_two_released_samples(self):
        with patch.object(hotkeys, "window_identity", return_value=self.identity), \
             patch.object(hotkeys, "keys_released", side_effect=(False, True, True)):
            self.hotkey._pressed()
            self.assertTrue(self.hotkey.pending)
            self.hotkey._check_release()
            self.hotkey._check_release()
            self.callback.assert_not_called()
            self.hotkey._check_release()
            self.callback.assert_called_once_with()
            self.assertFalse(self.hotkey.pending)

    def test_foreground_switch_during_release_cancels(self):
        other = win32.WindowIdentity(99, 2, 3)
        with patch.object(hotkeys, "window_identity", side_effect=(self.identity, other)):
            self.hotkey._pressed()
            self.hotkey._check_release()
            self.assertFalse(self.hotkey.pending)
            self.callback.assert_not_called()

    def test_release_deadline_cancels_without_callback(self):
        with patch.object(hotkeys, "window_identity", return_value=self.identity), \
             patch.object(hotkeys.time, "monotonic", side_effect=(10.0, 15.0)):
            self.hotkey._pressed()
            self.hotkey._check_release()
            self.assertFalse(self.hotkey.pending)
            self.callback.assert_not_called()

    def test_repeat_notification_does_not_extend_release_deadline(self):
        with patch.object(hotkeys, "window_identity", return_value=self.identity), \
             patch.object(hotkeys.time, "monotonic", return_value=10.0):
            self.hotkey._pressed()
            first_deadline = self.hotkey._deadline
            self.hotkey._pressed()
            self.assertEqual(self.hotkey._deadline, first_deadline)
            self.hotkey._timer.start.assert_called_once_with()

    def test_explicit_cancel_during_release_revokes_even_queued_timeout(self):
        waiting = []
        self.hotkey.waiting.connect(waiting.append)
        with patch.object(hotkeys, "window_identity", return_value=self.identity), \
             patch.object(hotkeys, "keys_released", return_value=True):
            self.hotkey._pressed()
            self.hotkey._check_release()  # First released sample; second would trigger.
            self.hotkey.cancel_wait()
            self.hotkey._check_release()
            self.hotkey._check_release()  # Model already queued timer deliveries.
            self.assertFalse(self.hotkey.pending)
            self.assertEqual(waiting, [True, False])
            self.assertIsNone(self.hotkey._origin)
            self.assertEqual(self.hotkey._stable_ticks, 0)
            self.callback.assert_not_called()
            self.assertTrue(self.hotkey._registered)
            self.hotkey._pressed()  # A later intentional press is still supported.
            self.hotkey._check_release()
            self.hotkey._check_release()
            self.callback.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
