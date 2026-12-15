"""Offline analytics checks. Synthetic data only, no OCR or model calls."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import unittest
from uuid import uuid4

from integration.analyze_latency import analyze, main


def observation(number=1, *, revision=1, session="private-session"):
    return {"schema_version": "1.0", "type": "chat.observed", "session_id": session,
            "created_at": "2026-11-01T01:00:01+08:00",
            "payload": {"message_id": f"private-message-{number}", "revision": revision,
                        "captured_at": "2026-10-31T17:00:00Z", "raw_text": "private-聊天",
                        "author_hint": "private-author"}}


def translation(source, second, status="ready"):
    return {"schema_version": "1.0", "type": "chat.translated", "session_id": source["session_id"],
            "created_at": f"2026-10-31T17:00:{second:02d}Z",
            "payload": {"source_message_id": source["payload"]["message_id"],
                        "source_revision": source["payload"]["revision"], "status": status,
                        "translated_text": "private-result" if status == "ready" else None}}


class LatencyReportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1] / ".test-tmp" / uuid4().hex
        self.root.mkdir(parents=True)

    def tearDown(self):
        for item in self.root.iterdir():
            item.unlink()
        self.root.rmdir()

    def journal(self, name, rows):
        (self.root / name).write_bytes(b"".join(
            (json.dumps(row, ensure_ascii=False).encode() if not isinstance(row, bytes) else row) + b"\n"
            for row in rows))

    def test_correlates_sessions_and_revisions_before_counting_first_reply(self):
        a, b, c = observation(), observation(revision=2), observation(session="another-session")
        self.journal("observed.jsonl", [a, a, b, c])
        self.journal("translated.jsonl", [
            translation(c, 3), translation(b, 6, "failed"), translation(b, 8),
            translation(observation(revision=3), 10), translation(observation(session="other"), 12),
        ])
        report = analyze(self.root)
        self.assertEqual(report["counts"], {"observed": 3, "matched": 2, "ready": 1, "failed": 1,
                                            "without_translation": 1, "unmatched_translations": 2})
        self.assertEqual(report["journals"]["observed"]["duplicate_revisions"], 1)
        self.assertEqual(report["journals"]["translated"]["duplicate_revisions"], 1)
        self.assertEqual(report["capture_to_observed"]["p50_s"], 1)
        self.assertEqual(report["capture_to_translated"]["p95_s"], 6)
        self.assertEqual(report["downstream_backlog_proxy"]["fraction"], .5)

    def test_windows_use_observation_order_and_threshold_is_inclusive(self):
        events = [observation(index) for index in range(20)]
        self.journal("observed.jsonl", events)
        self.journal("translated.jsonl", [translation(events[n], n + 1) for n in reversed(range(20))])
        report = analyze(self.root, backlog_seconds=19)
        stats = report["observed_to_translated"]
        self.assertEqual([stats[k] for k in ("p50_s", "p95_s", "first10_p50_s", "last10_p50_s")],
                         [9, 18, 4, 14])
        self.assertEqual(report["downstream_backlog_proxy"]["fraction"], .05)

    def test_invalid_or_negative_times_are_excluded_only_for_affected_stages(self):
        a, b, c = observation(), observation(2), observation(3)
        b["created_at"] = "2026-10-31T17:00:01"  # Missing timezone.
        c["payload"].pop("captured_at")
        self.journal("observed.jsonl", [a, b, c, b"\xff", b'{"type":"duplicate","type":"chat.observed"}',
                                        observation(4, revision=True)])
        self.journal("translated.jsonl", [translation(a, 0), translation(b, 4), translation(c, 5)])
        report = analyze(self.root)
        self.assertEqual(report["journals"]["observed"]["invalid_rows"], 3)
        self.assertEqual(report["capture_to_observed"]["missing_or_invalid_time"], 2)
        self.assertEqual(report["observed_to_translated"]["negative_time"], 1)
        self.assertEqual(report["observed_to_translated"]["samples"], 1)
        self.assertEqual(report["capture_to_translated"]["samples"], 2)
        self.assertEqual(report["capture_to_translated"]["p50_s"], 0)
        self.assertEqual(report["counts"]["matched"], 3)

    def test_no_translation_journal_does_not_claim_zero_latency(self):
        self.journal("observed.jsonl", [observation()])
        report = analyze(self.root)
        self.assertTrue(report["journals"]["translated"]["missing_file"])
        self.assertEqual(report["counts"]["without_translation"], 1)
        self.assertIsNone(report["capture_to_translated"]["p50_s"])
        self.assertIsNone(report["downstream_backlog_proxy"]["fraction"])
        self.assertNotIn("bridge_timings", report)

    def test_optional_timing_summary_excludes_non_numeric_negative_and_corrupt_rows(self):
        self.journal("observed.jsonl", [observation()])
        row = {"journal_ms": 1.2, "queue_wait_ms": 50, "post_ms": 100}
        self.journal("bridge-timings.jsonl", [
            row, {**row, "post_ms": 500, "queue_wait_ms": 0, "batch_size": 2}, {**row, "journal_ms": True},
            {**row, "post_ms": float("inf")}, {**row, "post_ms": -1}, b"{"])
        summary = analyze(self.root)["bridge_timings"]
        self.assertEqual((summary["samples"], summary["invalid_rows"]), (2, 4))
        self.assertEqual(summary["journal_ms"]["p50"], 1.2)
        self.assertEqual(summary["queue_wait_ms"]["p50"], 0)
        self.assertEqual(summary["post_ms"]["p95"], 500)
        self.assertEqual(summary["events_by_batch_size"], {1: 1, 2: 1, 3: 0})

    def test_cli_sanitizes_output_and_errors(self):
        self.journal("observed.jsonl", [observation(), b"private-broken-json"])
        self.journal("translated.jsonl", [translation(observation(), 2)])
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main([str(self.root)]), 0)
            self.assertEqual(main([str(self.root / "private-not-a-run")]), 2)
            self.assertEqual(main([str(self.root), "--backlog-seconds", "nan"]), 2)
        self.assertNotIn("private", out.getvalue() + err.getvalue())
        self.assertNotIn(self.root.name, out.getvalue() + err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["counts"]["matched"], 1)

    def test_replay_times_exclude_old_clocks_cold_ocr_and_cached_frames(self):
        self.journal("observed.jsonl", [observation()])
        self.journal("translated.jsonl", [translation(observation(), 2)])
        self.journal("run.json", [{"source": "replay"}])
        row = {"record_type": "frame", "source": "ocr", "ocr_calls": 1, "image": "private-image",
               "timings_ms": {"ocr_ms": 120}}
        self.journal("ocr-metrics.jsonl", [
            {**row, "timings_ms": {"ocr_ms": 900}}, {**row, "ocr_calls": 0, "ocr_reused": True},
            {**row, "confirmation_pending": True}, {**row, "timings_ms": {"ocr_ms": 200}},
            {"record_type": "sample"}, {**row, "timings_ms": {"ocr_ms": -1}},
            {"record_type": "summary", "live": {"overwritten_frames": 3, "private": "private"}}])
        report = analyze(self.root)
        self.assertIsNone(report["capture_to_observed"])
        self.assertIsNone(report["capture_to_translated"])
        self.assertEqual(report["observed_to_translated"]["samples"], 1)
        self.assertNotIn("private", json.dumps(report))
        self.assertEqual(report["ocr_timings"], {
            "calls": 3, "reused_frames": 1, "frames_pending_confirmation": 1,
            "first_ocr_ms": 900, "invalid_rows": 1, "overwritten_frames": 3,
            "warm_ocr_ms": {"samples": 2, "p50": 120, "p95": 200},
        })


if __name__ == "__main__":
    unittest.main()
