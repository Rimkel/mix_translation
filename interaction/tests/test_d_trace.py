"""D's verifier rejects missing wire/late-ready/capability proof; no desktop I/O."""
import copy
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import unittest

from desktop_interaction.backend import MockBackend
from desktop_interaction.protocol import new_event, text_sha256


_path = Path(__file__).resolve().parents[1] / "verification" / "verify_d_trace.py"
_spec = importlib.util.spec_from_file_location("verify_d_trace_tests", _path)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)


def make_evidence():
    binding = {"hwnd": 1234, "pid": 24, "process_path": r"C:\Windows\System32\notepad.exe",
               "runtime_id": [42, 100], "control_hwnd": 100, "control_class": "Edit", "can_write": True}
    window = "WindowIdentity(hwnd=1234, process_id=24, thread_id=28)"

    def request(session, rid, version, text, draft):
        return new_event("draft.requested", session, rid, {
            "draft_id": draft, "draft_version": version, "original_text": text,
            "original_text_sha256": text_sha256(text), "native_language": "zh-CN",
            "context_cutoff": None, "explicit_target": None,
        })

    def proposal(request, text):
        replies = []
        backend = MockBackend(translated_text=text)
        backend.submit(request, replies.append)
        backend.poll()
        return replies[0]

    def outcome(request, value):
        return new_event("draft.result", request["session_id"], request["request_id"], {
            "draft_id": request["payload"]["draft_id"], "draft_version": request["payload"]["draft_version"],
            "outcome": value, "reason": "replacement_verified_not_sent" if value == "applied" else "draft_focus_or_activity_changed",
        })

    def snapshot(text, state="idle", activity=3):
        return {"foreground_hwnd": binding["hwnd"], "binding": copy.deepcopy(binding),
                "last_verified": None if text is None else {"text": text, "window": window,
                                                           "control": "uia:42:100", "activity": activity},
                "state": state}

    def row(rows, kind, data, text, state="idle", activity=3):
        rows.append({"trace_version": 1, "sequence": len(rows) + 1,
                     "created_at": datetime.now(timezone.utc).isoformat(), "monotonic": len(rows) + 1.0,
                     "kind": kind, "data": data, "snapshot": snapshot(text, state, activity)})

    def trace_start(original):
        rows = []
        row(rows, "uia_capabilities", {"binding": copy.deepcopy(binding), "can_read": True,
                                       "can_write": True, "composition_idle": True,
                                       "read_pattern": "ValuePattern", "text": original}, None)
        capture = snapshot(original)["last_verified"]
        row(rows, "uia_probe", {"binding": copy.deepcopy(binding), "snapshot": capture}, original)
        return rows

    one = request("d-main", "main-1", 1, "D_NOTEPAD_ORIGINAL", "draft-main")
    two = request("d-main", "main-2", 2, "D_NOTEPAD_ORIGINAL", "draft-main")
    three = request("d-main", "main-3", 3, "xHTTP_UIA_v2", "draft-main")
    late = request("d-late", "late-1", 1, "xyHTTP_UIA_v2", "draft-late")
    proposals = [proposal(req, text) for req, text in zip((one, two, three, late),
                                                        ("HTTP_UIA_v1", "HTTP_UIA_v2", "HTTP_UIA_v3", "HTTP_UIA_v1"))]
    results = [outcome(req, value) for req, value in zip((one, two, three, late),
                                                       ("applied", "applied", "cancelled", "cancelled"))]
    events = [one, results[0], two, results[1], three, results[2]]
    late_events = [late, results[3]]
    wire = [one, proposals[0], results[0], two, proposals[1], results[1],
            three, results[2], proposals[2], late, results[3], proposals[3]]
    rows = trace_start("D_NOTEPAD_ORIGINAL")
    row(rows, "inbound", {"event": proposals[0]}, "D_NOTEPAD_ORIGINAL", "waiting_proposal")
    row(rows, "result", {"event": results[0]}, "HTTP_UIA_v1", "finished")
    row(rows, "inbound", {"event": proposals[1]}, "D_NOTEPAD_ORIGINAL", "waiting_proposal")
    row(rows, "result", {"event": results[1]}, "HTTP_UIA_v2", "finished")
    row(rows, "result", {"event": results[2]}, "xyHTTP_UIA_v2", "finished", 7)
    failure = new_event("draft.proposed", three["session_id"], three["request_id"], {
        "draft_id": "draft-main", "draft_version": 3,
        "original_text_sha256": three["payload"]["original_text_sha256"],
        "status": "failed", "translated_text": None, "target": None,
        "evidence_message_ids": [], "context_version": None,
        "error": {"code": "http_timeout", "message": "HTTP backend timed out"},
    })
    row(rows, "inbound", {"event": failure}, "xyHTTP_UIA_v2", "finished", 7)
    row(rows, "ignored", {"request_id": three["request_id"], "reason": "no_active_request"}, "xyHTTP_UIA_v2", "finished", 7)
    late_rows = trace_start("xyHTTP_UIA_v2")
    results[3]["payload"]["reason"] = "uia_read_changed_or_incomplete"
    row(late_rows, "result", {"event": results[3]}, "xyHTTP_UIA_v2", "finished", 7)
    row(late_rows, "inbound", {"event": proposals[3]}, "xyHTTP_UIA_v2", "finished", 7)
    row(late_rows, "ignored", {"request_id": late["request_id"], "reason": "no_active_request"}, "xyHTTP_UIA_v2", "finished", 7)
    row(late_rows, "uia_capabilities", {"binding": copy.deepcopy(binding), "can_read": True,
                                       "can_write": True, "composition_idle": True,
                                       "read_pattern": "ValuePattern", "text": "xyzHTTP_UIA_v2"}, "xyHTTP_UIA_v2", "finished", 7)
    final_capture = snapshot("xyzHTTP_UIA_v2", "finished", 9)["last_verified"]
    row(late_rows, "uia_probe", {"binding": copy.deepcopy(binding), "snapshot": final_capture}, "xyzHTTP_UIA_v2", "finished", 9)
    return {"trace": rows, "events": events, "wire": wire, "late_trace": late_rows,
            "late_events": late_events, "expected_final": "xyzHTTP_UIA_v2"}


