"""Geometry regressions for flush-left chat wrapping, not OCR accuracy tests."""
import unittest

from chat_capture.layout import group_messages
from chat_capture.models import OCRBox
from chat_capture.tracking import MessageTracker


class FlushLeftWrapTests(unittest.TestCase):
    def test_actual_manual_capture_long_message_keeps_one_record_and_newline(self):
        # Literal geometry/text from manual capture frame 29. No game IDs or
        # expected text are provided to group_messages at runtime.
        first = "小明:我去看后面。大家先沿着左边的走廊前进，经过第二个蓝色箱"
        second = "子后停下，等我确认入口安全再继续。"
        boxes = [OCRBox(first, (12, 208.5, 704.5, 237.5), 0.9943),
                 OCRBox(second, (11.5, 240, 396.5, 270), 0.9999)]
        result, = group_messages(boxes, frame_width=734)
        self.assertEqual(result.raw_text, first+"\n"+second)
        self.assertEqual(result.bbox, (11.5, 208.5, 704.5, 270))
        self.assertEqual(result.metadata["line_count"], 2)
        self.assertEqual(result.metadata["lines"][1]["text"], second)
        self.assertIsNone(result.author_hint)
        self.assertEqual(len(group_messages(boxes)), 2)

    def test_three_flush_left_rows_require_previous_line_to_reach_right_edge(self):
        boxes = [OCRBox("Alice: a long line that continues", (10, 10, 395, 30), 0.9),
                 OCRBox("more words reaching the right edge", (11, 35, 394, 55), 0.9),
                 OCRBox("then the end", (10, 60, 180, 80), 0.9),
                 OCRBox("another standalone line", (10, 85, 230, 105), 0.9)]
        results = group_messages(boxes, frame_width=410)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].metadata["line_count"], 3)
        self.assertEqual(results[1].raw_text, "another standalone line")

    def test_two_bare_ok_rows_stay_distinct_below_wide_labelled_line(self):
        results = group_messages([
            OCRBox("Alice: a long unfinished labelled line", (10, 10, 395, 30), 0.9),
            OCRBox("OK", (10, 35, 40, 55), 0.9),
            OCRBox("OK", (10, 60, 40, 80), 0.9),
        ], frame_width=410)
        self.assertEqual([r.raw_text for r in results],
                         ["Alice: a long unfinished labelled line", "OK", "OK"])

    def test_short_labelled_message_does_not_absorb_bare_reply(self):
        results = group_messages([
            OCRBox("Alice: wait", (10, 10, 150, 30), 0.9),
            OCRBox("Ready now", (10, 35, 130, 55), 0.9),
        ], frame_width=410)
        self.assertEqual(len(results), 2)

    def test_wide_unlabelled_text_does_not_establish_wrapping(self):
        results = group_messages([
            OCRBox("A long line with no reliable boundary label", (10, 10, 395, 30), 0.9),
            OCRBox("independent text", (10, 35, 180, 55), 0.9),
        ], frame_width=410)
        self.assertEqual(len(results), 2)

    def test_labelled_next_message_and_completed_sentence_are_separate(self):
        for next_text in ("Bob: a new message", "An independent message"):
            with self.subTest(next_text=next_text):
                results = group_messages([
                    OCRBox("Alice: a very wide completed message.", (10, 10, 395, 30), 0.9),
                    OCRBox(next_text, (10, 35, 240, 55), 0.9),
                ], frame_width=410)
                self.assertEqual(len(results), 2)

    def test_large_gap_or_different_left_edge_blocks_flush_left_join(self):
        for bbox in ((10, 65, 230, 85), (0, 35, 230, 55)):
            with self.subTest(bbox=bbox):
                results = group_messages([
                    OCRBox("Alice: a very wide unfinished message", (10, 10, 395, 30), 0.9),
                    OCRBox("possible next text", bbox, 0.9),
                ], frame_width=410)
                self.assertEqual(len(results), 2)

    def test_unknown_or_invalid_right_edge_cannot_silently_enable_wrapping(self):
        for width in (0, -1, float("nan"), float("inf"), True, "734"):
            with self.subTest(width=width), self.assertRaises(ValueError):
                group_messages([], frame_width=width)

    def test_known_right_edge_uses_box_coordinates_not_inferred_widest_box(self):
        # The same text may be long in a narrow crop but short in a wider one.
        boxes = [OCRBox("Alice: a long unfinished line", (110, 10, 495, 30), 0.9),
                 OCRBox("next line fragments", (110, 35, 320, 55), 0.9)]
        self.assertEqual(len(group_messages(boxes, frame_width=510)), 1)
        self.assertEqual(len(group_messages(boxes, frame_width=900)), 2)

    def test_repeated_wrapped_message_appended_after_scroll_gets_new_id(self):
        first = "Alice: Please bring the blue key and wait beyond the east"
        last = "gate until the other group arrives."
        initial = group_messages([
            OCRBox(first, (10, 0, 395, 20), 0.99),
            OCRBox(last, (10, 25, 230, 45), 0.99),
            OCRBox("Bo: Ready", (10, 50, 150, 70), 0.99),
            OCRBox("Cy: Waiting", (10, 75, 160, 95), 0.99),
        ], frame_width=410)
        for appended in (first, first.replace("blue", "blve")):
            # Independent runs: a new message may repeat every word or differ by
            # one character. It occupies the new bottom slot, not an old slot.
            tracker = MessageTracker()
            before = tracker.observe(initial, "2026-11-03T19:00:00+08:00")
            current = group_messages([
                OCRBox("Bo: Ready", (10, 0, 150, 20), 0.99),
                OCRBox("Cy: Waiting", (10, 25, 160, 45), 0.99),
                OCRBox(appended, (10, 50, 395, 70), 0.95),
                OCRBox(last, (10, 75, 230, 95), 0.95),
            ], frame_width=410)
            updates = tracker.observe(current, "2026-11-03T19:00:01+08:00")
            self.assertEqual(len(updates), 1)
            self.assertEqual(updates[0]["raw_text"], appended+"\n"+last)
            self.assertNotIn(updates[0]["message_id"], {p["message_id"] for p in before})


if __name__ == "__main__":
    unittest.main()
