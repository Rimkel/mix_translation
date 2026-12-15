import unittest

from chat_capture.models import Observation
from chat_capture.tracking import MessageTracker


TIME = "2026-10-31T10:00:00+08:00"


def message(text, y, confidence=0.9, x=0):
    return Observation(raw_text=text, bbox=(x, y, x + 200, y + 16), ocr_confidence=confidence)


class TrackingTests(unittest.TestCase):
    def test_first_frame_and_unchanged_frame(self):
        tracker = MessageTracker()
        initial = tracker.observe([message("Alice: Ready?", 0), message("Bob: Yes", 30)], TIME)
        self.assertEqual(len(initial), 2)
        self.assertEqual(initial[0]["revision"], 1)
        self.assertNotEqual(initial[0]["message_id"], initial[1]["message_id"])
        self.assertEqual(tracker.observe([message("Alice: Ready?", 1), message("Bob: Yes", 31)], TIME), [])

    def test_two_identical_messages_have_two_ids(self):
        tracker = MessageTracker()
        first = tracker.observe([message("OK", 0), message("OK", 25)], TIME)
        self.assertEqual(len(first), 2)
        self.assertNotEqual(first[0]["message_id"], first[1]["message_id"])
        second = tracker.observe([message("OK", 0), message("OK", 25), message("OK", 50)], TIME)
        self.assertEqual(len(second), 1)
        self.assertNotIn(second[0]["message_id"], [p["message_id"] for p in first])

    def test_upward_scroll_uses_overlap_and_keeps_repeated_text(self):
        tracker = MessageTracker()
        first = tracker.observe([
            message("Alice: Let's go", 0), message("OK", 25),
            message("OK", 50), message("Carol: At the gate", 75),
        ], TIME)
        second = tracker.observe([
            message("OK", 0), message("OK", 25),
            message("Carol: At the gate", 50), message("OK", 75),
        ], TIME)
        self.assertEqual([p["raw_text"] for p in second], ["OK"])
        self.assertNotIn(second[0]["message_id"], [p["message_id"] for p in first])
        self.assertEqual(second[0]["metadata"]["tracking"]["vertical_shift"], -25)

    def test_correction_reuses_id_and_increments_revision(self):
        tracker = MessageTracker()
        original = tracker.observe([message("Alice: Meet at teh gate", 0, 0.6)], TIME)[0]
        corrected = tracker.observe([message("Alice: Meet at the gate", 0, 0.97)], TIME)[0]
        self.assertEqual(original["message_id"], corrected["message_id"])
        self.assertEqual(corrected["revision"], 2)
        self.assertEqual(corrected["ocr_confidence"], 0.97)
        self.assertEqual(tracker.observe([message("Alice: Meet at the gate", 0)], TIME), [])

    def test_scroll_and_correction_with_exact_anchor(self):
        tracker = MessageTracker()
        first = tracker.observe([
            message("Old message", 0), message("Alice: Meet at teh gate", 25, 0.7),
            message("Carol: Ready!", 50),
        ], TIME)
        events = tracker.observe([
            message("Alice: Meet at the gate", 0, 0.97), message("Carol: Ready!", 25),
            message("Next message", 50),
        ], TIME)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["message_id"], first[1]["message_id"])
        self.assertEqual(events[0]["revision"], 2)
        self.assertEqual(events[1]["raw_text"], "Next message")

    def test_high_confidence_similar_replacement_gets_new_id(self):
        tracker = MessageTracker()
        first = tracker.observe([message("Alice: Meet at gate 1", 0, 0.99)], TIME)[0]
        second = tracker.observe([message("Alice: Meet at gate 2", 0, 0.99)], TIME)[0]
        self.assertNotEqual(first["message_id"], second["message_id"])
        self.assertEqual(second["revision"], 1)

    def test_fuzzy_revision_requires_known_improving_ocr_scores(self):
        for old_score, new_score in ((None, 0.99), (0.7, None), (None, None),
                                     (0.7, 0.6), (0.7, 0.72), (0.9, 0.99)):
            with self.subTest(old_score=old_score, new_score=new_score):
                tracker = MessageTracker()
                first = tracker.observe([message("Alice: Meet at teh gate", 0, old_score)], TIME)[0]
                second = tracker.observe([message("Alice: Meet at the gate", 0, new_score)], TIME)[0]
                self.assertNotEqual(first["message_id"], second["message_id"])
                self.assertEqual(second["revision"], 1)

    def test_whitespace_jitter_reuses_geometry_without_changing_raw_text(self):
        tracker = MessageTracker()
        first = tracker.observe([message("Alice: Ready now", 0, 0.99)], TIME)[0]
        self.assertEqual(tracker.observe([message("Alice:  Ready now", 0, 0.99)], TIME), [])
        self.assertEqual(tracker.snapshot()[0]["message_id"], first["message_id"])
        self.assertEqual(tracker.snapshot()[0]["raw_text"], "Alice: Ready now")
        self.assertEqual(tracker.snapshot()[0]["observed_text"], "Alice:  Ready now")

    def test_exact_text_deduplicates_even_when_confidence_declines(self):
        tracker = MessageTracker()
        tracker.observe([message("Alice: Ready now", 0, 0.99)], TIME)
        self.assertEqual(tracker.observe([message("Alice: Ready now", 0, 0.6)], TIME), [])

    def test_unrelated_same_position_is_new_message(self):
        tracker = MessageTracker()
        original = tracker.observe([message("Alice: Ready?", 0)], TIME)[0]
        replacement = tracker.observe([message("Carol: Where are you?", 0)], TIME)[0]
        self.assertNotEqual(original["message_id"], replacement["message_id"])
        self.assertEqual(replacement["revision"], 1)

    def test_short_similar_acknowledgements_are_not_revisions(self):
        tracker = MessageTracker()
        original = tracker.observe([message("O", 0)], TIME)[0]
        replacement = tracker.observe([message("OK", 0)], TIME)[0]
        self.assertNotEqual(original["message_id"], replacement["message_id"])

    def test_ambiguous_duplicate_only_scroll_emits_instead_of_dropping(self):
        tracker = MessageTracker()
        first = tracker.observe([message("OK", 25), message("OK", 50)], TIME)
        ambiguous = tracker.observe([message("OK", 0)], TIME)
        self.assertEqual(len(ambiguous), 1)
        self.assertNotIn(ambiguous[0]["message_id"], [p["message_id"] for p in first])
        self.assertTrue(ambiguous[0]["metadata"]["tracking"]["alignment_ambiguous"])
        self.assertEqual(tracker.stats["ambiguous_frames"], 1)

    def test_empty_frame_does_not_forget_previous_messages(self):
        tracker = MessageTracker()
        tracker.observe([message("Hello", 0)], TIME)
        self.assertEqual(tracker.observe([], TIME), [])
        self.assertEqual(tracker.observe([message("Hello", 0)], TIME), [])

    def test_source_and_metadata_are_preserved(self):
        tracker = MessageTracker("test-session")
        observation = message("UnknownName: hello", 0)
        observation.metadata["fixture"] = "example"
        payload = tracker.observe([observation], TIME, source="fixture")[0]
        self.assertEqual(payload["source"], "fixture")
        self.assertEqual(payload["metadata"]["fixture"], "example")
        self.assertIsNone(payload["author_hint"])
        self.assertIsNone(payload["channel_hint"])
        with self.assertRaises(ValueError):
            tracker.observe([observation], TIME, source="invented")


if __name__ == "__main__":
    unittest.main()