class DTraceTests(unittest.TestCase):
    def setUp(self):
        self.evidence = make_evidence()

    def verify(self):
        return _module.summarize(**self.evidence)

    def test_complete_two_session_proof_is_explicitly_simulated(self):
        report = self.verify()
        self.assertTrue(report["passed"])
        self.assertTrue(report["simulated_peer"])
        self.assertFalse(report["java_connected"])
        self.assertTrue(report["network_timeout_observed"])
        self.assertTrue(report["real_late_ready_received_and_ignored"])
        self.assertEqual(report["wire_event_count"], 12)
        self.assertFalse(report["send_counter_available"])
        self.assertNotIn("send_count", report)
        self.assertFalse(report["restoration_keypress_count_proven"])
        self.assertTrue(report["restoration_corroborated_by_fresh_original"])
        self.assertTrue(report["late_final_proven_by_post_response_probe"])
        self.assertFalse(report["before_ready_full_text_proven_by_machine_log"])

    def test_missing_wire_result_is_rejected(self):
        self.evidence["wire"].pop(2)
        with self.assertRaisesRegex(ValueError, "missing or changed"):
            self.verify()

    def test_wrong_wire_hash_does_not_pass_local_association(self):
        self.evidence["wire"][1]["payload"]["original_text_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "mismatch"):
            self.verify()

    def test_old_cancelled_request_cannot_be_applied(self):
        self.evidence["events"][5]["payload"]["outcome"] = "applied"
        with self.assertRaisesRegex(ValueError, "Only main requests"):
            self.verify()

    def test_late_ready_is_required_at_client_not_only_on_server(self):
        self.evidence["late_trace"] = self.evidence["late_trace"][:3]
        with self.assertRaisesRegex(ValueError, "No real matching ready"):
            self.verify()

    def test_capability_unknown_is_not_idle_or_write_permission(self):
        for field in ("can_read", "can_write", "composition_idle"):
            with self.subTest(field=field):
                self.evidence = make_evidence()
                self.evidence["trace"][0]["data"][field] = None
                with self.assertRaises(ValueError):
                    self.verify()

    def test_timeout_failure_must_not_be_mislabeled_real_ready(self):
        self.evidence["trace"][7]["data"]["event"] = self.evidence["wire"][8]
        with self.assertRaisesRegex(ValueError, "actual post-cancellation HTTP timeout"):
            self.verify()

    def test_ignored_late_response_must_not_change_full_text(self):
        self.evidence["late_trace"][-3]["snapshot"]["last_verified"]["text"] = "HTTP_UIA_v1"
        with self.assertRaisesRegex(ValueError, "Ignoring a response changed"):
            self.verify()

    def test_changed_window_or_control_is_rejected(self):
        self.evidence["late_trace"][-1]["snapshot"]["binding"]["runtime_id"] = [42, 101]
        with self.assertRaisesRegex(ValueError, "process/control changed"):
            self.verify()

    def test_probe_full_read_must_match_first_request(self):
        self.evidence["trace"][1]["data"]["snapshot"]["text"] = "cached other draft"
        with self.assertRaisesRegex(ValueError, "full original text"):
            self.verify()

    def test_restoration_is_only_corroborated_if_original_was_freshly_reread(self):
        changed = self.evidence["events"][2]
        changed["payload"]["original_text"] = "HTTP_UIA_v1"
        changed["payload"]["original_text_sha256"] = text_sha256("HTTP_UIA_v1")
        self.evidence["wire"][4]["payload"]["original_text_sha256"] = changed["payload"]["original_text_sha256"]
        with self.assertRaisesRegex(ValueError, "restoration"):
            self.verify()

    def test_complete_acceptance_rejects_missing_second_session(self):
        self.evidence["late_trace"] = None
        self.evidence["late_events"] = None
        with self.assertRaisesRegex(ValueError, "separate real late-ready"):
            self.verify()

    def test_last_verified_cache_cannot_replace_a_post_response_fresh_probe(self):
        self.evidence["late_trace"].pop()
        with self.assertRaisesRegex(ValueError, "post-response fresh"):
            self.verify()


if __name__ == "__main__":
    unittest.main()
