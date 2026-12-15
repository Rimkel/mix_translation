"""Guarded UIA replacement tests. No desktop, COM server, key or clipboard input."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from desktop_interaction.core import Controller, UnsafeInput
from desktop_interaction.backend import MockBackend
from desktop_interaction.uia_adapter import (NativeUiaProvider, UiaBinding, UiaCapture,
                                           UiaInputAdapter, normalized_process_path,
                                           supported_app_family)
from desktop_interaction.win32 import WindowIdentity


PATH = r"C:\Windows\System32\notepad.exe"


class Monitor:
    def __init__(self):
        self.epoch = 0
        self.idle = True

    def current_epoch(self):
        return self.epoch

    def composition_known_idle(self, hwnd):
        return self.idle


class Provider:
    def __init__(self):
        self.state = UiaCapture(11, 22, PATH, (42, 11, 1), (42, 11, 1),
                                "hwnd=11/pid=22/thread=33", "  原文  ", 11,
                                control_hwnd=12, can_write=True)
        self.reads, self.writes = 0, []
        self.on_capture = None
        self.on_write = None
        self.before_write = None

    def is_allowed_path(self, path):
        return normalized_process_path(path) == normalized_process_path(PATH)

    def capture(self, binding):
        self.reads += 1
        if self.on_capture:
            self.on_capture(self.reads)
        return self.state

    def set_value(self, binding, text, prewrite_check):
        if self.before_write:
            self.before_write()
        prewrite_check(self.state)
        self.writes.append(text)
        self.state = replace(self.state, text=text)
        if self.on_write:
            self.on_write()


class UiaAdapterTests(unittest.TestCase):
    def setUp(self):
        self.provider, self.monitor = Provider(), Monitor()
        self.binding = UiaBinding(11, 22, PATH, (42, 11, 1), control_hwnd=12,
                                  control_name="Text editor", control_class="Edit", can_write=True)
        self.copied = []
        self.adapter = UiaInputAdapter(self.provider, self.binding, self.monitor, copy_text=self.copied.append)

    def test_probe_reads_current_full_text_twice_and_preserves_whitespace(self):
        snapshot = self.adapter.verify_read(expected_text="  原文  ")
        self.assertEqual(snapshot.text, "  原文  ")
        self.assertEqual(self.provider.reads, 2)
        self.assertEqual(self.provider.writes, [])
        self.assertTrue(self.adapter.verified)

    def test_explicit_binding_rejects_basename_lookalikes_and_games(self):
        for path in (r"C:\Games\notepad.exe", r"C:\Games\game.exe", "notepad.exe"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(UnsafeInput, "not_explicitly_allowed"):
                    UiaInputAdapter(self.provider, replace(self.binding, process_path=path), self.monitor)

    def test_native_family_gate_rejects_arbitrary_games_even_with_explicit_allowlist(self):
        # Invalid families are rejected before importing COM or accessing a window.
        for path in (r"C:\Games\game.exe", r"C:\Games\notepad.exe", r"C:\Games\UIAPlainEditor.exe"):
            with self.subTest(path=path), patch("desktop_interaction.uia_adapter.sys.platform", "win32"):
                with self.assertRaisesRegex(ValueError, "unsupported_app_family"):
                    NativeUiaProvider([path])

    def test_notepad_and_fixture_families_still_require_exact_explicit_paths(self):
        fixture = str(Path(__file__).resolve().parents[1] / "verification" / "d" / "UIAPlainEditor.exe")
        store = r"C:\Program Files\WindowsApps\Microsoft.WindowsNotepad_11.2607.14.0_x64__8wekyb3d8bbwe\Notepad\Notepad.exe"
        with patch.dict("os.environ", {"WINDIR": r"C:\Windows", "ProgramFiles": r"C:\Program Files"}):
            self.assertTrue(supported_app_family(PATH))
            self.assertTrue(supported_app_family(store))
            self.assertTrue(supported_app_family(fixture))
            provider = object.__new__(NativeUiaProvider)
            provider.allowed_process_paths = {normalized_process_path(PATH)}
            self.assertTrue(provider.is_allowed_path(PATH.upper()))
            self.assertFalse(provider.is_allowed_path(store))
            self.assertFalse(provider.is_allowed_path(fixture))
            for unknown in (r"C:\Temp\notepad.exe", store.replace("8wekyb3d8bbwe", "unknownpublisher"),
                            fixture.replace("UIAPlainEditor.exe", "game.exe")):
                self.assertFalse(supported_app_family(unknown))

    def test_unverified_adapter_cannot_write(self):
        snapshot = self.adapter.read()
        with self.assertRaisesRegex(UnsafeInput, "capability_not_verified"):
            self.adapter.replace(snapshot, "Translation")
        self.assertEqual(self.provider.writes, [])

    def test_failed_known_text_probe_revokes_previous_verification(self):
        self.adapter.verify_read()
        with self.assertRaisesRegex(UnsafeInput, "probe_text_mismatch"):
            self.adapter.verify_read(expected_text="wrong editor or stale read")
        self.assertFalse(self.adapter.verified)
        self.assertEqual(self.provider.writes, [])

    def test_verified_valuepattern_replace_and_restore_do_not_inject_keys(self):
        initial = self.adapter.verify_read()
        translated = self.adapter.replace(initial, "Translation")
        self.assertEqual(translated.text, "Translation")
        self.assertEqual(translated.activity, initial.activity)
        restored = self.adapter.replace(translated, initial.text)
        self.assertEqual(restored.text, "  原文  ")
        self.assertEqual(self.provider.writes, ["Translation", "  原文  "])
        self.assertEqual(self.copied, [])

    def test_textpattern_only_readable_document_cannot_be_written(self):
        self.provider.state = replace(self.provider.state, can_write=False, readonly=True, read_pattern="TextPattern")
        self.adapter.binding = replace(self.binding, can_write=False)
        original = self.adapter.verify_read()
        self.assertEqual(original.text, "  原文  ")
        with self.assertRaisesRegex(UnsafeInput, "write_unavailable_manual_required"):
            self.adapter.replace(original, "Translation")
        self.assertEqual(self.provider.writes, [])

    def test_unknown_or_active_composition_never_reads_or_writes(self):
        for idle in (False, None, 0):
            with self.subTest(idle=idle):
                self.monitor.idle = idle
                with self.assertRaisesRegex(UnsafeInput, "ime_composition_active_or_unknown"):
                    self.adapter.read()
        self.assertEqual(self.provider.reads, 0)
        self.assertEqual(self.provider.writes, [])

    def test_all_local_scope_guards_reject_without_writing(self):
        alterations = [
            dict(hwnd=99), dict(pid=99), dict(process_path=r"C:\Games\notepad.exe"),
            dict(runtime_id=(42, 11, 9)), dict(foreground_hwnd=99),
            dict(focused_runtime_id=(42, 11, 2)), dict(control_hwnd=99),
            dict(same_integrity=False), dict(password=True), dict(enabled=False),
            dict(has_focus=False), dict(can_read=False), dict(text=None),
        ]
        baseline = self.provider.state
        for alteration in alterations:
            with self.subTest(alteration=alteration):
                self.provider.state = replace(baseline, **alteration)
                with self.assertRaises(UnsafeInput):
                    self.adapter.read()
        self.assertEqual(self.provider.writes, [])

    def test_different_complete_reads_are_not_accepted_as_fresh_draft(self):
        def change(second):
            if second == 2:
                self.provider.state = replace(self.provider.state, text="edited while reading")
        self.provider.on_capture = change
        with self.assertRaisesRegex(UnsafeInput, "read_changed_or_incomplete"):
            self.adapter.read()
        self.assertEqual(self.provider.writes, [])

    def test_activity_during_read_blocks_even_identical_text(self):
        def change(second):
            if second == 2:
                self.monitor.epoch += 1
        self.provider.on_capture = change
        with self.assertRaisesRegex(UnsafeInput, "read_changed_or_incomplete"):
            self.adapter.read()

    def test_user_edit_then_undo_still_invalidates_original_snapshot(self):
        original = self.adapter.verify_read()
        self.monitor.epoch += 2
        with self.assertRaisesRegex(UnsafeInput, "prewrite_snapshot_changed"):
            self.adapter.replace(original, "Translation")
        self.assertEqual(self.provider.writes, [])

    def test_focus_away_then_back_still_invalidates_original_snapshot(self):
        original = self.adapter.verify_read()
        self.monitor.epoch += 2
        with self.assertRaisesRegex(UnsafeInput, "prewrite_snapshot_changed"):
            self.adapter.replace(original, "Translation")
        self.assertEqual(self.provider.writes, [])

    def test_multiline_and_control_characters_are_never_sent_to_valuepattern(self):
        original = self.adapter.verify_read()
        for text in ("", "a\nb", "a\rb", "a\u2028b", "a\x00b"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(UnsafeInput, "empty_multiline_or_control"):
                    self.adapter.replace(original, text)
        self.provider.state = replace(self.provider.state, text="old\ndraft")
        original = self.adapter.read()
        with self.assertRaisesRegex(UnsafeInput, "empty_multiline_or_control"):
            self.adapter.replace(original, "single line translation")
        self.assertEqual(self.provider.writes, [])

    def test_user_racing_during_setvalue_is_not_automatically_rolled_back(self):
        original = self.adapter.verify_read()
        def race():
            self.monitor.epoch += 1
            self.provider.state = replace(self.provider.state, text="USER NEW INPUT")
        self.provider.on_write = race
        with self.assertRaisesRegex(UnsafeInput, "write_verification_or_activity_failed"):
            self.adapter.replace(original, "Translation")
        self.assertEqual(self.provider.writes, ["Translation"])
        self.assertEqual(self.provider.state.text, "USER NEW INPUT")

    def test_known_change_in_providers_final_capture_is_not_overwritten(self):
        original = self.adapter.verify_read()
        def race():
            self.provider.state = replace(self.provider.state, text="new input before SetValue")
        self.provider.before_write = race
        with self.assertRaisesRegex(UnsafeInput, "final_prewrite_state_changed"):
            self.adapter.replace(original, "Translation")
        self.assertEqual(self.provider.writes, [])
        self.assertEqual(self.provider.state.text, "new input before SetValue")

    def test_edit_undo_in_providers_final_capture_revokes_write_authority(self):
        original = self.adapter.verify_read()
        self.provider.before_write = lambda: setattr(self.monitor, "epoch", self.monitor.epoch + 2)
        with self.assertRaisesRegex(UnsafeInput, "final_prewrite_state_changed"):
            self.adapter.replace(original, "Translation")
        self.assertEqual(self.provider.writes, [])

    def test_provider_write_failure_never_triggers_automatic_delete_or_retry(self):
        original = self.adapter.verify_read()
        def fail():
            raise UnsafeInput("provider outcome unknown")
        self.provider.on_write = fail
        with self.assertRaisesRegex(UnsafeInput, "outcome unknown"):
            self.adapter.replace(original, "Translation")
        self.assertEqual(self.provider.writes, ["Translation"])

    def test_copy_is_only_explicit_and_missing_callback_fails(self):
        self.adapter.verify_read()
        self.assertEqual(self.copied, [])
        self.adapter.copy("manual translation")
        self.assertEqual(self.copied, ["manual translation"])
        self.adapter.copy_text = None
        with self.assertRaisesRegex(UnsafeInput, "copy_callback_unavailable"):
            self.adapter.copy("anything")

    def test_controller_preserves_textpattern_original_and_reports_manual_required(self):
        self.provider.state = replace(self.provider.state, can_write=False, readonly=True, read_pattern="TextPattern")
        self.adapter.binding = replace(self.binding, can_write=False)
        self.adapter.verify_read()
        events = []
        controller = Controller(self.adapter, MockBackend(), emit=events.append)
        controller.request()
        controller.tick()
        self.assertEqual(self.provider.writes, [])
        self.assertEqual(self.provider.state.text, "  原文  ")
        self.assertEqual(events[-1]["payload"]["outcome"], "manual_required")


class NativeCompositionTests(unittest.TestCase):
    """Only mocked read-only COM calls; no UIA object or desktop is created."""
    def setUp(self):
        self.binding = UiaBinding(11, 22, PATH, (42, 11, 1), control_hwnd=12, can_write=True)
        self.provider = object.__new__(NativeUiaProvider)
        self.interface = object()
        self.provider._uia = SimpleNamespace(IUIAutomationTextEditPattern=self.interface)
        self.element = Mock()
        self.element.GetRuntimeId.return_value = self.binding.runtime_id
        self.element.CurrentProcessId = 22
        self.element.CurrentHasKeyboardFocus = True
        self.element.CurrentIsEnabled = True
        self.element.CurrentIsPassword = False
        self.provider._elements = {self.provider._key(self.binding): self.element}
        self.provider.automation = Mock()
        self.provider.automation.GetFocusedElement.return_value = self.element
        self.pattern = Mock()
        self.pattern.GetActiveComposition.return_value = None
        self.provider._pattern = Mock(return_value=self.pattern)
        self.native_identity = patch("desktop_interaction.uia_adapter.window_identity",
                                     return_value=WindowIdentity(11, 22, 33))
        self.foreground = patch("desktop_interaction.uia_adapter.foreground_window", return_value=11)
        self.native_identity.start()
        self.foreground.start()
        self.addCleanup(self.native_identity.stop)
        self.addCleanup(self.foreground.stop)

    def test_successful_null_composition_is_known_idle(self):
        self.assertIs(self.provider.composition_idle(self.binding), True)
        self.provider._pattern.assert_called_once_with(self.element, 10032, self.interface)
        self.pattern.GetActiveComposition.assert_called_once_with()

    def test_any_non_null_composition_range_is_active_without_reading_its_text(self):
        composition = Mock()
        self.pattern.GetActiveComposition.return_value = composition
        self.assertIs(self.provider.composition_idle(self.binding), False)
        composition.GetText.assert_not_called()

    def test_missing_pattern_or_interface_is_unknown_not_idle(self):
        self.provider._pattern.return_value = None
        self.assertIsNone(self.provider.composition_idle(self.binding))
        self.provider._uia = SimpleNamespace()
        self.assertIsNone(self.provider.composition_idle(self.binding))

    def test_provider_error_is_unknown_not_idle(self):
        self.pattern.GetActiveComposition.side_effect = OSError("unsupported provider")
        self.assertIsNone(self.provider.composition_idle(self.binding))

    def test_focus_or_process_change_cannot_certify_another_controls_idle_state(self):
        other = Mock()
        other.GetRuntimeId.return_value = (42, 11, 99)
        self.provider.automation.GetFocusedElement.return_value = other
        self.assertIsNone(self.provider.composition_idle(self.binding))
        self.pattern.GetActiveComposition.assert_not_called()
        self.provider.automation.GetFocusedElement.return_value = self.element
        with patch("desktop_interaction.uia_adapter.foreground_window", return_value=99):
            self.assertIsNone(self.provider.composition_idle(self.binding))
        with patch("desktop_interaction.uia_adapter.window_identity", return_value=WindowIdentity(11, 99, 33)):
            self.assertIsNone(self.provider.composition_idle(self.binding))

    def test_password_or_disabled_control_never_exposes_composition_range(self):
        self.element.CurrentIsPassword = True
        self.assertIsNone(self.provider.composition_idle(self.binding))
        self.element.CurrentIsPassword = False
        self.element.CurrentIsEnabled = False
        self.assertIsNone(self.provider.composition_idle(self.binding))
        self.pattern.GetActiveComposition.assert_not_called()


if __name__ == "__main__":
    unittest.main()
