"""Offline checks of the OCR benchmark. No model, screen or network access."""
from contextlib import redirect_stdout
import importlib.util
from io import StringIO
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


TOOL = Path(__file__).resolve().parents[1] / "tools" / "benchmark_ocr.py"
spec = importlib.util.spec_from_file_location("benchmark_ocr", TOOL)
benchmark = importlib.util.module_from_spec(spec)
spec.loader.exec_module(benchmark)


class BenchmarkTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1", "opt-in balanced OCR with real models")
    def test_balanced_scroll_preserves_all_logical_messages(self):
        report = benchmark.benchmark("scroll-video", "balanced")
        self.assertEqual(report["tracking"]["matched_observations"], 128)
        for key in ("missing_observations", "extra_observations", "id_switches", "identity_merges"):
            self.assertEqual(report["tracking"][key], 0, key)
        self.assertEqual(report["final_text"]["observed"], 20)
        self.assertEqual(report["final_text"]["nfkc_ignore_whitespace_matches"], 20)

    def test_cold_frame_excluded_and_missing_timings_not_zero_filled(self):
        self.assertEqual(benchmark.warm_stats([999, 10, None, 20]), {"samples": 2, "p50": 15, "p95": 19.5})
        self.assertEqual(benchmark.warm_stats([None, 8]), {"samples": 1, "p50": 8, "p95": 8})
        self.assertEqual(benchmark.warm_stats([100, None]), {"samples": 0, "p50": None, "p95": None})

    def test_final_scores_use_revisions_and_keep_identical_messages_distinct(self):
        def event(key, text, revision=1):
            return {"type": "chat.observed", "payload": {
                "message_id": key, "revision": revision, "raw_text": text,
            }}

        def message(key, text):
            return {"logical_id": key, "raw_text": text}

        manifest = {"frames": [
            {"messages": [message("a", "OK"), message("b", "OK"), message("c", "old")]},
            {"messages": [message("c", "new text"), message("d", "ABC")]},
        ]}
        events = [event(1, "OK"), event(2, "OK"), event(3, "newtext", 2), event(3, "old"),
                  event(4, "ＡＢＣ"), event(5, "OK")]
        self.assertEqual(benchmark.final_text_scores(events, manifest), {
            "events": 6, "observed": 5, "expected": 4, "exact_matches": 2,
            "ignore_whitespace_matches": 3, "nfkc_ignore_whitespace_matches": 4,
        })

    def test_cli_reads_selected_manifest_and_writes_summary_json_only(self):
        def frame(ms):
            return SimpleNamespace(
                ocr_reused=False,
                timings_ms={"ocr_ms": ms, "total_ms": ms + 1, "engine_init_ms": 0},
                events=[{"type": "chat.observed", "payload": {
                    "message_id": "hidden-id", "revision": 1, "raw_text": "hidden-content",
                }}],
            )

        stream = StringIO()
        with (patch.object(benchmark, "CaptureConfig", return_value=SimpleNamespace(scale=2, ocr_languages=("base",))) as config,
              patch.object(benchmark, "CaptureSession") as mock_session,
              patch.object(benchmark, "read_image", return_value=None),
              redirect_stdout(stream)):
            session = mock_session.return_value.__enter__.return_value
            session.ocr_stats = {}
            session.tracker.snapshot.return_value = []
            session.process_frame.side_effect = [frame(1000), frame(10), frame(30)]
            benchmark.main(["--scenario", "root", "--mode", "balanced"])

        config.assert_called_once_with(ocr_mode="balanced", ocr_languages=("base",))
        self.assertNotIn("hidden", stream.getvalue())
        result, = json.loads(stream.getvalue())["results"]
        self.assertEqual(result["first_frame_ms"]["ocr"], 1000)
        self.assertEqual(result["warm_ms"]["ocr"], {"samples": 2, "p50": 20, "p95": 29})
        self.assertIsNone(result["warm_ms"]["detection"]["p95"])
        self.assertEqual(result["warm_ms"]["process_cpu"]["samples"], 2)
        self.assertGreater(result["tracking"]["missing_observations"], 0)
        self.assertEqual(result["final_text"]["observed"], 1)
