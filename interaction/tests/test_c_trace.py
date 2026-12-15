"""C evidence verification, including negative cases; never controls desktop UI."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import unittest

from desktop_interaction.protocol import new_event, text_sha256


_verification = Path(__file__).resolve().parents[1] / "verification" / "verify_c_trace.py"
_spec = importlib.util.spec_from_file_location("verify_c_trace", _verification)
verify = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify)


def fixture():
    base = datetime(2026, 10, 31, tzinfo=timezone.utc)
    original, edited, translated = "  original draft  ", "C_LOCAL_EDIT", "C_v3"
    chosen = {"message_id": "en-candidate", "language": "en"}
    native = {"available": True, "visible": True, "layered": True, "transparent_input": True,
              "no_activate": True, "hit_test_available": True, "hit_passes_through": True}
    probe = {"passed": True, "foreground_before": 100, "foreground_after_show": 100,
             "layered": True, "transparent_input": True, "no_activate": True,
             "hit_test_passes_through": True, "interactive_accepts_input": True}

    def event(kind, request_id, payload, at):
        result = new_event(kind, "c-fixture", request_id, payload)
        result["created_at"] = (base + timedelta(seconds=at)).isoformat()
        return result

    def request(request_id, version, text, target, at):
        return event("draft.requested", request_id, {
            "draft_id": "draft-c", "draft_version": version, "original_text": text,
            "original_text_sha256": text_sha256(text), "native_language": "zh-CN",
            "context_cutoff": None, "explicit_target": target,
        }, at)

    first = request("first", 1, original, None, 10)
    second = request("second", 2, original, chosen, 16.5)
    final = request("final", 3, edited, chosen, 20.5)

    def proposal(request, status="ready", at=11):
        payload = {key: request["payload"][key] for key in ("draft_id", "draft_version", "original_text_sha256")}
        payload.update(status=status, translated_text=translated,
                       target={**chosen, "author_hint": "Alex"}, evidence_message_ids=[], context_version="ctx-1")
        if status == "needs_selection":
            payload.update(translated_text=None, target=None, candidates=[
                {**chosen, "author_hint": "Alex"},
                {"message_id": "ja-candidate", "language": "ja", "author_hint": "Hana"}])
        return event("draft.proposed", request["request_id"], payload, at)

    def result(request, outcome, reason, at):
        return event("draft.result", request["request_id"], {
            "draft_id": "draft-c", "draft_version": request["payload"]["draft_version"],
            "outcome": outcome, "reason": reason}, at)

    snap = {"text": original, "send_count": 0, "host_hwnd": 100, "foreground_hwnd": 100,
            "host_active": True, "input_focused": True, "request_id": None, "draft_version": None,
            "explicit_target": None,
            "overlay": {"geometry": {"x": 400, "y": 200, "width": 380, "height": 340},
                        "visible": True, "safe": True, "overlap": False, "interactive": False,
                        "transparent_input": True, "no_focus": True, "messages": [], "candidates": [],
                        "capture_regions": [{"x": 0, "y": 0, "width": 100, "height": 100}]},
            "overlay_native": native}
    rows = []

    def row(kind="snapshot", data=None):
        number = len(rows) + 1
        item = {"trace_version": 1, "sequence": number, "monotonic": number,
                "created_at": (base + timedelta(seconds=number)).isoformat(), "kind": kind,
                "data": deepcopy(data or {}), "snapshot": deepcopy(snap)}
        rows.append(item)
        return item

    row()
    for status in ("ready", "failed"):
        payload = {"source_message_id": f"c-chat-{status}", "source_revision": 1,
                   "translated_text": "public translation" if status == "ready" else None,
                   "target_language": "zh-CN", "detected_source_language": "en", "status": status,
                   "author": "chat author", "original_text": "public original"}
        if status == "failed":
            payload["error"] = {"code": "simulated", "message": "public failed"}
        chat = event("chat.translated", None, payload, len(rows) + 1)
        row("inbound", {"event": chat})
        snap["overlay"]["messages"].append(f"chat author · c-chat-{status}\npublic original\npublic {'translation' if status == 'ready' else 'failed'}")
        row("chat_displayed", {"event": chat})
    snap["overlay"].update(interactive=True, transparent_input=False, no_focus=False)
    row()
    snap["overlay"]["geometry"] = {"x": 500, "y": 300, "width": 420, "height": 360}
    row()
    snap["overlay"].update(interactive=False, transparent_input=True, no_focus=True)
    snap["passthrough_button_rect"] = {"x": 600, "y": 400, "width": 100, "height": 40}
    row("passthrough_clicked")
    snap["overlay"].update(visible=False, safe=False, overlap=True)
    snap["overlay"]["geometry"].update(x=10, y=10)
    row()
    snap["overlay"].update(visible=True, safe=True, overlap=False)
    snap["overlay"]["geometry"].update(x=500, y=300)
    row("overlay_repositioned")

    snap.update(request_id="first", draft_version=1)
    selection_proposal = proposal(first, "needs_selection")
    row("inbound", {"event": selection_proposal})
    row("candidates_offered", {"request_id": "first", "candidates": selection_proposal["payload"]["candidates"]})
    row("inbound", {"event": proposal(first, at=13)})
    row("ignored", {"request_id": "first", "reason": "selection_requires_new_request"})
    snap["explicit_target"] = chosen
    row("candidate_selected", {"source_request_id": "first", "target": chosen})
    first_result = result(first, "cancelled", "configured_host_input_not_focused", 16)
    row("result", {"event": first_result})
    snap.update(request_id="second", draft_version=2)
    row()
    snap["text"] = edited
    second_result = result(second, "cancelled", "draft_focus_or_activity_changed", 18)
    row("result", {"event": second_result})
    row("inbound", {"event": proposal(second, at=19)})
    row("ignored", {"request_id": "second", "reason": "no_active_request"})
    snap.update(request_id="final", draft_version=3)
    row()
    row("inbound", {"event": proposal(final, at=22)})
    snap["text"] = translated
    final_result = result(final, "applied", "replacement_verified_not_sent", 23)
    row("result", {"event": final_result})
    events = [first, first_result, second, second_result, final, final_result]
    return rows, events, probe


class CTraceTests(unittest.TestCase):
    def setUp(self):
        self.rows, self.events, self.probe = fixture()

    def check(self):
        return verify.summarize(self.rows, self.events, self.probe, "C_v3")

    def test_complete_c_evidence_passes(self):
        report = self.check()
        self.assertTrue(report["passed"])
        self.assertEqual(report["requests"], ["first", "second", "final"])
        self.assertEqual(report["selected_target"], {"message_id": "en-candidate", "language": "en"})
        self.assertTrue(report["passthrough_button_coverage_checked"])

    def test_any_visible_overlap_is_rejected(self):
        self.rows[0]["snapshot"]["overlay"]["geometry"].update(x=1, y=1)
        with self.assertRaisesRegex(ValueError, "Visible overlay overlaps"):
            self.check()

    def test_nonzero_send_is_rejected(self):
        self.rows[-1]["snapshot"]["send_count"] = 1
        with self.assertRaisesRegex(ValueError, "Send counter"):
            self.check()

    def test_missing_same_request_ready_rejection_is_not_proof(self):
        self.rows[13]["data"]["reason"] = "no_active_request"
        with self.assertRaisesRegex(ValueError, "immediately ignored"):
            self.check()

    def test_same_request_ready_promoted_to_applied_is_rejected(self):
        self.rows[13]["kind"] = "result"
        self.rows[13]["data"] = {"event": deepcopy(self.events[-1])}
        self.rows[13]["data"]["event"]["request_id"] = "first"
        with self.assertRaises(ValueError):
            self.check()

    def test_selected_candidate_cannot_create_a_request_or_write(self):
        self.rows[14]["snapshot"]["draft_version"] = 2
        with self.assertRaisesRegex(ValueError, "Selecting a candidate"):
            self.check()

    def test_chat_cannot_change_draft_or_steal_focus(self):
        for field, value in (("text", "wrong draft"), ("input_focused", False), ("foreground_hwnd", 999)):
            with self.subTest(field=field):
                self.rows, self.events, self.probe = fixture()
                self.rows[2]["snapshot"][field] = value
                with self.assertRaises(ValueError):
                    self.check()

    def test_cancelled_proposal_must_really_arrive_late(self):
        self.rows[18]["kind"] = "snapshot"
        self.rows[18]["data"] = {}
        with self.assertRaisesRegex(ValueError, "did not really arrive late"):
            self.check()

    def test_new_draft_must_exist_before_late_selected_ready(self):
        self.rows[18]["snapshot"]["text"] = "  original draft  "
        with self.assertRaisesRegex(ValueError, "did not precede"):
            self.check()

    def test_final_request_hash_and_chosen_target_are_validated(self):
        self.events[4]["payload"]["original_text_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.check()
        self.rows, self.events, self.probe = fixture()
        self.events[4]["payload"]["explicit_target"] = {"message_id": "other", "language": "ja"}
        with self.assertRaisesRegex(ValueError, "chosen target"):
            self.check()

    def test_probe_unknown_or_changed_foreground_is_rejected(self):
        self.probe["foreground_after_show"] = 999
        with self.assertRaisesRegex(ValueError, "changed or could not determine"):
            self.check()

    def test_uncovered_button_is_not_passthrough_click_proof(self):
        self.rows[7]["snapshot"]["passthrough_button_rect"]["x"] = -1000
        with self.assertRaisesRegex(ValueError, "not covered"):
            self.check()


if __name__ == "__main__":
    unittest.main()
