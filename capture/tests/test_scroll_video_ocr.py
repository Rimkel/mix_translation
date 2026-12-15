"""Opt-in fresh CPU OCR on video-derived small-text scroll frames."""
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unicodedata
import unittest
from uuid import uuid4

from chat_capture.evaluation import evaluate_tracking, summarize_events


ROOT = Path(__file__).resolve().parents[1]


def equivalent(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


class ScrollVideoOCRTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1", "opt-in fresh CPU OCR on synthetic video frames")
    def test_small_multilingual_scroll_has_twenty_distinct_chat_messages(self):
        directory = (ROOT/".tmp"/f"scroll-video-{uuid4().hex}").resolve()
        directory.mkdir(parents=True)
        try:
            manifest_path = ROOT/"samples/scroll-video/manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            trace_path, metrics_path = directory/"trace.jsonl", directory/"metrics.jsonl"
            result = subprocess.run(
                [sys.executable, str(ROOT/"run.py"), "replay", str(manifest_path),
                 "--ocr-languages", "base,ko", "--trace", str(trace_path), "--metrics", str(metrics_path)],
                capture_output=True, encoding="utf-8", timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(result.stdout.startswith("\ufeff"))
            events = [json.loads(line) for line in result.stdout.splitlines()]
            stats = summarize_events(events, manifest)
            self.assertEqual(stats["events"], 20, stats)
            self.assertEqual(stats["unique_messages"], 20, stats)
            self.assertEqual(stats["correction_events"], 0, stats)
            self.assertEqual(stats["duplicate_event_ids"], 0, stats)
            expected = {}
            for frame in manifest["frames"]:
                for message in frame["messages"]:
                    expected[message["logical_id"]] = message["raw_text"]
            # This checks content preservation without pretending whitespace or
            # width substitutions are literal OCR matches. Exact metrics remain
            # available separately in stats/metrics and the validation record.
            self.assertEqual(Counter(map(equivalent, expected.values())),
                             Counter(equivalent(item["payload"]["raw_text"]) for item in events))
            ok_ids = {item["payload"]["message_id"] for item in events if item["payload"]["raw_text"] == "OK"}
            self.assertEqual(len(ok_ids), 2)
            long_messages = [item["payload"]["raw_text"] for item in events if "我去看后面" in item["payload"]["raw_text"]]
            self.assertEqual(len(long_messages), 1)
            self.assertIn("\n", long_messages[0])
            self.assertNotIn("그", [item["payload"]["raw_text"] for item in events])
            self.assertTrue(all(item["payload"]["source"] == "ocr" for item in events))
            trace = [json.loads(line) for line in trace_path.read_text(encoding="utf-8").splitlines()]
            evaluation = evaluate_tracking(trace, manifest)
            self.assertEqual(evaluation["matched_observations"], 128, evaluation)
            for field in ("missing_observations", "extra_observations", "id_switches", "identity_merges"):
                self.assertEqual(evaluation[field], 0, evaluation)
            self.assertEqual([frame["exported_events"] for frame in trace], [1]*20)
            self.assertTrue(all(frame["ocr_calls"] == 1 for frame in trace))
        finally:
            self.assertEqual(directory.parent, (ROOT/".tmp").resolve())
            shutil.rmtree(directory)


if __name__ == "__main__":
    unittest.main()
