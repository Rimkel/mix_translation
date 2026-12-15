"""C integration through the real host widgets on Qt's offscreen platform.

No native desktop control occurs. RegisterHotKey registration and the Windows
foreground read guard are disabled only in this fixture; Qt focus/activity and
the production Controller, MockBackend, host slots and overlay remain real.
"""
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from desktop_interaction.app import TestHost as ChatHost, parser
from desktop_interaction.backend import read_jsonl
from desktop_interaction.core import State
from desktop_interaction.protocol import new_event


class OffscreenHotkey(QObject):
    """No native event-filter objects are created by this fixture.

    Native registration/release gating is covered separately. PySide6's Windows
    QAbstractNativeEventFilter cannot reliably be constructed under offscreen.
    """
    status = Signal(str)
    error = Signal(str)
    waiting = Signal(bool)

    def __init__(self, combo, parent=None):
        super().__init__(parent)
        self.callback = None

    def activate(self, callback):
        self.callback = callback
        return True

    def cancel_wait(self):
        pass

    def close(self):
        self.callback = None


class CandidateHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.platformName() != "offscreen":
            raise unittest.SkipTest("Requires a separate QT_QPA_PLATFORM=offscreen process")

    def setUp(self):
        self.directory = Path(__file__).resolve().parents[1] / ".test-tmp" / uuid4().hex
        self.directory.mkdir(parents=True)
        self.events_path = self.directory / "events.jsonl"
        self.hotkey_patch = patch("desktop_interaction.app.GlobalHotkey", OffscreenHotkey)
        self.foreground_patch = patch("desktop_interaction.qt_adapter.IS_WINDOWS", False)
        self.hotkey_patch.start()
        self.foreground_patch.start()
        args = parser().parse_args(["--mode", "ambiguous", "--translation", "C_SELECTED_TRANSLATION",
                                    "--jsonl", str(self.events_path), "--retain-cancelled"])
        self.host = ChatHost(args)
        self.host.timer.stop()  # Tests deliver each UI tick explicitly, without sleeps.
        self.host.overlay.move(1100, 10)  # Logical safe region for the offscreen fixture.
        self.host.show()
        self.focus_editor()
        self.replace_patch = patch.object(self.host.adapter, "replace", wraps=self.host.adapter.replace)
        self.read_patch = patch.object(self.host.adapter, "read", wraps=self.host.adapter.read)
        self.writes = self.replace_patch.start()
        self.reads = self.read_patch.start()
        self.original = self.host.editor.toPlainText()

    def tearDown(self):
        self.host.close()
        self.host.overlay.deleteLater()
        self.host.deleteLater()
        self.app.processEvents()
        self.replace_patch.stop()
        self.read_patch.stop()
        self.foreground_patch.stop()
        self.hotkey_patch.stop()
        for path in self.directory.iterdir():
            path.unlink()
        self.directory.rmdir()

    def focus_editor(self):
        self.host.activateWindow()
        self.host.editor.setFocus()
        self.app.processEvents()
        self.assertIs(QApplication.activeWindow(), self.host)
        self.assertTrue(self.host.editor.hasFocus())

    def test_reposition_button_restores_an_explicitly_hidden_overlay(self):
        self.host.overlay.hide()
        self.assertFalse(self.host.overlay.isVisible())
        with patch.object(self.host, "capture_regions", return_value=[]):
            self.assertTrue(self.host.place_overlay_safely())
            self.assertTrue(self.host.overlay.isVisible())
            self.assertTrue(self.host.overlay.state_snapshot()["display_requested"])
        self.assertEqual(self.host.editor.toPlainText(), self.original)
        self.writes.assert_not_called()

    def events(self):
        return read_jsonl(self.events_path) if self.events_path.exists() else []

    def requests(self):
        return [event for event in self.events() if event["type"] == "draft.requested"]

    def outcomes(self):
        return [event["payload"]["outcome"] for event in self.events() if event["type"] == "draft.result"]

    def ambiguous(self):
        self.host.begin_request()
        request = self.host.controller.pending.request
        self.host.tick()
        self.assertEqual(self.host.controller.state, State.SELECTION)
        self.assertEqual(self.host._candidate_request_id, request["request_id"])
        return request

    def choose_japanese(self):
        self.host.overlay.candidates.setCurrentRow(1)
        # Exercise the production signal/slot chain without injecting native input.
        self.host.overlay._choose()
        return {"message_id": "mock-ja", "language": "ja"}

    def proposal(self, request, **changes):
        p = request["payload"]
        payload = {"draft_id": p["draft_id"], "draft_version": p["draft_version"],
                   "original_text_sha256": p["original_text_sha256"], "status": "ready",
                   "translated_text": "INJECTED_READY",
                   "target": {"message_id": "mock-ja", "author_hint": "Hana", "language": "ja"},
                   "evidence_message_ids": [], "context_version": "c-host"}
        payload.update(changes)
        return new_event("draft.proposed", request["session_id"], request["request_id"], payload)

    def selected_waiting_request(self):
        self.ambiguous()
        self.choose_japanese()
        self.focus_editor()
        self.host.delay.setValue(60)
        self.host.begin_request()
        self.assertEqual(self.host.controller.state, State.WAITING)
        return self.host.controller.pending.request

    def test_needs_selection_displays_candidates_bound_to_current_request(self):
        request = self.ambiguous()
        self.assertEqual(self.host.overlay.candidates.count(), 2)
        self.assertEqual(self.host._offered_candidates, self.host.controller.pending.proposal["payload"]["candidates"])
        self.assertFalse(self.host.overlay.candidates.isHidden())
        self.assertFalse(self.host.overlay.choose.isHidden())
        self.assertEqual(self.host.editor.toPlainText(), self.original)
        self.assertEqual(self.host.send_count, 0)
        self.writes.assert_not_called()
        self.assertEqual(self.outcomes(), [])

    def test_same_id_ready_cannot_promote_displayed_ambiguity(self):
        request = self.ambiguous()
        offered = list(self.host._offered_candidates)
        reads_before = self.reads.call_count
        self.host.controller.receive(self.proposal(request))
        self.assertEqual(self.host.controller.state, State.SELECTION)
        self.assertEqual(self.host._offered_candidates, offered)
        self.assertEqual(self.host.overlay.candidates.count(), 2)
        self.assertEqual(self.reads.call_count, reads_before)
        self.writes.assert_not_called()
        self.assertEqual(self.outcomes(), [])

    def test_select_signal_only_sets_target_and_cancels_without_request_or_write(self):
        request = self.ambiguous()
        submissions = self.host.backend._sequence
        target = self.choose_japanese()
        self.assertEqual(self.host.explicit_target, target)
        self.assertEqual(self.host.backend._sequence, submissions)
        self.assertEqual(self.host.controller.version, 1)
        self.assertEqual(self.host.controller.pending.request["request_id"], request["request_id"])
        self.assertTrue(self.host.controller.pending.terminal)
        self.assertIsNone(self.host._candidate_request_id)
        self.assertEqual(self.host._offered_candidates, [])
        self.assertEqual(self.host.overlay.candidates.count(), 0)
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(self.outcomes(), ["cancelled"])
        self.assertEqual(self.host.editor.toPlainText(), self.original)
        self.writes.assert_not_called()

    def test_new_begin_request_recaptures_and_matches_target_before_replacement(self):
        first = self.ambiguous()
        target = self.choose_japanese()
        self.focus_editor()
        self.host.editor.setPlainText("选择后重新读取的完整草稿")
        self.host.begin_request()
        second = self.host.controller.pending.request
        self.assertNotEqual(second["request_id"], first["request_id"])
        self.assertEqual(second["payload"]["draft_version"], first["payload"]["draft_version"] + 1)
        self.assertNotEqual(second["payload"]["original_text_sha256"], first["payload"]["original_text_sha256"])
        self.assertEqual(second["payload"]["original_text"], "选择后重新读取的完整草稿")
        self.assertEqual(second["payload"]["explicit_target"], target)
        self.assertEqual(self.writes.call_count, 0)
        self.host.tick()
        self.assertEqual(self.host.editor.toPlainText(), "C_SELECTED_TRANSLATION")
        self.assertEqual(self.writes.call_count, 1)
        self.assertEqual(self.outcomes(), ["cancelled", "applied"])
        self.assertEqual(self.host.send_count, 0)

    def test_unknown_or_mismatched_candidate_target_is_rejected(self):
        first = self.ambiguous()
        for target in ({"message_id": "fake", "language": "ja"},
                       {"message_id": "mock-ja", "language": "en"}):
            self.host.select_target(target)
            self.assertIsNone(self.host.explicit_target)
            self.assertEqual(self.host._candidate_request_id, first["request_id"])
            self.assertFalse(self.host.controller.pending.terminal)
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(self.outcomes(), [])
        self.writes.assert_not_called()

    def test_new_request_clears_old_batch_before_any_new_candidate_arrives(self):
        first = self.ambiguous()
        self.host.delay.setValue(60)
        self.host.begin_request()
        second = self.host.controller.pending.request
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertIsNone(self.host._candidate_request_id)
        self.host.select_target({"message_id": "mock-ja", "language": "ja"})
        self.assertIsNone(self.host.explicit_target)
        self.assertEqual(self.host.controller.pending.request, second)
        self.assertFalse(self.host.controller.pending.terminal)
        self.assertEqual(self.host.controller.state, State.WAITING)
        self.assertEqual(self.host.overlay.candidates.count(), 0)
        self.writes.assert_not_called()

    def test_consumed_candidate_batch_cannot_be_selected_again(self):
        self.ambiguous()
        selected = self.choose_japanese()
        self.host.select_target({"message_id": "mock-en", "language": "en"})
        self.assertEqual(self.host.explicit_target, selected)
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(self.outcomes(), ["cancelled"])
        self.writes.assert_not_called()

    def test_new_request_target_mismatch_still_fails_local_validation(self):
        request = self.selected_waiting_request()
        self.host.controller.receive(self.proposal(request, target={"message_id": "mock-en", "author_hint": "Alex", "language": "en"}))
        self.assertEqual(self.host.editor.toPlainText(), self.original)
        self.assertEqual(self.outcomes(), ["cancelled", "cancelled"])
        self.assertIn("explicit target", self.events()[-1]["payload"]["reason"])
        self.writes.assert_not_called()

    def test_new_request_hash_mismatch_cannot_use_selection_as_permission(self):
        request = self.selected_waiting_request()
        self.host.controller.receive(self.proposal(request, original_text_sha256="0" * 64))
        self.assertEqual(self.host.editor.toPlainText(), self.original)
        self.assertEqual(self.outcomes(), ["cancelled", "cancelled"])
        self.assertIn("original_text_sha256 mismatch", self.events()[-1]["payload"]["reason"])
        self.writes.assert_not_called()

    def test_edit_during_selected_new_request_preserves_new_input_when_ready_arrives(self):
        request = self.selected_waiting_request()
        self.host.editor.insertPlainText("新的用户编辑")
        expected = self.host.editor.toPlainText()
        self.host.tick()
        self.host.controller.receive(self.proposal(request))
        self.assertEqual(self.host.editor.toPlainText(), expected)
        self.assertEqual(self.outcomes(), ["cancelled", "cancelled"])
        self.writes.assert_not_called()
        self.assertEqual(self.host.send_count, 0)

    def test_focus_switch_during_selected_new_request_rejects_ready_after_return(self):
        request = self.selected_waiting_request()
        self.host.interactive.setChecked(True)
        self.host.overlay.activateWindow()
        self.app.processEvents()
        self.assertIs(QApplication.activeWindow(), self.host.overlay)
        self.host.tick()
        self.focus_editor()
        self.host.controller.receive(self.proposal(request))
        self.assertEqual(self.host.editor.toPlainText(), self.original)
        self.assertEqual(self.outcomes(), ["cancelled", "cancelled"])
        self.writes.assert_not_called()

    def test_chat_display_updates_association_without_focus_read_write_or_request(self):
        self.ambiguous()
        self.focus_editor()
        focused = QApplication.focusWidget()
        active = QApplication.activeWindow()
        reads_before = self.reads.call_count
        events_before = self.events()
        state_before = self.host.controller.state
        count_before = self.host.overlay.messages.count()
        for revision, status in enumerate(("ready", "failed"), 2):
            payload = {"source_message_id": "c-chat-only", "source_revision": revision,
                       "translated_text": "只显示的公屏译文" if status == "ready" else None,
                       "target_language": "zh-CN", "detected_source_language": "en", "status": status,
                       "author": "Casey", "original_text": "Original chat only"}
            if status == "failed":
                payload["error"] = {"code": "chat_failure", "message": "Display this error"}
            event = new_event("chat.translated", self.host.args.session, None, payload)
            self.host.controller.receive(event)
            self.app.processEvents()
            self.assertIs(QApplication.focusWidget(), focused)
            self.assertIs(QApplication.activeWindow(), active)
        self.assertEqual(self.host.overlay.messages.count(), count_before + 1)
        latest = self.host.overlay.messages.item(self.host.overlay.messages.count() - 1).text()
        self.assertIn("Casey", latest)
        self.assertIn("c-chat-only / r3", latest)
        self.assertIn("Original chat only", latest)
        self.assertEqual(self.reads.call_count, reads_before)
        self.writes.assert_not_called()
        self.assertEqual(self.events(), events_before)
        self.assertEqual(self.host.controller.state, state_before)
        self.assertEqual(self.host.editor.toPlainText(), self.original)
        self.assertEqual(self.host.send_count, 0)


if __name__ == "__main__":
    unittest.main()
