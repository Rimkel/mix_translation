"""Language-option validation and metadata wiring; mocked OCR is not recognition evidence."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from chat_capture.cli import main
from chat_capture.models import OCRBox


ROOT = Path(__file__).resolve().parents[1]


class OCRLanguagesCLITests(unittest.TestCase):
    def test_invalid_profiles_fail_before_camera_or_output_open(self):
        for languages in ("", "ko,,ru", "base,unknown"):
            result = subprocess.run(
                [sys.executable, str(ROOT/"run.py"), "live", "--region", "missing.json",
                 "--ocr-languages", languages], capture_output=True, encoding="utf-8", timeout=10)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertIn("OCR languages", result.stderr)
            self.assertNotIn("DXcam", result.stderr)

    def test_fixture_rejects_options_that_would_claim_extra_ocr(self):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            status = main(["fixture", str(ROOT/"samples/fixture_boxes.jsonl"),
                           "--ocr-languages", "ko,ru"])
        self.assertEqual(status, 1)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("does not execute OCR", errors.getvalue())

    def test_profiles_reach_recognizer_without_changing_event_protocol(self):
        engine = Mock()
        engine.last_stats = {"profiles": ["base", "ko", "ru"], "recognition_ms": {"ko": 0.1}}
        engine.recognize.return_value = [OCRBox("민수: 안녕", (10, 10, 100, 30), 0.9)]
        output, errors = io.StringIO(), io.StringIO()
        with patch("chat_capture.ocr.RapidCPU", return_value=engine) as constructor, \
                redirect_stdout(output), redirect_stderr(errors):
            status = main(["image", str(ROOT/"samples/frame_001.png"),
                           "--ocr-languages", "ru,base,ko,ru"])
        self.assertEqual(status, 0, errors.getvalue())
        constructor.assert_called_once_with(None, languages=("base", "ko", "ru"))
        record, = map(json.loads, output.getvalue().splitlines())
        self.assertEqual(record["payload"]["raw_text"], "민수: 안녕")
        self.assertEqual(record["payload"]["source"], "ocr")
        self.assertIsNone(record["payload"]["author_hint"])
        self.assertNotIn("language", record["payload"])

    def test_prepare_command_prints_json_only_without_camera(self):
        output, errors = io.StringIO(), io.StringIO()
        report = {"languages": ["ko", "ru"], "models": []}
        with patch("chat_capture.ocr_models.prepare_models", return_value=report) as prepare, \
                redirect_stdout(output), redirect_stderr(errors):
            status = main(["prepare-models", "--ocr-languages", "ru,ko"])
        self.assertEqual(status, 0, errors.getvalue())
        prepare.assert_called_once_with(("ko", "ru"), None)
        self.assertEqual(json.loads(output.getvalue()), report)


if __name__ == "__main__":
    unittest.main()
