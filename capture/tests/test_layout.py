import unittest

from chat_capture.layout import group_messages
from chat_capture.models import OCRBox


class LayoutTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(group_messages([]), [])

    def test_reading_order_and_mixed_scripts(self):
        boxes = [
            OCRBox("世界", (70, 10, 100, 30), 0.9),
            OCRBox("こんにちは", (10, 60, 100, 80), 0.8),
            OCRBox("Hello", (10, 100, 50, 120), 0.95),
            OCRBox("你好", (10, 10, 60, 30), 0.7),
            OCRBox("world", (60, 100, 110, 120), 0.9),
        ]
        results = group_messages(boxes)
        self.assertEqual([item.raw_text for item in results], ["你好世界", "こんにちは", "Hello world"])
        self.assertEqual(results[0].bbox, (10, 10, 100, 30))
        self.assertAlmostEqual(results[0].ocr_confidence, 0.8)

    def test_near_indented_continuation_preserves_newlines(self):
        boxes = [
            OCRBox("Lina: Meet at the gate", (10, 10, 280, 30), 0.9),
            OCRBox("after the next round.", (75, 35, 260, 55), 0.8),
            OCRBox("Bring potions.", (75, 60, 230, 80), 0.85),
            OCRBox("Ken: OK", (10, 90, 100, 110), 0.95),
        ]
        results = group_messages(boxes)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].raw_text, "Lina: Meet at the gate\nafter the next round.\nBring potions.")
        self.assertEqual(results[0].bbox, (10, 10, 280, 80))
        self.assertEqual(results[0].metadata["line_count"], 3)
        self.assertIsNone(results[0].author_hint)

    def test_equal_left_messages_never_merge(self):
        results = group_messages([
            OCRBox("Alice: OK", (10, 10, 100, 30), 0.9),
            OCRBox("OK", (10, 35, 40, 55), 0.9),
            OCRBox("OK", (10, 60, 40, 80), 0.9),
        ])
        self.assertEqual([item.raw_text for item in results], ["Alice: OK", "OK", "OK"])

    def test_explicit_next_label_does_not_merge_even_when_indented(self):
        results = group_messages([
            OCRBox("Alice: hello", (10, 10, 200, 30), 0.9),
            OCRBox("Bob: hi", (50, 35, 150, 55), 0.9),
        ])
        self.assertEqual(len(results), 2)

    def test_uncertain_plain_wrapping_remains_separate(self):
        results = group_messages([
            OCRBox("Some text without a label", (10, 10, 250, 30), 0.9),
            OCRBox("uncertain next line", (50, 35, 220, 55), 0.9),
        ])
        self.assertEqual(len(results), 2)

    def test_low_confidence_and_unsplit_author_retained(self):
        results = group_messages([
            OCRBox("昵称：你好，队友", (10, 10, 200, 30), 0.13),
            OCRBox("uncertain OCR", (10, 50, 200, 70), None),
        ])
        self.assertEqual(results[0].raw_text, "昵称：你好，队友")
        self.assertEqual(results[0].ocr_confidence, 0.13)
        self.assertIsNone(results[0].author_hint)
        self.assertIsNone(results[1].ocr_confidence)

    def test_large_vertical_gap_blocks_continuation(self):
        results = group_messages([
            OCRBox("Alice: hello", (10, 10, 200, 30), 0.9),
            OCRBox("new content", (50, 65, 200, 85), 0.9),
        ])
        self.assertEqual(len(results), 2)

    def test_expanded_line_boxes_overlap_without_splitting_a_wrapped_message(self):
        # Reproduced in real B OCR: upper/lower lines overlap by ~4.7 px.
        results = group_messages([
            OCRBox("Rin: Bring the blue key", (30, 223, 363, 269.5), 0.98),
            OCRBox("and wait at the east gate.", (95, 264.7, 469, 310.3), 0.99),
            OCRBox("Bo: Ready when you are.", (31, 335, 393, 377), 0.99),
        ])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].raw_text, "Rin: Bring the blue key\nand wait at the east gate.")
        self.assertEqual(results[0].metadata["line_count"], 2)


if __name__ == "__main__":
    unittest.main()
