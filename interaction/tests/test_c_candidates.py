"""C's candidate authority boundary with real Controller and MockBackend.

No desktop, clipboard, network, or sleeps. A needs_selection request can never
be promoted by a later transport event; a fresh local request is mandatory.
"""
import copy
import unittest

from desktop_interaction.backend import MockBackend
from desktop_interaction.core import Controller, Snapshot, State, UnsafeInput
from desktop_interaction.protocol import new_event


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Input:
    def __init__(self):
        self.text = "C 的原始草稿"
        self.focused = True
        self.activity = 0
        self.reads = 0
        self.writes = []

    def read(self):
        self.reads += 1
        if not self.focused:
            raise UnsafeInput("focus_changed")
        return Snapshot(self.text, "configured-window", "configured-input", self.activity)

    def replace(self, expected, text):
        if self.read() != expected:
            raise UnsafeInput("snapshot_changed")
        self.text = text
        self.activity += 1
        self.writes.append(text)
        return self.read()

    def copy(self, text):
        raise AssertionError("Candidate selection cannot copy or paste")

    def edit(self, text):
        self.text = text
        self.activity += 1

    def focus(self, value):
        self.focused = value
        self.activity += 1


class Harness:
    def __init__(self):
        self.clock, self.input = Clock(), Input()
        self.events, self.notices, self.chats, self.audit = [], [], [], []
        self.backend = MockBackend(mode="ambiguous", translated_text="Selected target translation",
                                   delay=0, clock=self.clock, retain_cancelled=True)
        self.controller = Controller(self.input, self.backend, clock=self.clock, timeout=10,
                                     emit=self.events.append, notify=self.notices.append,
                                     display_chat=self.chats.append,
                                     audit=lambda kind, data: self.audit.append((kind, data)))

    def ambiguous(self):
        request = self.controller.request()
        self.controller.tick()
        assert self.controller.state == State.SELECTION
        return request

    def explicit_request(self):
        return self.controller.request({"message_id": "mock-ja", "language": "ja"})

    def proposal(self, request, *, status="ready", text="Injected translation", **changes):
        p = request["payload"]
        payload = {"draft_id": p["draft_id"], "draft_version": p["draft_version"],
                   "original_text_sha256": p["original_text_sha256"], "status": status,
                   "translated_text": text,
                   "target": {"message_id": "mock-ja", "author_hint": "Hana", "language": "ja"},
                   "evidence_message_ids": [], "context_version": "c-test"}
        if status == "needs_selection":
            payload.update(target=None, candidates=[{"message_id": "other-en", "author_hint": "Other", "language": "en"}])
        elif status == "failed":
            payload.update(target=None, translated_text=None, error={"code": "late_failure", "message": "late"})
        payload.update(changes)
        return new_event("draft.proposed", request["session_id"], request["request_id"], payload)

    def outcomes(self):
        return [e["payload"]["outcome"] for e in self.events if e["type"] == "draft.result"]


