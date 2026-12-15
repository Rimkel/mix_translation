"""Deterministic live lifecycle tests; fake pixels do not verify desktop capture."""
from argparse import Namespace
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import shutil
import unittest
from uuid import uuid4
from unittest.mock import Mock, patch

import numpy as np

from chat_capture.live import GracefulStop, LiveFrames
from chat_capture.models import OCRBox
from chat_capture.region import build_region, save_region


ROOT = Path(__file__).resolve().parents[1]


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.waits = []

    def __call__(self):
        return self.now

    def wait(self, seconds):
        if seconds < 0:
            raise AssertionError("negative wait")
        self.waits.append(seconds)
        self.now += seconds


class FakeSource:
    def __init__(self, outcomes, info=None):
        self.outcomes = iter(outcomes)
        self.info = info or {"backend": "dxcam", "device_idx": 0, "output_idx": 0,
                             "width": 20, "height": 15, "output_name": "synthetic-test-output"}
        self.calls = 0
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True

    def grab(self, region):
        self.calls += 1
        outcome = next(self.outcomes, None)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def pixels(value=0):
    return np.full((6, 8, 3), value, dtype=np.uint8)


class LiveFrameLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = ROOT / ".tmp" / f"live-test-{uuid4().hex}"
        self.temporary.mkdir(parents=True)
        self.region = self.temporary / "region.json"
        info = {"backend": "dxcam", "device_idx": 0, "output_idx": 0,
                "width": 20, "height": 15, "output_name": "synthetic-test-output"}
        config = build_region({"left": 2, "top": 3, "width": 8, "height": 6}, info)
        save_region(self.region, config)
        self.clock = FakeClock()

    def tearDown(self):
        # Only remove this test's verified direct child of capture/.tmp.
        expected_parent = (ROOT / ".tmp").resolve()
        if self.temporary.resolve().parent != expected_parent or not self.temporary.name.startswith("live-test-"):
            raise AssertionError("unsafe cleanup target")
        shutil.rmtree(self.temporary)

    def make(self, source, *, stop=None, **changes):
        options = dict(region=self.region, fps=2.0, duration=0.0, max_frames=0,
                       capture_timeout=0.2, save_frames=None)
        options.update(changes)

        def factory(**indices):
            self.assertEqual(indices, {"device_idx": 0, "output_idx": 0})
            return source

        return LiveFrames(Namespace(**options), stop=stop, source_factory=factory,
                          clock=self.clock, wait=self.clock.wait)

    def test_max_frames_releases_source_and_never_prefetches(self):
        source = FakeSource([pixels(1), pixels(2), pixels(3)])
        live = self.make(source, max_frames=2)
        iterator = iter(live)
        first = next(iterator)
        self.assertEqual(source.calls, 1, "no acquisition ahead of consumer")
        self.assertFalse(source.closed)
        self.assertTrue(np.all(first["_pixels"] == 1))
        second = next(iterator)
        self.assertEqual(source.calls, 2)
        self.assertTrue(np.all(second["_pixels"] == 2))
        with self.assertRaises(StopIteration):
            next(iterator)
        self.assertTrue(source.closed)
        self.assertEqual(live.summary["captured_frames"], 2)
        self.assertEqual(live.summary["stop_reason"], "max_frames")

    def test_stop_after_yield_keeps_current_frame_and_closes(self):
        stop = GracefulStop()
        source = FakeSource([pixels(7), pixels(8)])
        live = self.make(source, stop=stop)
        iterator = iter(live)
        frame = next(iterator)
        stop.request("test_finished_current")
        # The consumer still owns the yielded frame and can finish OCR/export.
        self.assertTrue(np.all(frame["_pixels"] == 7))
        with self.assertRaises(StopIteration):
            next(iterator)
        self.assertEqual(source.calls, 1)
        self.assertTrue(source.closed)
        self.assertEqual(live.summary["stop_reason"], "test_finished_current")

    def test_none_retries_are_bounded_and_close_on_timeout(self):
        source = FakeSource([])
        live = self.make(source)
        with self.assertRaisesRegex(RuntimeError, "capture-timeout"):
            list(live)
        self.assertTrue(source.closed)
        self.assertEqual(live.summary["captured_frames"], 0)
        self.assertEqual(live.summary["stop_reason"], "error")
        self.assertGreaterEqual(self.clock.now, 0.2)
        self.assertLessEqual(self.clock.now, 0.25)
        self.assertGreater(source.calls, 1)
        self.assertLessEqual(source.calls, 7, "empty polls must wait instead of busy spinning")

    def test_failure_after_first_preserves_archived_frame(self):
        source = FakeSource([pixels(17), RuntimeError("test acquisition failed")])
        archive = self.temporary / "archive"
        live = self.make(source, save_frames=archive)
        iterator = iter(live)
        first = next(iterator)
        with self.assertRaisesRegex(RuntimeError, "test acquisition failed"):
            next(iterator)
        self.assertTrue(source.closed)
        self.assertEqual(live.summary["captured_frames"], 1)
        self.assertEqual(live.summary["stop_reason"], "error")
        self.assertTrue(first["image"].is_file())
        saved = [json.loads(line) for line in (archive / "frames.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["image"], first["image"].name)
        self.assertTrue(np.all(first["_pixels"] == 17))

    def test_changed_output_dimensions_fail_before_grab_and_release(self):
        source = FakeSource([], {"backend": "dxcam", "device_idx": 0, "output_idx": 0,
                                "width": 21, "height": 15, "output_name": "synthetic-test-output"})
        live = self.make(source)
        with self.assertRaisesRegex(ValueError, "resolution changed"):
            list(live)
        self.assertTrue(source.closed)
        self.assertEqual(source.calls, 0)

    def test_duration_caps_wait_and_does_not_grab_a_late_frame(self):
        source = FakeSource([pixels(9), pixels(10)])
        live = self.make(source, duration=0.2, fps=1.0)
        frames = list(live)
        self.assertEqual(len(frames), 1)
        self.assertEqual(source.calls, 1)
        self.assertTrue(source.closed)
        self.assertEqual(live.summary["stop_reason"], "duration")
        self.assertAlmostEqual(self.clock.now, 0.2)
        self.assertTrue(self.clock.waits)
        self.assertLessEqual(max(self.clock.waits), 0.2)

    def test_explicit_consumer_close_releases_source(self):
        source = FakeSource([pixels(3), pixels(4)])
        live = self.make(source)
        iterator = iter(live)
        first = next(iterator)
        iterator.close()
        self.assertTrue(source.closed)
        self.assertEqual(live.summary["stop_reason"], "consumer_closed")
        self.assertTrue(np.all(first["_pixels"] == 3))

    def test_archive_manifest_is_replayable_and_lossless_bgr(self):
        from chat_capture.cli import _frames
        from chat_capture.ocr import read_image
        source = FakeSource([pixels(1), pixels(222)])
        archive = self.temporary / "archive"
        live = self.make(source, save_frames=archive, max_frames=2)
        captured = list(live)
        manifest = archive / "manifest.json"
        stored = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(stored["frame_list"], "frames.jsonl")
        replayed = list(_frames(Namespace(command="replay", path=manifest)))
        self.assertEqual(len(replayed), 2)
        for actual, replay, value in zip(captured, replayed, (1, 222)):
            self.assertEqual(replay["image"], actual["image"])
            self.assertEqual(replay["captured_at"], actual["captured_at"])
            self.assertTrue(np.all(read_image(replay["image"]) == value))
        self.assertFalse((archive / "frames.jsonl").read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_invalid_options_fail_before_factory_is_called(self):
        opened = []

        def factory(**kwargs):
            opened.append(kwargs)
            raise AssertionError("must not open source")

        for key, value in (("fps", 0), ("duration", -1), ("max_frames", -1), ("capture_timeout", 0)):
            options = dict(region=self.region, fps=2.0, duration=0.0, max_frames=0,
                           capture_timeout=0.2, save_frames=None)
            options[key] = value
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    LiveFrames(Namespace(**options), source_factory=factory)
        self.assertEqual(opened, [])

    def test_existing_archive_is_not_overwritten_and_source_releases(self):
        archive = self.temporary / "archive"
        archive.mkdir()
        sentinel = archive / "existing.txt"
        sentinel.write_text("keep previous capture", encoding="utf-8")
        source = FakeSource([pixels(8)])
        live = self.make(source, save_frames=archive, max_frames=1)
        with self.assertRaises(FileExistsError):
            list(live)
        self.assertTrue(source.closed)
        self.assertEqual(source.calls, 0)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep previous capture")

    def test_mock_ocr_stop_during_current_frame_still_exports_event(self):
        # This proves pipeline stop/export behavior only. No model or screen
        # source is invoked, and these synthetic outputs are removed by teardown.
        from chat_capture.cli import run
        stop = GracefulStop()

        class StubLiveFrames:
            def __init__(self):
                self.summary = {"captured_frames": 0, "stop_reason": None}
                self.closed = False

            def __iter__(self):
                try:
                    for value in (51, 52):
                        if stop.requested:
                            self.summary["stop_reason"] = stop.reason
                            return
                        self.summary["captured_frames"] += 1
                        yield {"image": None, "_pixels": pixels(value),
                               "captured_at": "2026-10-31T10:00:00+08:00", "capture_ms": 0.1}
                finally:
                    self.closed = True

        stream = StubLiveFrames()
        engine = Mock()

        def recognize(*args):
            stop.request("test_stop_in_ocr")
            return [OCRBox("Alice: synthetic pipeline test", (0, 0, 6, 4), 0.98)]

        engine.recognize.side_effect = recognize
        destination = self.temporary / "observed.jsonl"
        options = Namespace(command="live", region=self.region, session_id="test-pipeline",
                            max_missed_frames=3, max_gap_seconds=10, output=destination,
                            metrics=None, trace=None, scale=1, preprocess="none", model_dir=None)
        with patch("chat_capture.cli.LiveFrames", return_value=stream), patch("chat_capture.ocr.RapidCPU", return_value=engine), redirect_stderr(io.StringIO()):
            self.assertEqual(run(options, stop=stop), 0)
        rows = [json.loads(line) for line in destination.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["payload"]["raw_text"], "Alice: synthetic pipeline test")
        self.assertEqual(stream.summary["captured_frames"], 1)
        self.assertEqual(stream.summary["stop_reason"], "test_stop_in_ocr")
        self.assertTrue(stream.closed)
        self.assertEqual(engine.recognize.call_count, 1)


if __name__ == "__main__":
    unittest.main()
