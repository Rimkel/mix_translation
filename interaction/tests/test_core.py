"""Race and authority tests without a desktop, service, clipboard or sleeps."""
import copy
import unittest
from unittest.mock import Mock

from desktop_interaction.core import Controller, Snapshot, State, UnsafeInput
from desktop_interaction.protocol import new_event, text_sha256


class FakeClock:
    def __init__(self):
        self.now = 10.0

    def __call__(self):
        return self.now


class FakeAdapter:
    """Models a verified input control with an independent input activity epoch."""
    def __init__(self, text="  大家好  "):
        self.text = text
        self.window = "hwnd:11/pid:22/thread:33"
        self.control = "draft-1"
        self.activity = 0
        self.focused = True
        self.composing = False
        self.read_error = None
        self.replace_error = None
        self.corrupt_write = False
        self.replace_calls = []
        self.copies = []
        self.reads = 0

    def snapshot(self):
        return Snapshot(self.text, self.window, self.control, self.activity)

    def read(self):
        self.reads += 1
        if self.read_error:
            raise UnsafeInput(self.read_error)
        if not self.focused:
            raise UnsafeInput("focus_changed")
        if self.composing:
            raise UnsafeInput("ime_composing")
        return self.snapshot()

    def replace(self, expected, text):
        current = self.read()
        if current != expected:
            raise UnsafeInput("snapshot_changed")
        if self.replace_error:
            raise UnsafeInput(self.replace_error)
        self.replace_calls.append((expected, text))
        self.text = text
        self.activity += 1
        written = self.snapshot()
        if self.corrupt_write:
            # Simulate input racing after the write but before verification.
            self.text += "USER NEW INPUT"
            self.activity += 1
        return written

    def copy(self, text):
        self.copies.append(text)

    def edit(self, text):
        self.text = text
        self.activity += 1

    def focus(self, value):
        self.focused = value
        self.activity += 1


class ManualBackend:
    """Retains callbacks after cancel to model a transport's in-flight responses."""
    def __init__(self):
        self.requests = []
        self.callbacks = {}
        self.cancelled = []
        self.submit_error = None

    def submit(self, event, callback):
        if self.submit_error:
            raise OSError(self.submit_error)
        self.requests.append(copy.deepcopy(event))
        self.callbacks[event["request_id"]] = callback

    def cancel(self, request_id):
        self.cancelled.append(request_id)

    def poll(self):
        pass

    def proposal(self, request, text="Hello, everyone!", **fields):
        p = request["payload"]
        payload = {
            "draft_id": p["draft_id"], "draft_version": p["draft_version"],
            "original_text_sha256": p["original_text_sha256"], "status": "ready",
            "translated_text": text,
            "target": {"message_id": None, "author_hint": None, "language": "en"},
            "evidence_message_ids": [], "context_version": "test-1",
        }
        payload.update(fields)
        return new_event("draft.proposed", request["session_id"], request["request_id"], payload)


class ControllerSafetyTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.adapter = FakeAdapter()
        self.backend = ManualBackend()
        self.emitted, self.notices, self.chats = [], [], []
        self.controller = Controller(self.adapter, self.backend, clock=self.clock,
                                     timeout=3.0, emit=self.emitted.append,
                                     notify=self.notices.append, display_chat=self.chats.append)

    def request(self):
        return self.controller.request()

    def deliver(self, request, **fields):
        event = self.backend.proposal(request, **fields)
        self.backend.callbacks[request["request_id"]](event)
        return event

    def outcomes(self):
        return [e["payload"]["outcome"] for e in self.emitted if e["type"] == "draft.result"]

    def test_preview_is_immutable_until_one_explicit_commit_and_restore(self):
        original = self.adapter.text
        request = self.controller.request(preview=True)
        self.deliver(request, text="first")
        self.deliver(request, text="duplicate")
        self.assertEqual(self.controller.state, State.REVIEW)
        self.assertEqual(self.adapter.text, original)
        self.assertEqual(self.outcomes(), [])
        self.assertTrue(self.controller.confirm_preview())
        self.assertFalse(self.controller.confirm_preview())
        self.assertEqual(self.adapter.text, "first")
        self.assertEqual(self.outcomes(), ["applied"])
        self.assertTrue(self.controller.restore())
        self.assertEqual(self.adapter.text, original)

    def test_confirmation_window_starts_on_preview_and_expires_after_30_seconds(self):
        request = self.controller.request(preview=True)
        self.clock.now += 2
        self.deliver(request)
        self.clock.now += 29
        self.controller.tick()
        self.assertEqual(self.controller.state, State.REVIEW)
        self.clock.now += 1
        self.assertFalse(self.controller.confirm_preview())
        self.assertFalse(self.controller.pending.preview_buffer.pending)
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["cancelled"])

    def test_edit_even_to_same_text_cancels_preview_before_confirmation(self):
        request = self.controller.request(preview=True)
        self.deliver(request)
        self.adapter.edit(self.adapter.text)
        self.assertFalse(self.controller.confirm_preview())
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["cancelled"])

    def test_new_request_and_focus_change_revoke_previous_preview(self):
        old = self.controller.request(preview=True)
        self.deliver(old)
        buffer = self.controller.pending.preview_buffer
        new = self.controller.request(preview=True)
        self.assertFalse(buffer.pending)
        self.deliver(old)
        self.assertFalse(self.controller.confirm_preview())
        self.deliver(new)
        self.adapter.focus(False)
        self.controller.tick()
        self.assertFalse(self.controller.confirm_preview())
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["cancelled", "cancelled"])

    def test_control_characters_never_make_a_ready_preview(self):
        for output in ("a\rb", "a\tb", "\u2028", "   "):
            request = self.controller.request(preview=True)
            self.deliver(request, text=output)
            self.assertFalse(self.controller.confirm_preview())
            self.assertTrue(self.controller.pending.terminal)
        self.assertEqual(self.adapter.replace_calls, [])

    def test_fixed_translation_roundtrip_keeps_exact_original_and_no_sent_state(self):
        original = self.adapter.text
        request = self.request()
        self.assertEqual(request["payload"]["original_text"], original)
        self.assertEqual(request["payload"]["original_text_sha256"], text_sha256(original))
        self.deliver(request)
        self.assertEqual(self.adapter.text, "Hello, everyone!")
        self.assertEqual(self.controller.recovery.original, original)
        self.assertEqual(self.outcomes(), ["applied"])
        self.assertEqual(self.emitted[-1]["payload"]["reason"], "replacement_verified_not_sent")
        self.assertTrue(self.controller.restore())
        self.assertEqual(self.adapter.text, original)

    def test_cancel_rejects_late_matching_response(self):
        original = self.adapter.text
        request = self.request()
        self.controller.cancel()
        self.deliver(request)
        self.assertEqual(self.adapter.text, original)
        self.assertEqual(self.outcomes(), ["cancelled"])
        self.assertEqual(self.adapter.replace_calls, [])

    def test_superseded_request_out_of_order_cannot_write(self):
        first = self.request()
        self.adapter.edit("新草稿")
        second = self.request()
        self.assertGreater(second["payload"]["draft_version"], first["payload"]["draft_version"])
        self.deliver(first, text="OLD")
        self.assertEqual(self.adapter.text, "新草稿")
        self.deliver(second, text="NEW")
        self.deliver(first, text="OLD")
        self.assertEqual(self.adapter.text, "NEW")
        self.assertEqual(len(self.adapter.replace_calls), 1)
        self.assertEqual(self.outcomes(), ["cancelled", "applied"])

    def test_repeated_hotkey_versions_same_draft_and_only_new_request_applies(self):
        first, second = self.request(), self.request()
        self.assertEqual(first["payload"]["draft_id"], second["payload"]["draft_id"])
        self.assertEqual(second["payload"]["draft_version"], first["payload"]["draft_version"] + 1)
        self.deliver(first)
        self.assertEqual(self.adapter.replace_calls, [])
        self.deliver(second)
        self.assertEqual(len(self.adapter.replace_calls), 1)

    def test_new_hotkey_press_revokes_old_request_before_release(self):
        original = self.adapter.text
        request = self.request()
        self.controller.waiting_release()
        self.assertEqual(self.controller.state, State.RELEASE)
        self.assertEqual(self.outcomes(), ["cancelled"])
        self.assertEqual(self.emitted[-1]["payload"]["reason"], "superseded_by_hotkey")
        self.assertEqual(len(self.backend.requests), 1)
        self.deliver(request, text="old response while new hotkey held")
        self.assertEqual(self.controller.state, State.RELEASE)
        self.assertEqual(self.adapter.text, original)
        self.assertEqual(self.adapter.replace_calls, [])
        released_request = self.request()
        self.deliver(released_request, text="new response after release")
        self.assertEqual(self.adapter.text, "new response after release")
        self.assertEqual(self.outcomes(), ["cancelled", "applied"])

    def test_duplicate_ready_event_writes_only_once(self):
        request = self.request()
        response = self.deliver(request)
        self.controller.receive(response)
        self.assertEqual(len(self.adapter.replace_calls), 1)
        self.assertEqual(self.outcomes(), ["applied"])

    def test_hash_mismatch_never_writes(self):
        request = self.request()
        self.deliver(request, original_text_sha256="0" * 64)
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["cancelled"])
        self.assertIn("original_text_sha256 mismatch", self.emitted[-1]["payload"]["reason"])

    def test_stale_version_never_writes(self):
        request = self.request()
        self.deliver(request, draft_version=request["payload"]["draft_version"] + 1)
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["cancelled"])

    def test_other_session_never_mutates_current_request(self):
        request = self.request()
        response = self.backend.proposal(request)
        response["session_id"] = "another-session"
        self.controller.receive(response)
        self.assertEqual(self.controller.state, State.WAITING)
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), [])

    def test_focus_change_while_waiting_cancels(self):
        request = self.request()
        self.adapter.focus(False)
        self.controller.tick()
        self.deliver(request)
        self.assertEqual(self.outcomes(), ["cancelled"])
        self.assertEqual(self.adapter.replace_calls, [])

    def test_focus_away_then_back_between_ticks_is_detected(self):
        request = self.request()
        self.adapter.focus(False)
        self.adapter.focus(True)
        self.deliver(request)
        self.assertEqual(self.outcomes(), ["cancelled"])
        self.assertEqual(self.adapter.replace_calls, [])

    def test_edit_then_undo_to_identical_text_still_invalidates(self):
        original = self.adapter.text
        request = self.request()
        self.adapter.edit(original + "a")
        self.adapter.edit(original)
        self.deliver(request)
        self.assertEqual(self.adapter.text, original)
        self.assertEqual(self.outcomes(), ["cancelled"])
        self.assertEqual(self.adapter.replace_calls, [])

    def test_changed_control_or_window_identity_is_rejected(self):
        for field in ("window", "control"):
            with self.subTest(field=field):
                self.setUp()
                request = self.request()
                setattr(self.adapter, field, "OTHER")
                self.deliver(request)
                self.assertEqual(self.adapter.replace_calls, [])
                self.assertEqual(self.outcomes(), ["cancelled"])

    def test_timeout_tick_and_response_at_deadline_do_not_write(self):
        for use_tick in (True, False):
            with self.subTest(use_tick=use_tick):
                self.setUp()
                request = self.request()
                self.clock.now += 3.0
                if use_tick:
                    self.controller.tick()
                self.deliver(request)
                self.assertEqual(self.adapter.replace_calls, [])
                self.assertEqual(self.outcomes(), ["cancelled"])

    def test_multiline_and_submit_control_characters_are_manual_only(self):
        for character in ("\r", "\n", "\x85", "\u2028", "\u2029", "\x00"):
            for in_original in (False, True):
                with self.subTest(character=repr(character), in_original=in_original):
                    self.setUp()
                    if in_original:
                        self.adapter.text = "原文" + character + "行二"
                    request = self.request()
                    self.deliver(request, text="safe" if in_original else "line1" + character + "line2")
                    self.assertEqual(self.adapter.replace_calls, [])
                    self.assertEqual(self.outcomes(), ["manual_required"])

    def test_chat_translation_is_display_only_even_during_active_request(self):
        self.request()
        reads = self.adapter.reads
        event = new_event("chat.translated", "demo-001", None, {
            "source_message_id": "message-1", "source_revision": 0,
            "translated_text": "这绝不应进入草稿", "target_language": "zh-CN",
            "detected_source_language": "en", "status": "ready",
        })
        self.controller.receive(event)
        self.assertEqual(self.chats, [event])
        self.assertEqual(self.adapter.reads, reads)
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), [])

    def test_read_failure_preserves_original_and_emits_no_request(self):
        for reason in ("copy_not_fresh", "not_configured", "permission_denied"):
            with self.subTest(reason=reason):
                self.adapter.read_error = reason
                original = self.adapter.text
                self.assertIsNone(self.request())
                self.assertEqual(self.adapter.text, original)
                self.assertEqual(self.backend.requests, [])
                self.assertEqual(self.emitted, [])

    def test_composition_during_read_or_wait_blocks_replacement(self):
        self.adapter.composing = True
        self.assertIsNone(self.request())
        self.adapter.composing = False
        request = self.request()
        self.adapter.composing = True
        self.deliver(request)
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["cancelled"])

    def test_transport_submit_failure_is_terminal_without_writing(self):
        self.backend.submit_error = "offline"
        self.request()
        self.assertEqual(self.outcomes(), ["failed"])
        self.assertEqual(self.adapter.replace_calls, [])

    def test_ambiguous_proposal_requires_new_explicit_target_request(self):
        request = self.request()
        self.deliver(request, status="needs_selection", target=None, candidates=[
            {"message_id": "en-1", "author_hint": "Alex", "language": "en"},
            {"message_id": "ja-1", "author_hint": "Hana", "language": "ja"},
        ])
        self.assertEqual(self.controller.state, State.SELECTION)
        self.assertEqual(self.adapter.replace_calls, [])
        explicit = {"message_id": "ja-1", "language": "ja"}
        new_request = self.controller.request(explicit)
        self.assertEqual(new_request["payload"]["explicit_target"], explicit)
        self.deliver(new_request, target={"message_id": "ja-1", "author_hint": "Hana", "language": "ja"})
        self.assertEqual(self.outcomes(), ["cancelled", "applied"])

    def test_ready_cannot_override_explicit_target(self):
        request = self.controller.request({"message_id": "ja-1", "language": "ja"})
        self.deliver(request)
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["cancelled"])

    def test_write_verification_failure_retains_texts_without_unsafe_rollback(self):
        original = self.adapter.text
        request = self.request()
        self.adapter.corrupt_write = True
        self.deliver(request)
        self.assertEqual(self.outcomes(), ["manual_required"])
        self.assertIn("USER NEW INPUT", self.adapter.text)
        self.assertEqual(self.controller.recovery.original, original)
        self.assertEqual(self.controller.recovery.translated, "Hello, everyone!")
        self.assertFalse(self.controller.restore())
        self.assertEqual(len(self.adapter.replace_calls), 1)

    def test_restore_refuses_user_edits_including_undo(self):
        request = self.request()
        self.deliver(request)
        translation = self.adapter.text
        self.adapter.edit(translation + "x")
        self.adapter.edit(translation)
        self.assertFalse(self.controller.restore())
        self.assertEqual(self.adapter.text, translation)
        self.assertEqual(len(self.adapter.replace_calls), 1)

    def test_explicit_copy_is_available_after_manual_required(self):
        request = self.request()
        self.deliver(request, text="one\ntwo")
        self.assertTrue(self.controller.copy_translation())
        self.assertEqual(self.adapter.copies, ["one\ntwo"])
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["manual_required", "copied"])
        self.assertEqual(self.emitted[-1]["payload"]["reason"], "explicit_manual_copy_after_completion")
        self.assertEqual(self.emitted[-1]["request_id"], request["request_id"])

    def test_copy_after_apply_records_actual_copy_without_rewriting_applied(self):
        request = self.request()
        self.deliver(request)
        applied_result = copy.deepcopy(self.emitted[-1])
        self.assertTrue(self.controller.copy_translation())
        self.assertEqual(self.outcomes(), ["applied", "copied"])
        self.assertEqual(self.emitted[-2], applied_result)
        self.assertEqual(self.emitted[-1]["request_id"], request["request_id"])
        self.assertEqual(self.emitted[-1]["payload"]["reason"], "explicit_manual_copy_after_completion")
        self.assertEqual(self.adapter.copies, ["Hello, everyone!"])
        self.assertEqual(len(self.adapter.replace_calls), 1)

    def test_copy_failure_after_applied_does_not_export_copied(self):
        request = self.request()
        self.deliver(request)
        applied_result = copy.deepcopy(self.emitted[-1])
        self.adapter.copy = Mock(side_effect=OSError("clipboard locked"))
        self.assertFalse(self.controller.copy_translation())
        self.assertEqual(self.outcomes(), ["applied"])
        self.assertEqual(self.emitted[-1], applied_result)
        self.assertEqual(self.adapter.text, "Hello, everyone!")

    def test_failed_backend_never_writes(self):
        request = self.request()
        self.deliver(request, status="failed", target=None, translated_text=None,
                     error={"code": "service_offline", "message": "offline"})
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["failed"])

    def test_empty_ready_translation_is_blocked_without_erasing_original(self):
        original = self.adapter.text
        request = self.request()
        self.deliver(request, text="")
        self.assertEqual(self.adapter.text, original)
        self.assertEqual(self.adapter.replace_calls, [])
        self.assertEqual(self.outcomes(), ["manual_required"])
        self.assertEqual(self.emitted[-1]["payload"]["reason"], "empty_translation_blocked")

    def test_cancel_transport_exception_does_not_preserve_write_authority(self):
        request = self.request()
        self.backend.cancel = Mock(side_effect=OSError("cancel disconnected"))
        self.controller.cancel()
        self.deliver(request)
        self.assertEqual(self.outcomes(), ["cancelled"])
        self.assertTrue(self.controller.pending.terminal)
        self.assertEqual(self.adapter.replace_calls, [])

    def test_poll_transport_exception_terminates_without_writing(self):
        request = self.request()
        self.backend.poll = Mock(side_effect=OSError("poll disconnected"))
        self.controller.tick()
        self.deliver(request)
        self.assertEqual(self.outcomes(), ["failed"])
        self.assertIn("transport_poll_failed", self.emitted[-1]["payload"]["reason"])
        self.assertEqual(self.adapter.replace_calls, [])

    def test_copy_exception_does_not_report_copied_or_change_original(self):
        original = self.adapter.text
        request = self.request()
        self.deliver(request, text="one\ntwo")
        self.adapter.copy = Mock(side_effect=OSError("clipboard busy"))
        self.assertFalse(self.controller.copy_translation())
        self.assertEqual(self.adapter.text, original)
        self.assertEqual(self.outcomes(), ["manual_required"])
        self.assertTrue(any("clipboard busy" in notice for notice in self.notices))


if __name__ == "__main__":
    unittest.main()
