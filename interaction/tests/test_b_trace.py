"""Missing late delivery or a misleading final state must fail the verifier."""
import copy
import importlib.util
from pathlib import Path
import unittest


path = Path(__file__).resolve().parents[1] / "verification" / "verify_b_trace.py"
spec = importlib.util.spec_from_file_location("verify_b_trace", path)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


def trace(scenario):
    rows = []

    def add(kind, request="old", version=1, text="draft", foreground=10, **data):
        rows.append({"trace_version": 1, "sequence": len(rows) + 1,
                     "created_at": "2026-10-31T04:30:00+08:00", "monotonic": len(rows),
                     "kind": kind, "data": data,
                     "snapshot": {"text": text, "host_hwnd": 10, "foreground_hwnd": foreground,
                                  "send_count": 0, "request_id": request, "draft_version": version}})

    def result(request, outcome, reason, **kwargs):
        add("result", request=request, event={"type": "draft.result", "request_id": request,
            "payload": {"outcome": outcome, "reason": reason}}, **kwargs)

    def inbound(request, text="draft", version=1, snapshot_request=None):
        add("inbound", request=snapshot_request or request, version=version, text=text, event={"type": "draft.proposed",
            "request_id": request, "payload": {"status": "ready", "translated_text": request + " translation"}})

    add("snapshot")
    if scenario in ("switch", "timeout"):
        reason = "configured_host_input_not_focused" if scenario == "switch" else "timeout"
        result("old", "cancelled", reason, foreground=99 if scenario == "switch" else 10)
        inbound("old", text="NEW draft")
        add("ignored", text="NEW draft", request_id="old", reason="no_active_request")
        add("snapshot", text="NEW draft")
    else:
        result("old", "cancelled", "superseded_by_hotkey")
        add("snapshot", request="new", version=2)
        if scenario == "repeat":
            inbound("old", version=2, snapshot_request="new")
            add("ignored", request="new", version=2, request_id="old", reason="request_id_mismatch")
        inbound("new", version=2)
        result("new", "applied", "replacement_verified_not_sent", version=2, text="NEW draft")
        if scenario == "out_of_order":
            inbound("old", version=2, text="NEW draft", snapshot_request="new")
            add("ignored", request="new", version=2, text="NEW draft", request_id="old", reason="no_active_request")
        add("snapshot", request="new", version=2, text="NEW draft")
    return rows


class TraceVerificationTests(unittest.TestCase):
    def test_all_four_complete_evidence_patterns_pass(self):
        for scenario in verifier.SCENARIOS:
            with self.subTest(scenario=scenario):
                report = verifier.summarize(trace(scenario), scenario, "NEW draft")
                self.assertTrue(report["passed"])
                self.assertEqual(report["late_ready_deliveries"], 1)

    def test_cancellation_without_late_response_is_not_sufficient(self):
        rows = trace("timeout")
        rows = [row for row in rows if row["kind"] not in ("inbound", "ignored")]
        for index, row in enumerate(rows):
            row["sequence"] = index + 1
        with self.assertRaisesRegex(ValueError, "actually arrived"):
            verifier.summarize(rows, "timeout", "NEW draft")

    def test_nonzero_send_counter_is_a_failure(self):
        rows = trace("repeat")
        rows[2]["snapshot"]["send_count"] = 1
        with self.assertRaisesRegex(ValueError, "send occurred"):
            verifier.summarize(rows, "repeat", "NEW draft")

    def test_final_draft_must_match_exactly(self):
        with self.assertRaisesRegex(ValueError, "Final draft"):
            verifier.summarize(trace("repeat"), "repeat", "NEW draft ")

    def test_ignore_decision_must_not_modify_draft(self):
        rows = trace("timeout")
        rows[3]["snapshot"]["text"] = "STALE overwrite"
        with self.assertRaisesRegex(ValueError, "changed the draft"):
            verifier.summarize(rows, "timeout", "NEW draft")

    def test_editing_final_text_only_after_late_response_is_not_proof(self):
        for scenario in ("switch", "timeout", "out_of_order"):
            with self.subTest(scenario=scenario):
                rows = trace(scenario)
                for index, row in enumerate(rows):
                    if row["kind"] == "inbound" and row["data"]["event"]["request_id"] == "old":
                        row["snapshot"]["text"] = "draft before later user edit"
                        rows[index + 1]["snapshot"]["text"] = row["snapshot"]["text"]
                with self.assertRaisesRegex(ValueError, "did not exist before"):
                    verifier.summarize(rows, scenario, "NEW draft")

    def test_switch_needs_native_foreground_change(self):
        rows = trace("switch")
        for row in rows:
            row["snapshot"]["foreground_hwnd"] = 10
        with self.assertRaisesRegex(ValueError, "No real switch"):
            verifier.summarize(rows, "switch", "NEW draft")

    def test_out_of_order_requires_reversed_actual_delivery(self):
        rows = trace("repeat")
        for index, row in enumerate(rows):
            if row["kind"] == "inbound" and row["data"]["event"]["request_id"] == "old":
                row["snapshot"]["text"] = "NEW draft"
                rows[index + 1]["snapshot"]["text"] = "NEW draft"
        with self.assertRaisesRegex(ValueError, "reverse order"):
            verifier.summarize(rows, "out_of_order", "NEW draft")

    def test_sequence_reset_or_missing_record_is_rejected(self):
        rows = trace("timeout")
        rows[-1]["sequence"] = 1
        with self.assertRaisesRegex(ValueError, "uninterrupted"):
            verifier.summarize(rows, "timeout", "NEW draft")

    def test_old_applied_result_is_rejected(self):
        rows = trace("repeat")
        rows[1]["data"]["event"]["payload"]["outcome"] = "applied"
        # Keep a cancellation to make the unsafe applied record independently visible.
        duplicate = copy.deepcopy(rows[1])
        duplicate["data"]["event"]["payload"] = {"outcome": "cancelled", "reason": "superseded_by_hotkey"}
        rows.insert(2, duplicate)
        for index, row in enumerate(rows):
            row["sequence"] = index + 1
            row["monotonic"] = index
        with self.assertRaisesRegex(ValueError, "obsolete request was applied"):
            verifier.summarize(rows, "repeat", "NEW draft")


if __name__ == "__main__":
    unittest.main()
