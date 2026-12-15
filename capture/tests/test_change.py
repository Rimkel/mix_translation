"""Pixel evidence tests only; OCR accuracy is verified elsewhere."""
import json
import unittest

import numpy as np

from chat_capture.change import ChangeDetector


class ChangeDetectorTests(unittest.TestCase):
    def setUp(self):
        self.detector = ChangeDetector()

    def test_initial_frame_always_requests_ocr_without_fabricated_delta(self):
        result = self.detector.compare(np.zeros((10, 20, 3), np.uint8), None)
        self.assertTrue(result["changed"])
        self.assertEqual(result["reason"], "initial")
        self.assertEqual(result["changed_pixels"], 0)
        self.assertFalse(result["shape_changed"])

    def test_identical_blank_image_is_unchanged_and_json_serializable(self):
        image = np.zeros((29, 43, 3), np.uint8)
        result = self.detector.compare(image, image.copy())
        self.assertEqual(result, {"changed": False, "reason": "unchanged", "changed_pixels": 0,
                                  "changed_ratio": 0.0, "max_tile_ratio": 0.0,
                                  "mean_delta": 0.0, "shape_changed": False})
        json.dumps(result, allow_nan=False)

    def test_small_glyph_edit_in_1080p_is_detected_by_tile_not_global_ratio(self):
        before = np.zeros((1080, 1920, 3), np.uint8)
        after = before.copy()
        after[320:324, 640:644] = 255
        result = self.detector.compare(after, before)
        self.assertTrue(result["changed"])
        self.assertEqual(result["reason"], "local_change")
        self.assertEqual(result["changed_pixels"], 16)
        self.assertLess(result["changed_ratio"], self.detector.change_ratio)
        self.assertAlmostEqual(result["max_tile_ratio"], 16/256)

    def test_global_small_changes_can_trigger_even_when_no_tile_is_dense(self):
        before = np.zeros((128, 128, 3), np.uint8)
        after = before.copy()
        after[::16, ::16, 1] = 20
        result = self.detector.compare(after, before)
        self.assertTrue(result["changed"])
        self.assertEqual(result["reason"], "global_change")
        self.assertLess(result["max_tile_ratio"], self.detector.tile_ratio)

    def test_glyph_edit_crossing_a_tile_corner_is_not_diluted_away(self):
        before = np.zeros((1080, 1920, 3), np.uint8)
        after = before.copy()
        after[318:322, 638:642] = 255
        result = self.detector.compare(after, before)
        self.assertTrue(result["changed"])
        self.assertEqual(result["reason"], "local_change")
        self.assertEqual(result["changed_pixels"], 16)
        self.assertGreaterEqual(result["max_tile_ratio"], 16/256)

    def test_color_only_edit_with_nearly_equal_luminance_is_preserved(self):
        before = np.zeros((100, 100, 3), np.uint8)
        after = before.copy()
        # Blue and red with nearly equal grayscale luminance must still differ.
        before[32:40, 32:40] = (100, 0, 0)
        after[32:40, 32:40] = (0, 0, 38)
        result = self.detector.compare(after, before)
        self.assertTrue(result["changed"])
        self.assertEqual(result["changed_pixels"], 64)

    def test_low_amplitude_background_noise_is_below_threshold(self):
        rng = np.random.default_rng(1234)
        before = np.full((120, 160, 3), 100, np.uint8)
        after = (before.astype(np.int16) + rng.integers(-17, 18, before.shape)).astype(np.uint8)
        result = self.detector.compare(after, before)
        self.assertFalse(result["changed"])
        self.assertEqual(result["changed_pixels"], 0)
        self.assertGreater(result["mean_delta"], 0)

    def test_cumulative_drift_is_compared_to_last_processed_reference(self):
        accepted = np.zeros((64, 64, 3), np.uint8)
        intermediate = np.full_like(accepted, 9)
        current = np.full_like(accepted, 18)
        self.assertFalse(self.detector.compare(intermediate, accepted)["changed"])
        self.assertFalse(self.detector.compare(current, intermediate)["changed"])
        self.assertTrue(self.detector.compare(current, accepted)["changed"])

    def test_tiny_or_below_threshold_edits_need_periodic_ocr_policy(self):
        before = np.zeros((128, 128, 3), np.uint8)
        after = before.copy()
        after[32:34, 32:34] = 17
        self.assertFalse(self.detector.compare(after, before)["changed"])
        after[:] = 0
        after[30, 30] = 255
        result = self.detector.compare(after, before)
        self.assertFalse(result["changed"])
        self.assertEqual(result["changed_pixels"], 1)

    def test_partial_edge_tile_uses_real_area(self):
        detector = ChangeDetector(change_ratio=1, tile_ratio=0.4)
        before = np.zeros((18, 18, 3), np.uint8)
        after = before.copy()
        after[16, 16:18] = 255
        result = detector.compare(after, before)
        self.assertEqual(result["reason"], "local_change")
        self.assertAlmostEqual(result["max_tile_ratio"], 0.5)

    def test_shape_change_requests_ocr_without_comparing_unrelated_pixels(self):
        before = np.zeros((10, 20, 3), np.uint8)
        after = np.zeros((20, 10, 3), np.uint8)
        result = self.detector.compare(after, before)
        self.assertTrue(result["changed"])
        self.assertTrue(result["shape_changed"])
        self.assertEqual(result["reason"], "shape_changed")
        self.assertEqual(result["changed_pixels"], 0)

    def test_noncontiguous_inputs_and_no_input_mutation(self):
        before = np.zeros((64, 128, 3), np.uint8)[:, ::2, :]
        after = np.ones((64, 128, 3), np.uint8)[:, ::2, :]
        after[10:14, 10:14] = 255
        saved_before, saved_after = before.copy(), after.copy()
        self.assertFalse(before.flags.c_contiguous)
        self.assertTrue(self.detector.compare(after, before)["changed"])
        np.testing.assert_array_equal(before, saved_before)
        np.testing.assert_array_equal(after, saved_after)

    def test_uint8_extremes_do_not_wrap(self):
        low = np.zeros((16, 16, 3), np.uint8)
        high = np.full_like(low, 255)
        for image, reference in ((low, high), (high, low)):
            result = self.detector.compare(image, reference)
            self.assertEqual(result["mean_delta"], 255)
            self.assertEqual(result["changed_pixels"], 256)
            self.assertEqual(result["changed_ratio"], 1.0)

    def test_invalid_constructor_options_rejected(self):
        cases = (("pixel_threshold", 0), ("pixel_threshold", 256), ("pixel_threshold", 1.5),
                 ("pixel_threshold", True), ("change_ratio", 0), ("change_ratio", float("nan")),
                 ("change_ratio", 1.1), ("change_ratio", True), ("tile_size", 3),
                 ("tile_size", 257), ("tile_size", 16.0), ("tile_ratio", -1),
                 ("tile_ratio", float("inf")), ("tile_ratio", "0.03"))
        for key, value in cases:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                ChangeDetector(**{key: value})

    def test_invalid_images_are_not_silently_treated_as_unchanged(self):
        valid = np.zeros((16, 16, 3), np.uint8)
        invalid = (None, np.zeros((16, 16), np.uint8), np.zeros((16, 16, 4), np.uint8),
                   np.zeros((16, 16, 3), np.float32), np.zeros((0, 16, 3), np.uint8), [])
        for value in invalid:
            with self.subTest(kind=type(value).__name__):
                with self.assertRaises(ValueError):
                    self.detector.compare(value, valid)
                if value is not None:
                    with self.assertRaises(ValueError):
                        self.detector.compare(valid, value)


if __name__ == "__main__":
    unittest.main()
