"""Threaded sampling lifecycle only: all sources and pixels are synthetic.

Events coordinate the producer/consumer; no real screen, Qt helper or OCR model
is opened by these tests. Publication counters are read only after the producer
has signalled completion, avoiding scheduler-dependent sleeps.
"""
from argparse import Namespace
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import shutil
from threading import Event, current_thread
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import numpy as np

from chat_capture.adaptive import AdaptiveLiveFrames
from chat_capture.live import GracefulStop
from chat_capture.models import OCRBox
from chat_capture.region import build_region, save_region


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = {"backend": "dxcam", "device_idx": 0, "output_idx": 0,
          "width": 64, "height": 32, "output_name": "synthetic-adaptive-output"}


def pixels(value):
    return np.full((32, 64, 3), value, dtype=np.uint8)


class ControlledSource:
    def __init__(self, outcomes, gates=None, info=None):
        self.outcomes = list(outcomes)
        self.gates = list(gates or [None]*len(self.outcomes))
        self.info = dict(info or OUTPUT)
        self.owner = None
        self.thread_ids = []
        self.closed = Event()
        self.calls = 0

    def __enter__(self):
        self.thread_ids.append(current_thread().ident)
        return self

    def __exit__(self, *exc):
        self.thread_ids.append(current_thread().ident)
        self.closed.set()

    def grab(self, region):
        self.thread_ids.append(current_thread().ident)
        index = self.calls
        self.calls += 1
        if index >= len(self.outcomes):
            raise RuntimeError("unexpected additional acquisition")
        gate = self.gates[index]
        if gate is not None and not gate.wait(3):
            raise RuntimeError("test producer gate timed out")
        result = self.outcomes[index]
        if isinstance(result, BaseException):
            raise result
        return result

    def release_test_gates(self):
        for gate in self.gates:
            if gate is not None:
                gate.set()


class AdaptiveLiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = (ROOT / ".tmp" / f"adaptive-test-{uuid4().hex}").resolve()
        self.temporary.mkdir(parents=True)
        self.region = self.temporary / "region.json"
        save_region(self.region, build_region({"left": 0, "top": 0, "width": 64, "height": 32}, OUTPUT))
        self.sessions = []

    def tearDown(self):
        for live, source in self.sessions:
            source.release_test_gates()
            live.close()
            self.assertFalse(live.worker_alive, "capture worker must not outlive the test")
        if self.temporary.parent != (ROOT / ".tmp").resolve() or not self.temporary.name.startswith("adaptive-test-"):
            raise AssertionError("unsafe test cleanup target")
        shutil.rmtree(self.temporary)

    def make(self, source, *, stop=None, **changes):
        options = dict(region=self.region, fps=60.0, duration=0.0, max_frames=len(source.outcomes),
                       capture_timeout=0.4, save_frames=None, sampling="adaptive", refresh_seconds=60.0,
                       ocr_interval=0.0, pixel_threshold=18, change_ratio=0.001, tile_size=16, tile_ratio=0.03)
        options.update(changes)

        def factory(**indices):
            self.assertEqual(indices, {"device_idx": 0, "output_idx": 0})
            source.owner = current_thread()
            return source

        live = AdaptiveLiveFrames(Namespace(**options), stop=stop, source_factory=factory)
        self.sessions.append((live, source))
        return live

    def test_camera_is_created_grabbed_and_released_on_one_worker_thread(self):
        source = ControlledSource([pixels(0)])
        live = self.make(source)
        iterator = iter(live)
        first = next(iterator)
        live.ack(first)
        self.assertRaises(StopIteration, next, iterator)
        self.assertTrue(source.closed.is_set())
        self.assertIsNot(source.owner, current_thread())
        self.assertTrue(source.thread_ids)
        self.assertEqual(set(source.thread_ids), {source.owner.ident})
        self.assertFalse(live.worker_alive)

    def test_slow_consumer_receives_only_latest_pending_frame_and_natural_end_drains_it(self):
        release = Event()
        source = ControlledSource([pixels(0), pixels(80), pixels(160)], [None, release, None])
        live = self.make(source)
        iterator = iter(live)
        first = next(iterator)
        self.assertTrue(np.all(first["_pixels"] == 0))
        release.set()
        self.assertTrue(live.wait_finished(3), "producer did not finish bounded acquisition")
        self.assertEqual(live.summary["captured_frames"], 3)
        self.assertEqual(live.summary["pending_peak"], 1)
        self.assertGreaterEqual(live.summary["overwritten_frames"], 1)
        # OCR/export would happen here, independently of the pending frame slot.
        written_events = ["first recognized event"]
        live.ack(first)
        last = next(iterator)
        self.assertTrue(np.all(last["_pixels"] == 160))
        written_events.append("last recognized event")
        live.ack(last)
        self.assertRaises(StopIteration, next, iterator)
        self.assertEqual(written_events, ["first recognized event", "last recognized event"])
        self.assertEqual(live.summary["processed_frames"], 2)

    def test_return_to_reference_replaces_stale_changed_pending_frame(self):
        release = Event()
        source = ControlledSource([pixels(0), pixels(100), pixels(0)], [None, release, None])
        live = self.make(source)
        iterator = iter(live)
        first = next(iterator)
        release.set()
        self.assertTrue(live.wait_finished(3))
        live.ack(first)
        # The transient changed frame was never OCR'd. The newest frame is back
        # at the accepted reference and must not revive stale pending content.
        self.assertRaises(StopIteration, next, iterator)
        self.assertEqual(live.summary["processed_frames"], 1)
        self.assertEqual(live.summary["captured_frames"], 3)
        self.assertGreaterEqual(live.summary["skipped_frames"], 1)

    def test_natural_end_does_not_rate_limit_away_final_changed_frame(self):
        release = Event()
        source = ControlledSource([pixels(0), pixels(180)], [None, release])
        live = self.make(source, ocr_interval=0.1)
        iterator = iter(live)
        first = next(iterator)
        release.set()
        self.assertTrue(live.wait_finished(3))
        live.ack(first)
        # The final frame is still the newest image after capture stops. Wait
        # through cooldown rather than losing it just because no future poll
        # will offer another copy of the same persistent screen change.
        final = next(iterator)
        self.assertTrue(np.all(final["_pixels"] == 180))
        live.ack(final)
        self.assertRaises(StopIteration, next, iterator)
        self.assertEqual(live.summary["processed_frames"], 2)

    def test_external_stop_discards_only_unrecognized_pending_frame(self):
        release = Event()
        stop = GracefulStop()
        source = ControlledSource([pixels(0), pixels(120)], [None, release])
        live = self.make(source, stop=stop)
        iterator = iter(live)
        first = next(iterator)
        release.set()
        self.assertTrue(live.wait_finished(3))
        stop.request("test_stop_while_ocr_busy")
        recognized = ["already recognized current event"]
        live.ack(first)
        self.assertRaises(StopIteration, next, iterator)
        self.assertEqual(recognized, ["already recognized current event"])
        self.assertEqual(live.summary["processed_frames"], 1)
        self.assertFalse(live.worker_alive)

    def test_capture_error_is_reported_after_current_frame_acknowledgement(self):
        fail_now = Event()
        source = ControlledSource([pixels(0), RuntimeError("synthetic acquisition failed")], [None, fail_now])
        live = self.make(source, max_frames=0)
        iterator = iter(live)
        first = next(iterator)
        written = ["current event flushed"]
        live.ack(first)
        fail_now.set()
        with self.assertRaisesRegex(RuntimeError, "synthetic acquisition failed"):
            next(iterator)
        self.assertEqual(written, ["current event flushed"])
        self.assertTrue(source.closed.is_set())
        self.assertFalse(live.worker_alive)

    def test_capture_error_drains_last_successful_pending_frame_before_raising(self):
        release_second, release_failure = Event(), Event()
        source = ControlledSource([pixels(0), pixels(160), RuntimeError("failure after pending frame")],
                                  [None, release_second, release_failure])
        live = self.make(source, max_frames=0)
        iterator = iter(live)
        first = next(iterator)
        release_second.set()
        deadline = monotonic()+3
        while live.summary["captured_frames"] < 2 and monotonic() < deadline:
            sleep(0.001)
        self.assertEqual(live.summary["captured_frames"], 2)
        release_failure.set()
        self.assertTrue(live.wait_finished(3))
        live.ack(first)
        last = next(iterator)
        self.assertTrue(np.all(last["_pixels"] == 160))
        live.ack(last)
        with self.assertRaisesRegex(RuntimeError, "failure after pending frame"):
            next(iterator)
        self.assertEqual(live.summary["processed_frames"], 2)
        self.assertTrue(source.closed.is_set())
        self.assertFalse(live.worker_alive)

    def test_consumer_close_releases_worker_after_inflight_frame(self):
        release = Event()
        source = ControlledSource([pixels(0), pixels(140)], [None, release])
        live = self.make(source)
        iterator = iter(live)
        first = next(iterator)
        self.assertEqual(first["_pixels"].shape, (32, 64, 3))
        release.set()
        iterator.close()
        self.assertTrue(source.closed.wait(3))
        self.assertFalse(live.worker_alive)

    def test_dimension_mismatch_from_worker_releases_source_without_grab(self):
        source = ControlledSource([pixels(0)], info={**OUTPUT, "width": 65})
        live = self.make(source)
        iterator = iter(live)
        # Producer failures cross the worker boundary as actionable runtime
        # errors while preserving the original exception as their cause.
        with self.assertRaisesRegex(RuntimeError, "resolution changed"):
            next(iterator)
        self.assertTrue(source.closed.is_set())
        self.assertEqual(source.calls, 0)
        self.assertFalse(live.worker_alive)

    def test_ack_owns_completed_reference_pixels(self):
        release = Event()
        original = pixels(0)
        source = ControlledSource([original, pixels(100)], [None, release])
        live = self.make(source)
        iterator = iter(live)
        first = next(iterator)
        live.ack(first)
        # Caller mutation after ack must not turn the accepted baseline into
        # the yet-unrecognized next frame and hide its change.
        first["_pixels"][:] = 100
        release.set()
        second = next(iterator)
        self.assertTrue(np.all(second["_pixels"] == 100))
        live.ack(second)
        self.assertRaises(StopIteration, next, iterator)
        self.assertEqual(live.summary["processed_frames"], 2)

    def test_pipeline_ack_happens_after_current_events_are_flushed_even_when_stopping(self):
        # Integration seam only: mock OCR and synthetic pixels, no desktop.
        from chat_capture.cli import run
        stop = GracefulStop()
        destination = self.temporary / "events.jsonl"
        acked = []

        class StubStream:
            summary = {"captured_frames": 1, "stop_reason": None}

            def close(self):
                pass

            def __iter__(self):
                yield {"image": None, "_pixels": pixels(0), "captured_at": "2026-10-31T10:00:00+08:00",
                       "capture_ms": 0.1}
                if stop.requested:
                    self.summary["stop_reason"] = stop.reason

            def ack(self, frame):
                rows = [json.loads(line) for line in destination.read_text(encoding="utf-8").splitlines()]
                if len(rows) != 1 or rows[0]["payload"]["raw_text"] != "Alice: synthetic adaptive event":
                    raise AssertionError("ack before event flush")
                acked.append(frame)

        engine = Mock()

        def recognize(*args):
            stop.request("test_stop_in_ocr")
            return [OCRBox("Alice: synthetic adaptive event", (0, 0, 50, 15), 0.98)]

        engine.recognize.side_effect = recognize
        options = Namespace(command="live", sampling="adaptive", region=self.region,
                            session_id="test-adaptive-pipeline", max_missed_frames=3,
                            max_gap_seconds=10, output=destination, metrics=None, trace=None,
                            scale=1, preprocess="none", model_dir=None)
        stream = StubStream()
        with patch("chat_capture.cli.AdaptiveLiveFrames", return_value=stream), \
                patch("chat_capture.ocr.RapidCPU", return_value=engine), redirect_stderr(io.StringIO()):
            self.assertEqual(run(options, stop=stop), 0)
        self.assertEqual(len(acked), 1)
        self.assertEqual(engine.recognize.call_count, 1)
        self.assertEqual(stream.summary["stop_reason"], "test_stop_in_ocr")


if __name__ == "__main__":
    unittest.main()
