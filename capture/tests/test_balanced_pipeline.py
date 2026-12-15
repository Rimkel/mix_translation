"""Exercise the real sampling, layout, cache and delivery paths with synthetic OCR."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import unittest
from unittest.mock import Mock, patch

import numpy as np

from chat_capture.api import CaptureConfig, CaptureSession, live_ocr_mode
from chat_capture.cli import main
from chat_capture.models import OCRBox
from chat_capture.sampling import SamplingGate


def at(second):
    return f"2026-12-15T10:00:{second:02d}+08:00"


WEAK = OCRBox("xZ", (2, 2, 26, 18), .23)


class BalancedTests(unittest.TestCase):
    def test_compatibility_and_defaults(self):
        self.assertEqual(CaptureConfig().ocr_mode, "full")
        self.assertEqual(live_ocr_mode(.25), "full")
        self.assertEqual(live_ocr_mode(2, 4), "full")
        self.assertEqual(live_ocr_mode(2), "balanced")
        with self.assertRaises(ValueError):
            CaptureConfig(ocr_mode="typo")
        with CaptureSession() as session:
            self.assertEqual(len(session.process_boxes([WEAK], at(0), source="ocr").events), 1)
        with CaptureSession(CaptureConfig(ocr_mode="balanced")) as session:
            self.assertEqual(len(session.process_boxes([WEAK], at(0), source="fixture").events), 1)
        with CaptureSession(CaptureConfig(ocr_mode="balanced", confirm_weak=False)) as session:
            self.assertEqual(len(session.process_boxes([WEAK], at(0), source="ocr").events), 1)

    def test_invalid_input_does_not_advance_confirmation(self):
        with CaptureSession(CaptureConfig(ocr_mode="balanced")) as session:
            self.assertFalse(session.process_boxes([WEAK], at(1), source="ocr").events)
            for stamp, source in ((at(0), "ocr"), (at(2), "bad")):
                with self.assertRaises(ValueError):
                    session.process_boxes([], stamp, source=source)
            self.assertTrue(session.confirmation_pending)
            self.assertEqual(len(session.process_boxes([WEAK], at(2), source="ocr").events), 1)
            self.assertEqual(session.stability_stats["confirmed"], 1)

    def test_confirmation_obeys_cooldown_until_successful_ack(self):
        gate = SamplingGate(refresh_seconds=2, min_interval=.1)
        image = np.zeros((32, 64, 3), dtype=np.uint8)
        gate.ack(image, 0, confirm=True)
        self.assertEqual(gate.decide(image, .01)["reason"], "rate_limit")
        for t in (.2, .3):
            self.assertEqual(gate.decide(image, t)["reason"], "confirmation")
        gate.ack(image, .3)
        self.assertEqual(gate.decide(image, .5)["reason"], "unchanged")

    def test_cli_confirms_static_weak_text_then_reuses_only_exact_crop(self):
        engine = Mock()
        engine.recognize.return_value = [WEAK]
        output, errors = io.StringIO(), io.StringIO()
        # A moving background outside the selected chat must not trigger inference.
        images = [np.zeros((64, 100, 3), dtype=np.uint8) for _ in range(4)]
        images[2][:, 70:] = 255
        frames = [{"image": "mock.png", "captured_at": at(sec)} for sec in (0, 1, 2, 3)]
        metrics = io.StringIO()
        crop = dict(left=0, top=0, width=64, height=32)
        with (patch("chat_capture.ocr.RapidCPU", return_value=engine) as constructor,
              patch("chat_capture.ocr.read_image", side_effect=images),
              patch("chat_capture.cli.load_json", side_effect=[crop, {"frames": frames}]),
              patch("chat_capture.cli._open_output", side_effect=[output, metrics]),
              redirect_stdout(output), redirect_stderr(errors)):
            status = main(["replay", "manifest.json", "--ocr-mode", "balanced", "--sampling", "adaptive",
                           "--region", "region.json", "--metrics", "metrics.jsonl"])
        self.assertEqual(status, 0, errors.getvalue())
        constructor.assert_called_once_with(None, languages=("base",), balanced=True)
        self.assertEqual(engine.recognize.call_count, 2)
        item = json.loads(output.getvalue())
        self.assertEqual(item["payload"]["captured_at"], at(1))
        rows = [json.loads(line) for line in metrics.getvalue().splitlines()]
        self.assertEqual([row["sampling"]["reason"] for row in rows[:-1]],
                         ["initial", "confirmation", "unchanged", "periodic_refresh"])
        self.assertTrue(rows[3]["ocr_reused"])
        self.assertEqual(rows[-1]["reused_frames"], 1)
        self.assertEqual(rows[-1]["ocr_calls"], 2)
        self.assertEqual(rows[-1]["stability"]["confirmed"], 1)
