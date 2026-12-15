"""Direct in-memory capture integration, with explicit synthetic-vs-real OCR evidence."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
from threading import Event, current_thread
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from chat_capture.api import CaptureConfig, CaptureSession, EventEmissionError, run_live
from chat_capture.adaptive import AdaptiveLiveFrames
from chat_capture.live import GracefulStop
from chat_capture.models import OCRBox
from chat_capture.region import build_region


ROOT = Path(__file__).resolve().parents[1]
TIME = "2026-11-04T10:00:00+08:00"
OUTPUT = {"backend": "dxcam", "device_idx": 0, "output_idx": 0,
          "width": 128, "height": 96, "output_name": "in-memory-test-output"}


def boxes():
    return [OCRBox("Alice: one", (2, 5, 98, 23), .98),
            OCRBox("OK", (2, 35, 40, 53), .99),
            OCRBox("OK", (2, 65, 40, 83), .99)]


@contextmanager
def fake_ocr(returned=None):
    engine = Mock()
    engine.last_stats = {}
    engine.recognize.return_value = returned if returned is not None else boxes()
    # Covers either a public module alias or a lazy import from the adapter,
    # without importing any real recognizer/model into this synthetic test.
    with patch("chat_capture.api.RapidCPU", return_value=engine, create=True), \
            patch("chat_capture.ocr.RapidCPU", return_value=engine):
        yield engine


class SyntheticSource:
    def __init__(self):
        self.info = dict(OUTPUT)
        self.closed = Event()
        self.threads = []
        self.calls = 0

    def __enter__(self):
        self.threads.append(current_thread().ident)
        return self

    def __exit__(self, *args):
        self.threads.append(current_thread().ident)
        self.closed.set()

    def grab(self, region):
        self.threads.append(current_thread().ident)
        self.calls += 1
        return np.zeros((96, 128, 3), dtype=np.uint8)


class FailingCloseSource(SyntheticSource):
    def __init__(self):
        super().__init__()
        self.cleanup_error = RuntimeError("synthetic source cleanup failed")

    def __exit__(self, *args):
        super().__exit__(*args)
        raise self.cleanup_error


class CaptureAPITests(unittest.TestCase):
    def region(self):
        return build_region({"left": 0, "top": 0, "width": 128, "height": 96}, OUTPUT)

    def test_box_pipeline_returns_protocol_events_without_file_access(self):
        with patch.object(Path, "open", side_effect=AssertionError("SDK must not open files")), \
                patch("builtins.open", side_effect=AssertionError("SDK must not open files")), \
                CaptureSession(CaptureConfig(session_id="memory-session")) as session:
            result = session.process_boxes(boxes(), TIME, frame_width=128)
            self.assertEqual(len(result.events), 3)
            self.assertIsInstance(result.events, tuple)
            self.assertEqual(len(result.boxes), 3)
            self.assertEqual(len(result.observations), 3)
            for event in result.events:
                self.assertEqual(event["type"], "chat.observed")
                self.assertEqual(event["schema_version"], "1.0")
                self.assertEqual(event["session_id"], "memory-session")
                self.assertIsNone(event["request_id"])
                self.assertEqual(event["payload"]["source"], "fixture")
            ok_ids = {event["payload"]["message_id"] for event in result.events
                      if event["payload"]["raw_text"] == "OK"}
            self.assertEqual(len(ok_ids), 2)
            self.assertEqual(session.process_boxes(boxes(), TIME, frame_width=128).events, ())

    def test_context_preserves_revision_and_message_id_in_memory(self):
        session = CaptureSession()
        original, = session.process_boxes([OCRBox("Alice: Meet at teh gate", (0, 0, 200, 20), .6)], TIME).events
        corrected, = session.process_boxes([OCRBox("Alice: Meet at the gate", (0, 0, 200, 20), .99)], TIME).events
        self.assertEqual(original["payload"]["message_id"], corrected["payload"]["message_id"])
        self.assertEqual(corrected["payload"]["revision"], 2)
        self.assertNotEqual(original["event_id"], corrected["event_id"])
        session.close()

    def test_returned_events_and_caller_metadata_cannot_mutate_tracking_state(self):
        metadata = {"caller": {"label": "original"}}
        with CaptureSession() as session:
            first = session.process_boxes(boxes(), TIME, metadata=metadata)
            metadata["caller"]["label"] = "changed later"
            self.assertEqual(first.events[0]["payload"]["metadata"]["caller"]["label"], "original")
            first.events[0]["payload"]["raw_text"] = "downstream mutation"
            first.events[0]["payload"]["metadata"]["caller"]["label"] = "downstream mutation"
            self.assertEqual(session.process_boxes(boxes(), TIME).events, ())
            self.assertEqual(session.tracker.snapshot()[0]["raw_text"], "Alice: one")

    def test_frame_api_uses_pixels_and_crop_without_serializing_results(self):
        image = np.zeros((24, 64, 3), dtype=np.uint8)
        expected = [OCRBox("민수: 준비됐어요.", (8, 4, 36, 16), .98)]
        output, errors = io.StringIO(), io.StringIO()
        with fake_ocr(expected) as engine, \
                patch.object(Path, "open", side_effect=AssertionError("SDK must not open files")), \
                redirect_stdout(output), redirect_stderr(errors), CaptureSession() as session:
            result = session.process_frame(image, TIME, region={"left": 4, "top": 2, "width": 32, "height": 16})
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(result.events[0]["payload"]["raw_text"], "민수: 준비됐어요.")
        self.assertEqual(result.events[0]["payload"]["source"], "ocr")
        prepared, scales, offset = engine.recognize.call_args.args
        self.assertEqual(prepared.shape, (32, 64, 3))
        self.assertEqual(scales, (2.0, 2.0))
        self.assertEqual(offset, (4, 2))

    def test_closed_session_rejects_more_work_and_close_is_repeatable(self):
        session = CaptureSession()
        session.close()
        session.close()
        with self.assertRaises((RuntimeError, ValueError)):
            session.process_boxes(boxes(), TIME)
        with self.assertRaises((RuntimeError, ValueError)):
            session.process_frame(np.zeros((24, 64, 3), dtype=np.uint8), TIME)

    def test_configuration_errors_are_reported_before_models_or_capture(self):
        for values in ({"session_id": " "}, {"session_id": "bad\ud800"}, {"scale": float("nan")}, {"ocr_languages": ("unsupported",)},
                       {"max_gap_seconds": 0}, {"max_missed_frames": -1}):
            with self.subTest(values=values), self.assertRaises((ValueError, TypeError)):
                CaptureSession(CaptureConfig(**values))

    def test_boolean_or_non_numeric_confidence_cannot_escape_as_invalid_v1_json(self):
        with CaptureSession() as session:
            for score in (True, False, "0.9", float("nan"), float("inf")):
                with self.subTest(score=score), self.assertRaises((ValueError, TypeError)):
                    session.process_boxes([OCRBox("Alice: one", (0, 0, 100, 20), score)], TIME)

    def test_invalid_metadata_is_rejected_before_tracking_consumes_the_message(self):
        with CaptureSession() as session:
            for invalid in ({"pixels": np.zeros((1, 1))}, {"score": float("nan")}, {"text": "\ud800"}, []):
                with self.subTest(metadata=type(invalid).__name__), self.assertRaises(ValueError):
                    session.process_boxes(boxes(), TIME, metadata=invalid)
            with self.assertRaises(ValueError):
                session.process_boxes([OCRBox("hello", (0, 0, 100, 20), .9,
                                               metadata={"ocr": {"score": float("inf")}})], TIME)
            self.assertEqual(session.tracker.stats["frames"], 0)
            self.assertEqual(len(session.process_boxes(boxes(), TIME).events), 3)

    def test_numpy_geometry_and_confidence_are_transportable_json_numbers(self):
        box = OCRBox("민수: 준비됐어요.", tuple(np.float32(v) for v in (0, 0, 100, 20)), np.float32(.9))
        for width in (np.int64(600), np.float32(600)):
            with self.subTest(frame_width=type(width).__name__), CaptureSession() as session:
                result = session.process_boxes([box], TIME, frame_width=width, frame_top=np.float32(0))
            decoded = json.loads(json.dumps(result.events[0], ensure_ascii=False, allow_nan=False))
            self.assertIsInstance(decoded["payload"]["ocr_confidence"], float)
            self.assertIsInstance(decoded["payload"]["metadata"]["frame_width"], float)
            self.assertEqual(decoded["payload"]["raw_text"], box.text)
        self.assertIsInstance(box.confidence, np.float32)  # Caller input was not changed.

    def test_live_dictionary_region_and_callback_require_no_result_files(self):
        source = SyntheticSource()
        collected = []
        with fake_ocr(), patch.object(Path, "open", side_effect=AssertionError("no file handoff")), \
                patch("builtins.open", side_effect=AssertionError("no file handoff")):
            summary = run_live(self.region(), collected.append, config=CaptureConfig(scale=1),
                               fps=60, max_frames=1, source_factory=lambda **_: source)
        self.assertEqual(len(collected), 3)
        self.assertTrue(source.closed.is_set())
        self.assertEqual(len(set(source.threads)), 1)
        self.assertNotEqual(source.threads[0], current_thread().ident)
        self.assertFalse(summary.get("worker_alive", summary.get("live", {}).get("worker_alive", False)))

    def test_live_default_rechecks_weak_text_on_static_pixels(self):
        source = SyntheticSource()
        events = []
        with fake_ocr([OCRBox("xZ", (2, 2, 32, 18), .21)]) as engine:
            summary = run_live(self.region(), events.append, fps=10, max_frames=4, ocr_interval=0,
                               source_factory=lambda **_: source)
        self.assertEqual(summary["ocr_mode"], "balanced")
        self.assertEqual(summary["stability"]["confirmed"], 1)
        self.assertEqual(engine.recognize.call_count, 2)
        self.assertEqual([e["payload"]["raw_text"] for e in events], ["xZ"])

    def test_callback_failure_retains_current_and_remaining_events_without_ack(self):
        source = SyntheticSource()
        submitted = []

        def callback(event):
            submitted.append(event)
            if len(submitted) == 2:
                raise RuntimeError("synthetic downstream failure")

        with fake_ocr(), patch.object(AdaptiveLiveFrames, "ack", autospec=True) as acknowledged, \
                self.assertRaises(EventEmissionError) as raised:
            run_live(self.region(), callback, config=CaptureConfig(scale=1), fps=60,
                     max_frames=1, source_factory=lambda **_: source)
        pending = raised.exception.pending_events
        self.assertEqual(len(submitted), 2)
        self.assertEqual(len(pending), 2)
        self.assertEqual(pending[0]["event_id"], submitted[1]["event_id"])
        self.assertNotEqual(pending[0]["event_id"], pending[1]["event_id"])
        self.assertNotIn(submitted[0]["event_id"], {event["event_id"] for event in pending})
        acknowledged.assert_not_called()
        self.assertTrue(source.closed.is_set())

    def test_callback_can_request_stop_without_losing_current_frame_events(self):
        source, stop, collected = SyntheticSource(), GracefulStop(), []

        def callback(event):
            collected.append(event)
            stop.request("test callback stop")

        with fake_ocr():
            run_live(self.region(), callback, config=CaptureConfig(scale=1), stop=stop,
                     fps=60, max_frames=1, source_factory=lambda **_: source)
        self.assertEqual(len(collected), 3)
        self.assertTrue(source.closed.is_set())

    def test_source_cleanup_failure_cannot_mask_unsubmitted_frame_events(self):
        source, submitted = FailingCloseSource(), []
        callback_error = RuntimeError("synthetic downstream rejected second event")

        def callback(event):
            submitted.append(event)
            if len(submitted) == 2:
                raise callback_error

        with fake_ocr(), self.assertRaises(EventEmissionError) as raised:
            run_live(self.region(), callback, config=CaptureConfig(scale=1),
                     sampling="all", fps=60, max_frames=1, source_factory=lambda **_: source)
        failure = raised.exception
        self.assertIs(failure.cause, callback_error)
        self.assertIs(failure.cleanup_error, source.cleanup_error)
        self.assertEqual(len(failure.pending_events), 2)
        self.assertEqual(failure.pending_events[0], submitted[1])
        self.assertNotIn(submitted[0]["event_id"],
                         {event["event_id"] for event in failure.pending_events})
        self.assertEqual(failure.pending_events[1]["payload"]["raw_text"], "OK")
        self.assertNotEqual(failure.pending_events[0]["event_id"],
                            failure.pending_events[1]["event_id"])
        self.assertTrue(source.closed.is_set())

    def test_source_cleanup_failure_after_successful_callbacks_is_reported(self):
        source, submitted = FailingCloseSource(), []
        with fake_ocr(), self.assertRaises(RuntimeError) as raised:
            run_live(self.region(), submitted.append, config=CaptureConfig(scale=1),
                     sampling="all", fps=60, max_frames=1, source_factory=lambda **_: source)
        self.assertIs(raised.exception, source.cleanup_error)
        self.assertEqual(len(submitted), 3)
        self.assertTrue(source.closed.is_set())

    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1", "opt-in real CPU OCR; mock tests only verify API plumbing")
    def test_real_ocr_result_is_returned_in_memory(self):
        from chat_capture.ocr import read_image
        image = read_image(ROOT/"samples/frame_001.png")
        with CaptureSession() as session:
            result = session.process_frame(image, TIME)
        texts = [event["payload"]["raw_text"] for event in result.events]
        self.assertEqual(len(texts), 6)
        self.assertEqual(texts.count("OK"), 2)
        self.assertTrue(any("こんにちは" in text for text in texts))
        self.assertTrue(any("我准备好了" in text for text in texts))


if __name__ == "__main__":
    unittest.main()
