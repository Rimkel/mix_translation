"""Backend-result edge cases only; these tests do not verify OCR recognition."""
from types import SimpleNamespace
import unittest

from chat_capture.ocr import RapidCPU


def adapter_result(txts, boxes, scores=None):
    adapter = RapidCPU.__new__(RapidCPU)
    adapter.engine = lambda image: SimpleNamespace(txts=txts, boxes=boxes, scores=scores)
    return adapter.recognize(None, (2, 2), (3, 5))


POLYGON = [[0, 0], [20, 0], [20, 10], [0, 10]]


class AdapterTests(unittest.TestCase):
    def test_unknown_score_preserves_text_and_original_coordinates(self):
        box, = adapter_result(["hello"], [POLYGON])
        self.assertEqual(box.text, "hello")
        self.assertEqual(box.bbox, (3, 5, 13, 10))
        self.assertIsNone(box.confidence)

    def test_non_finite_score_is_unknown(self):
        for score in (float("nan"), float("inf")):
            self.assertIsNone(adapter_result(["hello"], [POLYGON], [score])[0].confidence)

    def test_mismatched_arrays_do_not_silently_drop_text(self):
        with self.assertRaises(ValueError):
            adapter_result(["one", "two"], [POLYGON])
        with self.assertRaises(ValueError):
            adapter_result(["one"], [POLYGON], [])


if __name__ == "__main__":
    unittest.main()
