"""Real monitor bookkeeping with mocked Windows APIs; no desktop hooks."""
import ctypes
import threading
import unittest
from unittest.mock import Mock

from desktop_interaction.activity import (
    WindowsActivityMonitor, KBDLLHOOKSTRUCT, WM_KEYDOWN, WM_KEYUP,
    WM_SYSKEYDOWN, WM_SYSKEYUP, EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_FOCUS,
)
from desktop_interaction.core import UnsafeInput


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.user, self.imm, self.kernel = Mock(), Mock(), Mock()
        self.tick = 100
        self.user.GetAsyncKeyState.return_value = 0
        self.user.GetForegroundWindow.return_value = 1
        self.user.SetWindowsHookExW.side_effect = [11, 12]
        self.user.SetWinEventHook.side_effect = [21, 22]
        self.user.CallNextHookEx.return_value = 0
        self.user.GetLastInputInfo.side_effect = self.last_input
        self.user.IsWindow.return_value = 1
        self.user.GetWindowThreadProcessId.side_effect = lambda hwnd, pid: 55
        self.user.GetKeyboardLayout.return_value = 0x04090409
        self.user.GetGUIThreadInfo.side_effect = self.focus_info
        self.user.GetAncestor.return_value = 1
        self.imm.ImmIsIME.return_value = 0
        self.imm.ImmGetContext.return_value = 77
        self.imm.ImmGetCompositionStringW.return_value = 0
        self.monitor = WindowsActivityMonitor(allow_english_non_ime=True,
                                              user_api=self.user, imm_api=self.imm, kernel_api=self.kernel)

    def last_input(self, info):
        info._obj.dwTime = self.tick
        return 1

    def focus_info(self, thread, info):
        info._obj.hwndFocus = 2
        return 1

    def start(self):
        self.assertTrue(self.monitor.start())

    def key(self, key, message=WM_KEYDOWN):
        data = KBDLLHOOKSTRUCT()
        data.vkCode = key
        self.monitor._keyboard_hook(0, message, ctypes.addressof(data))

    def test_registration_is_all_or_nothing(self):
        self.user.SetWindowsHookExW.side_effect = [11, 0]
        self.assertFalse(self.monitor.start())
        self.user.UnhookWindowsHookEx.assert_called_once_with(11)
        self.assertFalse(self.monitor.active)
        with self.assertRaises(UnsafeInput):
            self.monitor.current_epoch()

    def test_failed_event_hook_cleans_all_registered_handles(self):
        self.user.SetWinEventHook.side_effect = [21, 0]
        self.assertFalse(self.monitor.start())
        self.assertEqual(self.user.UnhookWindowsHookEx.call_count, 2)
        self.user.UnhookWinEvent.assert_called_once_with(21)

    def test_ordinary_press_and_release_preserve_edit_history_even_after_undo(self):
        self.start()
        before = self.monitor.current_epoch()
        for key in (0x41, 0x5A):
            self.key(key)
            self.key(key, WM_KEYUP)
        self.assertEqual(self.monitor.current_epoch(), before + 4)

    def test_modifier_and_registered_chord_do_not_invalidate_restore(self):
        self.start()
        before = self.monitor.current_epoch()
        self.user.GetAsyncKeyState.reset_mock()
        for key, message in ((0xA2, WM_KEYDOWN), (0xA4, WM_SYSKEYDOWN),
                             (0x78, WM_SYSKEYDOWN), (0xA4, WM_SYSKEYUP),
                             (0xA2, WM_KEYUP), (0x78, WM_KEYUP)):
            self.key(key, message)
        self.tick += 1
        self.assertEqual(self.monitor.current_epoch(), before)
        self.assertEqual(self.monitor._down, set())
        self.user.GetAsyncKeyState.assert_not_called()

    def test_function_key_without_ctrl_alt_is_activity(self):
        self.start()
        self.key(0x77)
        self.key(0x77, WM_KEYUP)
        self.assertEqual(self.monitor.current_epoch(), 2)

    def test_shift_ctrl_alt_function_key_is_not_allowed_chord(self):
        self.start()
        for key in (0x11, 0x12, 0x10, 0x77):
            self.key(key)
        self.assertEqual(self.monitor.current_epoch(), 1)

    def test_motion_only_is_health_signal_and_click_or_scroll_is_activity(self):
        self.start()
        self.monitor._mouse_hook(0, 0x200, 0)
        self.tick += 1
        self.assertEqual(self.monitor.current_epoch(), 0)
        for message in (0x201, 0x202, 0x20A, 0x20E):
            self.monitor._mouse_hook(0, message, 0)
        self.assertEqual(self.monitor.current_epoch(), 4)

    def test_foreground_away_back_is_retained_between_reads(self):
        self.start()
        for hwnd in (2, 1):
            self.monitor._window_event(21, EVENT_SYSTEM_FOREGROUND, hwnd, 0, 0, 55, 0)
        self.assertEqual(self.monitor.current_epoch(), 2)

    def test_control_focus_events_are_retained(self):
        self.start()
        self.monitor._window_event(22, EVENT_OBJECT_FOCUS, 2, -4, 0, 55, 0)
        self.monitor._window_event(22, EVENT_OBJECT_FOCUS, 3, -4, 0, 55, 0)
        self.assertEqual(self.monitor.current_epoch(), 2)

    def test_duplicate_accessibility_focus_notification_is_not_a_new_focus_change(self):
        self.start()
        for _ in range(3):
            self.monitor._window_event(22, EVENT_OBJECT_FOCUS, 2, -4, 0, 55, 0)
        self.assertEqual(self.monitor.current_epoch(), 1)

    def test_startup_held_modifier_does_not_keep_generic_alias_after_release(self):
        self.user.GetAsyncKeyState.side_effect = lambda key: 0x8000 if key in (0x11, 0xA2) else 0
        self.start()
        self.assertEqual(self.monitor._down, {0xA2})
        self.key(0xA2, WM_KEYUP)
        self.assertEqual(self.monitor._down, set())
        self.assertTrue(self.monitor.composition_known_idle(1))

    def test_last_input_change_without_hook_delivery_fails_closed(self):
        self.start()
        self.tick += 1
        with self.assertRaisesRegex(UnsafeInput, "activity_monitor_lost"):
            self.monitor.current_epoch()
        self.assertFalse(self.monitor.active)
        self.assertFalse(self.monitor.composition_known_idle(1))

    def test_health_read_failure_is_not_assumed_idle(self):
        self.start()
        self.user.GetLastInputInfo.return_value = 0
        self.user.GetLastInputInfo.side_effect = None
        with self.assertRaisesRegex(UnsafeInput, "health_unknown"):
            self.monitor.current_epoch()

    def test_default_ime_profile_denies_even_english_layout(self):
        self.monitor.allow_english_non_ime = False
        self.start()
        self.assertFalse(self.monitor.composition_known_idle(1))

    def test_explicit_english_non_ime_known_empty_context_is_idle(self):
        self.start()
        self.assertTrue(self.monitor.composition_known_idle(1))
        self.imm.ImmReleaseContext.assert_called_once_with(2, 77)

    def test_composition_diagnostics_explain_unknown_context_without_changing_guard(self):
        self.start()
        self.imm.ImmGetContext.return_value = 0
        state = self.monitor.composition_diagnostics(1)
        self.assertEqual(state["hkl_hex"], "0x4090409")
        self.assertFalse(state["is_ime"])
        self.assertEqual(state["focus_hwnd"], 2)
        self.assertFalse(state["context_present"])
        self.assertIsNone(state["composition_bytes"])
        self.assertEqual(state["reason"], "composition_context_unknown")
        self.assertFalse(state["known_idle"])
        self.assertFalse(self.monitor.composition_known_idle(1))

    def test_composition_diagnostics_explain_chinese_layout_or_active_buffer(self):
        self.start()
        self.user.GetKeyboardLayout.return_value = 0x08040804
        state = self.monitor.composition_diagnostics(1)
        self.assertEqual(state["reason"], "non_english_layout")
        self.assertFalse(state["known_idle"])
        self.user.GetKeyboardLayout.return_value = 0x04090409
        self.imm.ImmGetCompositionStringW.return_value = 4
        state = self.monitor.composition_diagnostics(1)
        self.assertEqual(state["composition_bytes"], 4)
        self.assertEqual(state["reason"], "composition_active")
        self.assertFalse(state["known_idle"])

    def test_ime_policy_rejection_still_collects_context_evidence(self):
        self.start()
        self.imm.ImmIsIME.return_value = 1
        state = self.monitor.composition_diagnostics(1)
        self.assertEqual(state["reason"], "ime_layout_not_supported")
        self.assertTrue(state["is_ime"])
        self.assertEqual(state["focus_hwnd"], 2)
        self.assertTrue(state["context_present"])
        self.assertEqual(state["composition_bytes"], 0)
        self.assertFalse(state["known_idle"])
        self.assertFalse(self.monitor.composition_known_idle(1))

    def test_composition_check_ready_is_health_only_not_ime_idle(self):
        self.start()
        self.imm.ImmIsIME.return_value = 1
        self.assertTrue(self.monitor.composition_check_ready())
        self.assertFalse(self.monitor.composition_known_idle(1))
        self.key(0x41)
        self.assertFalse(self.monitor.composition_check_ready())
        self.key(0x41, WM_KEYUP)
        self.assertTrue(self.monitor.composition_check_ready())
        self.monitor.close()
        self.assertFalse(self.monitor.composition_check_ready())

    def test_composition_check_ready_rejects_lost_hook_and_wrong_thread(self):
        self.start()
        checks = []
        thread = threading.Thread(target=lambda: checks.append(self.monitor.composition_check_ready()))
        thread.start()
        thread.join()
        self.assertEqual(checks, [False])
        self.tick += 1
        self.assertFalse(self.monitor.composition_check_ready())
        self.assertFalse(self.monitor.active)

    def test_unknown_chinese_ime_or_nonempty_buffer_is_not_idle(self):
        self.start()
        self.user.GetKeyboardLayout.return_value = 0x08040804
        self.assertFalse(self.monitor.composition_known_idle(1))
        self.user.GetKeyboardLayout.return_value = 0x04090409
        self.imm.ImmIsIME.return_value = 1
        self.assertFalse(self.monitor.composition_known_idle(1))
        self.imm.ImmIsIME.return_value = 0
        self.imm.ImmGetCompositionStringW.return_value = 2
        self.assertFalse(self.monitor.composition_known_idle(1))
        self.imm.ImmGetCompositionStringW.return_value = -1
        self.assertFalse(self.monitor.composition_known_idle(1))

    def test_missing_context_unknown_focus_or_other_root_is_not_idle(self):
        self.start()
        self.imm.ImmGetContext.return_value = 0
        self.assertFalse(self.monitor.composition_known_idle(1))
        self.imm.ImmGetContext.return_value = 77
        self.user.GetGUIThreadInfo.return_value = 0
        self.user.GetGUIThreadInfo.side_effect = None
        self.assertFalse(self.monitor.composition_known_idle(1))
        self.user.GetGUIThreadInfo.side_effect = self.focus_info
        self.user.GetAncestor.side_effect = [2, 1]
        self.assertFalse(self.monitor.composition_known_idle(1))

    def test_held_key_is_not_eligible_for_read_write(self):
        self.start()
        self.key(0x41)
        self.assertFalse(self.monitor.composition_known_idle(1))

    def test_close_removes_four_hooks_and_revokes_authority(self):
        self.start()
        self.monitor.close()
        self.assertEqual(self.user.UnhookWindowsHookEx.call_count, 2)
        self.assertEqual(self.user.UnhookWinEvent.call_count, 2)
        with self.assertRaisesRegex(UnsafeInput, "inactive"):
            self.monitor.current_epoch()

    def test_restart_cannot_restore_an_old_epoch_after_unobserved_interval(self):
        self.user.SetWindowsHookExW.side_effect = [11, 12, 31, 32]
        self.user.SetWinEventHook.side_effect = [21, 22, 41, 42]
        self.start()
        old_epoch = self.monitor.current_epoch()
        self.monitor.close()
        self.start()
        self.assertGreater(self.monitor.current_epoch(), old_epoch)

    def test_wrong_thread_cannot_read_or_close(self):
        self.start()
        failures = []
        def other_thread():
            for callback in (self.monitor.current_epoch, self.monitor.close):
                try:
                    callback()
                except UnsafeInput as exc:
                    failures.append(str(exc))
        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join()
        self.assertEqual(failures, ["activity_monitor_wrong_thread"] * 2)


if __name__ == "__main__":
    unittest.main()
