"""Temporal confirmation uses synthetic observations only, never a screen."""
from datetime import datetime, timedelta, timezone
import unittest

from chat_capture.models import Observation
from chat_capture.stability import ObservationGate
from chat_capture.tracking import MessageTracker


def stamp(seconds):
    return (datetime(2026, 12, 15, tzinfo=timezone.utc) + timedelta(seconds=seconds)).isoformat()


def row(text="xZ", y=10, score=.25, author=None, x=5):
    return Observation(text, (x, y, x+50, y+20), score, author)


class ObservationGateTests(unittest.TestCase):
    def setUp(self):
        self.gate = ObservationGate()

    def test_requires_a_new_capture_and_only_returns_the_current_read(self):
        first = row()
        self.assertEqual(self.gate.filter([first], stamp(0)), [])
        self.assertTrue(self.gate.pending)
        self.assertEqual(self.gate.filter([first], stamp(0)), [])
        second = row("ｘ Z", y=12, x=6, score=.27)
        self.assertEqual(self.gate.filter([second], stamp(.5)), [second])
        self.assertFalse(self.gate.pending)
        self.assertEqual(second.raw_text, "ｘ Z")
        self.assertEqual(second.ocr_confidence, .27)
        self.assertEqual(self.gate.stats["deferred"], 1)
        self.assertEqual(self.gate.stats["confirmed"], 1)
        for i in range(1, 5):
            self.assertEqual(self.gate.filter([second], stamp(i)), [second])
        self.assertEqual(self.gate.stats["confirmed"], 1)

    def test_disappearing_or_changing_fragment_does_not_reach_tracker(self):
        self.gate.filter([row()], stamp(0))
        self.assertEqual(self.gate.filter([row("xY")], stamp(.5)), [])
        self.assertEqual(self.gate.filter([], stamp(1)), [])
        self.assertFalse(self.gate.pending)
        self.assertEqual(self.gate.stats["discarded"], 2)
        self.assertEqual(self.gate.filter([row()], stamp(1.5)), [])
        self.gate.clear()
        self.assertFalse(self.gate.pending)
        self.assertEqual(self.gate.stats["discarded"], 3)
        self.assertEqual(self.gate.filter([row()], stamp(2)), [])

    def test_never_pairs_across_large_gaps_time_reversal_or_distinct_rows(self):
        for time, item in ((4, row()), (-1, row()), (1, row(y=40)), (1, row(x=55))):
            with self.subTest(time=time, item=item):
                gate = ObservationGate()
                gate.filter([row()], stamp(0))
                self.assertEqual(gate.filter([item], stamp(time)), [])
                self.assertEqual(gate.stats["discarded"], 1)
                self.assertTrue(gate.pending)

    def test_same_timestamp_with_different_offset_does_not_confirm(self):
        self.gate.filter([row()], stamp(0))
        self.assertEqual(self.gate.filter([row()], "2026-12-15T08:00:00+08:00"), [])
        self.assertTrue(self.gate.pending)

    def test_trusted_or_meaningful_short_rows_pass_without_delay(self):
        observations = [row(text) for text in (
            "OK", "ok!", "Go", "GG", "好", "是", "行", "了解", "はい", "ㄱㄱ", "да",
            "0", "-1", "+２", "3/4", "10%", "1:2", "A:hi", "A：?", "[A]x", "@A", "abcde",
        )] + [row(score=None), row(score=.4), row(author="A")]
        self.assertEqual(self.gate.filter(observations, stamp(0)), observations)
        self.assertFalse(self.gate.pending)
        self.assertEqual(self.gate.stats["deferred"], 0)

    def test_repeated_replies_preserve_separate_tracker_ids_and_order(self):
        tracker = MessageTracker("confirmation-test")
        items = [row("OK"), row("OK", y=40), row("1", y=70)]
        events = tracker.observe(self.gate.filter(items, stamp(0)), stamp(0))
        self.assertEqual([e["raw_text"] for e in events], ["OK", "OK", "1"])
        self.assertEqual(len({e["message_id"] for e in events}), 3)

    def test_one_prior_read_cannot_confirm_multiple_rows(self):
        self.gate.filter([row()], stamp(0))
        first, second = row(), row(y=40)
        self.assertEqual(self.gate.filter([first, second], stamp(.5)), [first])
        self.assertTrue(self.gate.pending)
        self.assertEqual(self.gate.filter([first, second], stamp(1)), [first, second])
        self.assertEqual(self.gate.stats["confirmed"], 2)
        self.assertFalse(self.gate.pending)

    def test_weak_misread_does_not_replace_a_trusted_row(self):
        tracker = MessageTracker("strong-weak-strong")
        for second, item, expected in ((0, row("PZ", score=.98), ["PZ"]),
                                       (.5, row("PX"), []),
                                       (1, row("PZ", score=.95), [])):
            accepted = self.gate.filter([item], stamp(second))
            events = tracker.observe(accepted, stamp(second))
            self.assertEqual([e["raw_text"] for e in events], expected)
        self.assertEqual(self.gate.stats["discarded"], 1)
        self.assertFalse(self.gate.pending)

    def test_high_confidence_always_wins_and_same_weak_read_stays_visible(self):
        self.gate.filter([row()], stamp(0))
        trusted = row(score=.8)
        self.assertEqual(self.gate.filter([trusted], stamp(.5)), [trusted])
        self.assertEqual(self.gate.filter([row()], stamp(1)), [row()])
        self.assertFalse(self.gate.pending)

    def test_state_is_bounded_without_dropping_trusted_messages(self):
        count = self.gate.MAX_ROWS + 5
        items = [row(y=i*30) for i in range(count)] + [row("OK"), row(score=.99)]
        self.assertEqual(self.gate.filter(items, stamp(0)), items[-2:])
        self.assertEqual(self.gate.stats["overflow"], 5)
        self.gate.clear()
        self.assertEqual(self.gate.stats["discarded"], count)


if __name__ == "__main__":
    unittest.main()
