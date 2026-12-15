import unittest

import numpy as np

from chat_capture.ocr import preprocess
from chat_capture.protocol import validate_timestamp


class PreprocessTests(unittest.TestCase):
    def test_alpha_background_is_composited(self):
        image = np.zeros((10, 10, 4), dtype=np.uint8)
        image[:, :, :3] = 255
        result, scale, offset = preprocess(image, scale=1)
        self.assertTrue(np.all(result == 24))
        self.assertEqual(scale, (1, 1))
        self.assertEqual(offset, (0, 0))

    def test_crop_and_rounded_scale_map_back_to_source(self):
        image = np.zeros((20, 30, 3), dtype=np.uint8)
        result, scales, offset = preprocess(image, 1.3, region={"left": 3, "top": 5, "width": 9, "height": 11})
        self.assertEqual(result.shape[:2], (14, 12))
        self.assertEqual(scales, (12/9, 14/11))
        self.assertEqual(offset, (3, 5))

    def test_out_of_bounds_region_fails_instead_of_silent_crop(self):
        with self.assertRaises(ValueError):
            preprocess(np.zeros((10, 10, 3), dtype=np.uint8), region={"left": 8, "top": 0, "width": 5, "height": 5})

    def test_timestamps_require_timezone(self):
        with self.assertRaises(ValueError):
            validate_timestamp("2026-10-31T10:00:00")
        self.assertEqual(validate_timestamp("2026-10-31T10:00:00+08:00"), "2026-10-31T10:00:00+08:00")


if __name__ == "__main__":
    unittest.main()
