"""Pure local authority tests; no QApplication, COM provider, hooks or desktop."""
from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from desktop_interaction.core import Snapshot, UnsafeInput
from desktop_interaction.external_app import BoundAdapter, CompositionActivity
from desktop_interaction.uia_adapter import UiaBinding, UiaCapture, UiaInputAdapter


PATH = r"C:\Windows\System32\notepad.exe"


class CompositionActivityTests(unittest.TestCase):
    def setUp(self):
        self.monitor = Mock()
        self.monitor.current_epoch.return_value = 14
        self.monitor.composition_check_ready.return_value = True
        self.monitor.composition_known_idle.return_value = False
        self.provider = Mock()
        self.provider.composition_idle.return_value = None
        self.binding = UiaBinding(11, 22, PATH, (42, 11, 1), control_hwnd=12, can_write=True)
        self.activity = CompositionActivity(self.monitor, self.provider, self.binding)

    def test_epoch_is_forwarded_without_creating_an_independent_baseline(self):
        self.assertEqual(self.activity.current_epoch(), 14)
        self.monitor.current_epoch.assert_called_once_with()

    def test_unhealthy_or_held_key_monitor_blocks_before_any_composition_query(self):
        self.monitor.composition_check_ready.return_value = False
        self.provider.composition_idle.return_value = True
        self.assertFalse(self.activity.composition_known_idle(12))
        self.provider.composition_idle.assert_not_called()
        self.monitor.composition_known_idle.assert_not_called()

    def test_supported_uia_known_empty_is_used_without_native_ime_relaxation(self):
        self.provider.composition_idle.return_value = True
        self.assertTrue(self.activity.composition_known_idle(12))
        self.provider.composition_idle.assert_called_once_with(self.binding)
        self.monitor.composition_known_idle.assert_not_called()

    def test_uia_idle_proof_cannot_authorize_another_window(self):
        self.provider.composition_idle.return_value = True
        self.assertFalse(self.activity.composition_known_idle(999))
        self.provider.composition_idle.assert_not_called()

    def test_active_uia_composition_cannot_fall_back_to_a_permissive_native_result(self):
        self.provider.composition_idle.return_value = False
        self.monitor.composition_known_idle.return_value = True
        self.assertFalse(self.activity.composition_known_idle(12))
        self.monitor.composition_known_idle.assert_not_called()

    def test_unknown_uia_proof_retains_conservative_native_guard_for_same_hwnd(self):
        self.provider.composition_idle.return_value = None
        for native in (False, True):
            self.monitor.composition_known_idle.return_value = native
            self.assertIs(self.activity.composition_known_idle(12), native)
        self.assertEqual(self.monitor.composition_known_idle.call_args_list[-1].args, (12,))

    def test_non_boolean_uia_proof_does_not_count_as_known_empty(self):
        for unsupported in (1, 0, "idle", [], {}):
            with self.subTest(value=unsupported):
                self.provider.composition_idle.return_value = unsupported
                self.assertFalse(self.activity.composition_known_idle(12))
        self.monitor.composition_known_idle.assert_not_called()

    def test_provider_exception_does_not_silently_fall_back_to_native_idle(self):
        self.provider.composition_idle.side_effect = RuntimeError("provider unavailable")
        self.monitor.composition_known_idle.return_value = True
        with self.assertRaisesRegex(RuntimeError, "provider unavailable"):
            self.activity.composition_known_idle(12)
        self.monitor.composition_known_idle.assert_not_called()

    def test_composition_evidence_is_tied_to_exact_binding(self):
        other = replace(self.binding, runtime_id=(42, 11, 99), control_hwnd=99)
        self.provider.composition_idle.side_effect = lambda binding: binding is self.binding
        self.assertTrue(self.activity.composition_known_idle(12))
        self.assertFalse(CompositionActivity(self.monitor, self.provider, other).composition_known_idle(99))


class BoundAdapterTests(unittest.TestCase):
    def test_unbound_target_never_returns_a_cached_draft_or_writes(self):
        adapter = BoundAdapter()
        adapter.last_snapshot = Snapshot("stale", "old window", "old input", 9)
        with self.assertRaisesRegex(UnsafeInput, "target_not_verified"):
            adapter.read()
        with self.assertRaisesRegex(UnsafeInput, "target_not_verified"):
            adapter.replace(adapter.last_snapshot, "translation")

    def test_successful_read_and_write_forward_exact_expected_snapshot(self):
        adapter, delegate = BoundAdapter(), Mock()
        before = Snapshot("original", "window", "input", 2)
        after = Snapshot("translated", "window", "input", 2)
        delegate.read.return_value, delegate.replace.return_value = before, after
        adapter.delegate = delegate
        self.assertIs(adapter.read(), before)
        self.assertIs(adapter.last_snapshot, before)
        self.assertIs(adapter.replace(before, "translated"), after)
        self.assertIs(adapter.last_snapshot, after)
        delegate.replace.assert_called_once_with(before, "translated")

    def test_delegate_read_failure_is_not_returned_as_old_success(self):
        adapter, delegate = BoundAdapter(), Mock()
        adapter.delegate = delegate
        delegate.read.side_effect = UnsafeInput("fresh_read_failed")
        adapter.last_snapshot = Snapshot("stale", "window", "input", 1)
        with self.assertRaisesRegex(UnsafeInput, "fresh_read_failed"):
            adapter.read()
        delegate.replace.assert_not_called()

    def test_explicit_copy_requires_verified_clipboard_ownership_and_text(self):
        clipboard = Mock()
        clipboard.text.return_value, clipboard.ownsClipboard.return_value = "translation", True
        with patch("desktop_interaction.external_app.QApplication.clipboard", return_value=clipboard):
            BoundAdapter().copy("translation")
            clipboard.ownsClipboard.return_value = False
            with self.assertRaisesRegex(UnsafeInput, "clipboard_write_not_verified"):
                BoundAdapter().copy("translation")

    def test_uia_composition_proof_and_bound_adapter_preserve_local_guards(self):
        state = UiaCapture(11, 22, PATH, (42, 11, 1), (42, 11, 1),
                           "hwnd11/pid22/thread33", "fresh draft", 11,
                           control_hwnd=12, can_write=True)
        provider, monitor = Mock(), Mock()
        provider.is_allowed_path.side_effect = lambda path: path == PATH
        provider.capture.side_effect = lambda binding: state
        provider.composition_idle.return_value = True
        monitor.composition_check_ready.return_value = True
        monitor.current_epoch.return_value = 8
        monitor.composition_known_idle.return_value = False
        binding = UiaBinding(11, 22, PATH, (42, 11, 1), control_hwnd=12, can_write=True)
        activity = CompositionActivity(monitor, provider, binding)
        delegate = UiaInputAdapter(provider, binding, activity)
        bound = BoundAdapter()
        bound.delegate = delegate
        delegate.verify_read("fresh draft")
        snapshot = bound.read()
        monitor.current_epoch.return_value = 9  # An edit or focus change occurred.
        with self.assertRaisesRegex(UnsafeInput, "prewrite_snapshot_changed"):
            bound.replace(snapshot, "translation")
        provider.set_value.assert_not_called()
        monitor.composition_known_idle.assert_not_called()


if __name__ == "__main__":
    unittest.main()
