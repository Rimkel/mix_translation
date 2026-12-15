import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "run.py"


def invoke(*args):
    return subprocess.run([sys.executable, str(RUN), *map(str, args)],
                          capture_output=True, encoding="utf-8")


class CLITests(unittest.TestCase):
    def test_fixture_stdout_is_only_valid_utf8_events(self):
        result = invoke("fixture", ROOT / "samples/fixture_boxes.jsonl")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stdout.startswith("\ufeff"))
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(events), 8)
        self.assertEqual(len({e["event_id"] for e in events}), 8)
        self.assertEqual(len({e["payload"]["message_id"] for e in events}), 8)
        self.assertEqual([e["payload"]["raw_text"] for e in events].count("OK"), 2)
        self.assertIn("frame=1 source=fixture boxes=7 messages=6 events=0", result.stderr)
        for e in events:
            self.assertEqual(e["schema_version"], "1.0")
            self.assertEqual(e["type"], "chat.observed")
            self.assertEqual(e["session_id"], "demo-001")
            self.assertIsNone(e["request_id"])
            self.assertEqual(e["payload"]["source"], "fixture")
            self.assertIn("+", e["created_at"][10:])
            self.assertIsNone(e["payload"]["author_hint"])

    def test_correction_has_same_message_and_new_event(self):
        result = invoke("fixture", ROOT / "samples/correction_boxes.jsonl", "--session-id", "custom-session")
        self.assertEqual(result.returncode, 0, result.stderr)
        a, b = map(json.loads, result.stdout.splitlines())
        self.assertEqual(a["payload"]["message_id"], b["payload"]["message_id"])
        self.assertNotEqual(a["event_id"], b["event_id"])
        self.assertEqual([a["payload"]["revision"], b["payload"]["revision"]], [1, 2])
        self.assertEqual(b["session_id"], "custom-session")

    def test_input_error_keeps_stdout_clean(self):
        result = invoke("fixture", ROOT / "samples/does-not-exist.jsonl")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("capture error:", result.stderr)

    def test_output_is_not_overwritten(self):
        original = (ROOT / "samples/correction_boxes.jsonl").read_bytes()
        result = invoke("fixture", ROOT / "samples/fixture_boxes.jsonl", "--output", ROOT / "samples/correction_boxes.jsonl")
        self.assertEqual(result.returncode, 1)
        self.assertEqual((ROOT / "samples/correction_boxes.jsonl").read_bytes(), original)

    def test_trace_cannot_use_stdout(self):
        result = invoke("fixture", ROOT / "samples/fixture_boxes.jsonl", "--trace", "-")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")

    def test_invalid_scale(self):
        result = invoke("image", ROOT / "samples/frame_001.png", "--scale", "nan")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")

    def test_invalid_tracking_limits_fail_with_clean_stdout(self):
        for option, value in (("--max-missed-frames", "-1"), ("--max-missed-frames", "121"),
                              ("--max-gap-seconds", "nan"), ("--max-gap-seconds", "0")):
            with self.subTest(option=option, value=value):
                result = invoke("fixture", ROOT / "samples/fixture_boxes.jsonl", option, value)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")

    def test_tracking_stats_require_annotations(self):
        result = invoke("stats", ROOT / "samples/correction_boxes.jsonl", "--trace", ROOT / "samples/fixture_boxes.jsonl")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("requires --expected", result.stderr)

    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1", "opt-in real CPU OCR; fixtures do not verify OCR")
    def test_real_image_ocr(self):
        result = invoke("image", ROOT / "samples/frame_001.png")
        self.assertEqual(result.returncode, 0, result.stderr)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(events), 6)
        self.assertTrue(all(e["payload"]["source"] == "ocr" for e in events))
        texts = [e["payload"]["raw_text"] for e in events]
        self.assertIn("Alice: Meet at the north gate.", texts)
        self.assertEqual(texts.count("OK"), 2)
        self.assertTrue(any("こんにちは" in text for text in texts))
        self.assertTrue(any("我准备好了" in text for text in texts))


if __name__ == "__main__":
    unittest.main()
