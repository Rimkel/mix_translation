"""Exact-pixel reuse with an instrumented synthetic engine, no screen or API."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock, patch

import numpy as np

from chat_capture.api import CaptureConfig, CaptureSession
from chat_capture.models import OCRBox


def stamp(seconds):
    return (datetime(2026, 12, 15, tzinfo=timezone.utc) + timedelta(seconds=seconds)).isoformat()


class OCRReuseTests(unittest.TestCase):
    def setUp(self):
        self.fake = Mock()
        self.fake.last_stats = {"detection_ms": 14, "recognition_ms": {"base": 6}}
        self.fake.recognize.return_value = [OCRBox("OK", (4, 4, 24, 14), .96)]
        engine = patch("chat_capture.ocr.RapidCPU", return_value=self.fake)
        engine.start()
        self.addCleanup(engine.stop)
        self.image = np.zeros((48, 100, 3), np.uint8)
        self.session = CaptureSession(CaptureConfig(ocr_mode="balanced", scale=1))
        self.addCleanup(self.session.close)

    def frame(self, t, **kwargs):
        return self.session.process_frame(self.image, stamp(t), **kwargs)

    def test_equal_pixels_skip_inference_but_recompute_tracking_and_metadata(self):
        first = self.frame(0, metadata={"frame_index": 0})
        self.assertFalse(first.ocr_reused)
        self.assertEqual(self.session.ocr_stats["detection_ms"], 14)
        first.boxes[0].text = "modified downstream"
        first.boxes[0].bbox = (0, 0, 1, 1)
        second = self.frame(2, metadata={"frame_index": 1})
        self.assertTrue(second.ocr_reused)
        self.assertEqual(second.boxes[0].text, "OK")
        self.assertEqual(second.boxes[0].bbox, (4, 4, 24, 14))
        self.assertEqual(second.events, ())
        self.assertEqual(second.observations[0].metadata["frame_index"], 1)
        self.assertEqual(self.session.tracker.stats["frames"], 2)
        self.assertEqual(self.fake.recognize.call_count, 1)
        self.assertEqual(second.timings_ms["ocr_ms"], 0)
        self.assertEqual(second.timings_ms["engine_init_ms"], 0)
        self.assertEqual(self.session.ocr_stats, {})

    def test_periodic_deadline_is_anchored_at_real_recognition(self):
        for t, expected in ((0, False), (2, True), (9.999, True), (10, False), (19, True), (21, False)):
            with self.subTest(t=t):
                self.assertEqual(self.frame(t).ocr_reused, expected)
        self.assertEqual(self.fake.recognize.call_count, 3)

    def test_one_channel_change_and_change_back_force_two_fresh_reads(self):
        self.frame(0)
        self.image[10, 20, 2] = 1
        self.assertFalse(self.frame(.5).ocr_reused)
        self.image[10, 20, 2] = 0
        self.assertFalse(self.frame(1).ocr_reused)
        self.assertEqual(self.fake.recognize.call_count, 3)

    def test_different_shape_or_pixel_type_cannot_bypass_preprocess(self):
        self.frame(0)
        self.image = self.image.reshape(24, 200, 3)
        self.assertFalse(self.frame(1).ocr_reused)
        self.image = self.image.astype(np.uint16)
        with self.assertRaisesRegex(ValueError, "8-bit"):
            self.frame(2)
        self.image = self.image.astype(np.uint8)
        self.assertFalse(self.frame(3).ocr_reused)

    def test_cache_owns_only_crop_and_respects_offset_and_area(self):
        region = {"left": 2, "top": 2, "width": 40, "height": 24}
        self.frame(0, region=region)
        self.image[0, 0] = 1
        self.assertTrue(self.frame(.5, region=region).ocr_reused)
        region["left"] = 10
        self.assertFalse(self.frame(1, region=region).ocr_reused)
        self.assertEqual(self.fake.recognize.call_args.args[2], (10, 2))
        region["width"] = 200
        with self.assertRaisesRegex(ValueError, "outside"):
            self.frame(2, region=region)

    def test_precropped_desktop_offset_is_part_of_identity(self):
        def live(x):
            return {"capture": {"region": {"left": x, "top": 30, "width": 100, "height": 48}}}
        self.frame(0, metadata=live(5))
        second = self.frame(1, metadata=live(6))
        self.assertFalse(second.ocr_reused)
        self.assertEqual(second.observations[0].metadata["output_bbox"], [10, 34, 30, 44])
        self.assertTrue(self.frame(2, metadata=live(6)).ocr_reused)
        self.assertFalse(self.frame(3, metadata=live(6), frame_top=3).ocr_reused)

    def test_pending_confirmation_needs_independent_ocr_not_a_cached_box(self):
        self.fake.recognize.side_effect = [[OCRBox("xZ", (4, 4, 24, 14), .2)], []]
        self.assertFalse(self.frame(0).events)
        self.assertTrue(self.session.confirmation_pending)
        second = self.frame(.5)
        self.assertFalse(second.ocr_reused)
        self.assertEqual(second.events, ())
        self.assertFalse(self.session.confirmation_pending)
        self.assertTrue(self.frame(1).ocr_reused)
        self.assertEqual(self.fake.recognize.call_count, 2)

    def test_accepted_weak_read_remains_visible_after_confirmation_window(self):
        self.fake.recognize.return_value = [OCRBox("xZ", (4, 4, 24, 14), .2)]
        with CaptureSession(CaptureConfig(ocr_mode="balanced", max_missed_frames=0)) as session:
            frames = [session.process_frame(self.image, stamp(t)) for t in (0, 1, 5, 6, 11)]
        self.assertEqual([len(r.events) for r in frames], [0, 1, 0, 0, 0])
        self.assertEqual([len(r.observations) for r in frames], [0, 1, 1, 1, 1])
        self.assertEqual([r.ocr_reused for r in frames], [False, False, True, True, False])

    def test_moving_the_capture_must_restart_confirmation_and_tracking(self):
        self.fake.recognize.return_value = [OCRBox("xZ", (4, 4, 24, 14), .2)]
        frames = [self.frame(i, metadata={"capture": {"region": {"left": x, "top": 2}}})
                  for i, x in enumerate((0, 300, 300, 0, 0))]
        self.assertEqual([len(r.events) for r in frames], [0, 0, 1, 0, 1])
        self.assertNotEqual(frames[2].events[0]["payload"]["message_id"], frames[4].events[0]["payload"]["message_id"])

    def test_fixture_or_raw_box_input_interrupts_continuity(self):
        self.frame(0)
        for i, source in enumerate(("fixture", "ocr")):
            self.session.process_boxes([], stamp(i*2+1), source=source)
            self.assertFalse(self.frame(i*2+2).ocr_reused)
        self.assertEqual(self.fake.recognize.call_count, 3)

    def test_cache_limit_applies_to_selected_area_not_entire_desktop(self):
        self.image = np.zeros((1200, 1600, 3), np.uint8)
        self.frame(0)
        self.assertFalse(self.frame(1).ocr_reused)
        region = {"left": 20, "top": 10, "width": 100, "height": 48}
        self.frame(2, region=region)
        self.assertTrue(self.frame(3, region=region).ocr_reused)
        self.session.close()
        self.assertEqual(self.session.ocr_stats, {})
        with self.assertRaisesRegex(RuntimeError, "closed"):
            self.frame(4, region=region)

    def test_full_mode_retains_one_inference_per_processed_frame(self):
        with CaptureSession(CaptureConfig(scale=1)) as session:
            for t in (0, 1, 2):
                self.assertFalse(session.process_frame(self.image, stamp(t)).ocr_reused)
                self.assertEqual(session.ocr_stats["detection_ms"], 14)
        self.assertEqual(self.fake.recognize.call_count, 3)


if __name__ == "__main__":
    unittest.main()