class CandidateAuthorityTests(unittest.TestCase):
    def test_empty_candidates_are_valid_but_never_confirmable(self):
        h = Harness()
        request = h.controller.request(preview=True)
        h.controller.receive(h.proposal(request, status="needs_selection", text=None, candidates=[]))
        self.assertEqual(h.controller.state, State.SELECTION)
        self.assertFalse(h.controller.confirm_preview())
        h.controller.receive(h.proposal(request))
        self.assertFalse(h.controller.confirm_preview())
        self.assertEqual(h.input.writes, [])

    def test_same_request_ready_after_needs_selection_cannot_promote_or_read_input(self):
        h = Harness()
        request = h.ambiguous()
        proposal = copy.deepcopy(h.controller.pending.proposal)
        reads = h.input.reads
        h.controller.receive(h.proposal(request))
        self.assertEqual(h.controller.state, State.SELECTION)
        self.assertTrue(h.controller.pending.selection_required)
        self.assertFalse(h.controller.pending.terminal)
        self.assertEqual(h.controller.pending.proposal, proposal)
        self.assertEqual(h.input.reads, reads)
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.outcomes(), [])
        self.assertEqual(h.audit[-1], ("ignored", {"request_id": request["request_id"], "reason": "selection_requires_new_request"}))

    def test_repeated_ambiguous_or_failed_events_do_not_replace_candidate_batch(self):
        h = Harness()
        request = h.ambiguous()
        offered = copy.deepcopy(h.controller.pending.proposal)
        for status in ("needs_selection", "failed", "ready"):
            h.controller.receive(h.proposal(request, status=status))
        self.assertEqual(h.controller.pending.proposal, offered)
        self.assertEqual(h.controller.state, State.SELECTION)
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.outcomes(), [])

    def test_private_apply_also_cannot_bypass_selection_gate(self):
        h = Harness()
        h.ambiguous()
        reads = h.input.reads
        h.controller._apply(h.controller.pending, "bypass attempt")
        self.assertEqual(h.input.reads, reads)
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.controller.state, State.SELECTION)

    def test_new_explicit_request_gets_fresh_version_hash_and_can_apply(self):
        h = Harness()
        first = h.ambiguous()
        h.input.edit("选择后实际重新读取的草稿")
        second = h.explicit_request()
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(second["payload"]["draft_version"], first["payload"]["draft_version"] + 1)
        self.assertNotEqual(second["payload"]["original_text_sha256"], first["payload"]["original_text_sha256"])
        self.assertEqual(second["payload"]["original_text"], "选择后实际重新读取的草稿")
        self.assertEqual(second["payload"]["explicit_target"], {"message_id": "mock-ja", "language": "ja"})
        self.assertFalse(h.controller.pending.selection_required)
        h.controller.tick()
        self.assertEqual(h.input.writes, ["Selected target translation"])
        self.assertEqual(h.outcomes(), ["cancelled", "applied"])

    def test_new_request_rejects_target_message_or_language_override(self):
        for target in ({"message_id": "different", "author_hint": "Hana", "language": "ja"},
                       {"message_id": "mock-ja", "author_hint": "Hana", "language": "en"}):
            with self.subTest(target=target):
                h = Harness()
                h.ambiguous()
                second = h.explicit_request()
                h.controller.receive(h.proposal(second, target=target))
                self.assertEqual(h.input.writes, [])
                self.assertEqual(h.outcomes(), ["cancelled", "cancelled"])
                self.assertIn("explicit target", h.events[-1]["payload"]["reason"])

    def test_edit_after_new_explicit_request_cancels_even_matching_ready(self):
        h = Harness()
        h.ambiguous()
        h.explicit_request()
        h.input.edit("选择后的新请求等待期间继续编辑")
        h.controller.tick()
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.input.text, "选择后的新请求等待期间继续编辑")
        self.assertEqual(h.outcomes(), ["cancelled", "cancelled"])

    def test_focus_away_and_back_after_new_explicit_request_cancels_ready(self):
        h = Harness()
        h.ambiguous()
        h.explicit_request()
        h.input.focus(False)
        h.input.focus(True)
        h.controller.tick()
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.outcomes(), ["cancelled", "cancelled"])

    def test_hash_mismatch_in_new_explicit_request_is_still_rejected(self):
        h = Harness()
        h.ambiguous()
        second = h.explicit_request()
        h.controller.receive(h.proposal(second, original_text_sha256="0" * 64))
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.outcomes(), ["cancelled", "cancelled"])
        self.assertIn("original_text_sha256 mismatch", h.events[-1]["payload"]["reason"])

    def test_old_request_ready_cannot_cancel_or_write_during_new_explicit_request(self):
        h = Harness()
        first = h.ambiguous()
        second = h.explicit_request()
        h.controller.receive(h.proposal(first, text="Old selected proposal"))
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.controller.state, State.WAITING)
        self.assertEqual(h.controller.pending.request, second)
        self.assertFalse(h.controller.pending.terminal)
        h.controller.tick()
        self.assertEqual(h.input.writes, ["Selected target translation"])
        h.controller.receive(h.proposal(first, text="Old selected proposal"))
        self.assertEqual(h.input.writes, ["Selected target translation"])

    def test_chat_ready_and_failed_only_display_in_every_candidate_phase(self):
        for phase in ("idle", "waiting", "selection", "applied"):
            with self.subTest(phase=phase):
                h = Harness()
                if phase == "waiting":
                    h.controller.request()
                elif phase in ("selection", "applied"):
                    h.ambiguous()
                    if phase == "applied":
                        h.explicit_request()
                        h.controller.tick()
                before = (h.input.reads, list(h.input.writes), h.input.text, h.controller.state,
                          h.controller.pending, list(h.events))
                for status in ("ready", "failed"):
                    payload = {"source_message_id": "chat-c", "source_revision": 1,
                               "translated_text": "公屏译文不能替换草稿" if status == "ready" else None,
                               "target_language": "zh-CN", "detected_source_language": "en", "status": status}
                    if status == "failed":
                        payload["error"] = {"code": "mock_chat_failed", "message": "display failure"}
                    event = new_event("chat.translated", "demo-001", None, payload)
                    h.controller.receive(event)
                    self.assertEqual(h.chats[-1], event)
                self.assertEqual((h.input.reads, h.input.writes, h.input.text, h.controller.state,
                                  h.controller.pending, h.events), before)


if __name__ == "__main__":
    unittest.main()
