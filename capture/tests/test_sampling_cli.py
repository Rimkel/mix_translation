"""Sampling entry-point validation; mocked OCR is pipeline-only evidence."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from chat_capture.cli import main
from chat_capture.models import OCRBox

ROOT = Path(__file__).resolve().parents[1]


class SamplingCLITests(unittest.TestCase):
    def invoke(self, *args):
        return subprocess.run([sys.executable, str(ROOT/"run.py"), *map(str, args)],
                              capture_output=True, encoding="utf-8", timeout=10)

    def test_invalid_sampling_options_fail_before_opening_missing_region(self):
        for flag, value in (("--refresh-seconds", "0"), ("--refresh-seconds", "nan"),
                            ("--ocr-interval", "-1"), ("--ocr-interval", "3"),
                            ("--pixel-threshold", "0"), ("--pixel-threshold", "256"),
                            ("--change-ratio", "0"), ("--change-ratio", "nan"),
                            ("--tile-size", "3"), ("--tile-ratio", "0")):
            with self.subTest(flag=flag, value=value):
                result = self.invoke("live", "--region", ROOT/"missing-region.json", flag, value)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn("ValueError", result.stderr)

    def test_fixture_cannot_claim_pixel_sampling_without_images(self):
        result = self.invoke("fixture", ROOT/"samples/fixture_boxes.jsonl", "--sampling", "adaptive")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("requires pixels", result.stderr)

    def test_skipped_replay_trace_does_not_invent_ocr_or_visible_tracks(self):
        directory = (ROOT/".tmp"/f"sampling-cli-{uuid4().hex}").resolve()
        directory.mkdir(parents=True)
        try:
            engine = Mock()
            engine.recognize.return_value = [OCRBox("synthetic pipeline text", (10, 10, 210, 30), 0.99)]
            stdout, stderr = io.StringIO(), io.StringIO()
            trace = directory/"trace.jsonl"
            with patch("chat_capture.ocr.RapidCPU", return_value=engine), redirect_stdout(stdout), redirect_stderr(stderr):
                status = main(["replay", str(ROOT/"samples/d/manifest.json"), "--sampling", "adaptive",
                               "--trace", str(trace)])
            self.assertEqual(status, 0, stderr.getvalue())
            self.assertEqual(engine.recognize.call_count, 8)
            events = [json.loads(line) for line in stdout.getvalue().splitlines()]
            self.assertEqual(len(events), 1)
            rows = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
            skipped = [row for row in rows if row["record_type"] == "sample"]
            self.assertEqual(len(skipped), 6)
            for row in skipped:
                self.assertEqual(row["ocr_calls"], 0)
                self.assertNotIn("observations", row)
                self.assertNotIn("tracking_records", row)
        finally:
            self.assertTrue(directory.is_relative_to((ROOT/".tmp").resolve()))
            shutil.rmtree(directory)


if __name__ == "__main__":
    unittest.main()
