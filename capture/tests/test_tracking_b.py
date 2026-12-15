"""Adversarial frame sequences; fixtures assert tracking, not OCR quality.

Every identity assertion has visible geometry/order anchors. Identical content
replaced at identical geometry without other evidence is intentionally excluded:
that case is unobservable from OCR text boxes alone.
"""
from datetime import datetime, timedelta
import unittest

from chat_capture.models import Observation
from chat_capture.tracking import MessageTracker


def at(second):
    return (datetime.fromisoformat("2026-10-31T10:00:00+08:00")
            + timedelta(seconds=second)).isoformat()


def row(text, y, confidence=0.98, x=10):
    return Observation(text, (x, y, x + 250, y + 18), confidence)


def visible(tracker):
    return tracker.snapshot()


class TrackingBTests(unittest.TestCase):
    def test_occluded_middle_row_recovers_original_id(self):
        tracker = MessageTracker()
        initial = tracker.observe([row("Alice: Start here", 0), row("Bo: Bring the map", 30),
                                   row("Carol: Wait below", 60)], at(0))
        self.assertEqual(tracker.observe([row("Alice: Start here", 0), row("Carol: Wait below", 60)], at(1)), [])
        self.assertEqual(len(visible(tracker)), 2, "hidden rows are retained internally, not claimed visible")
        self.assertEqual(tracker.observe([row("Alice: Start here", 0), row("Bo: Bring the map", 30),
                                          row("Carol: Wait below", 60)], at(2)), [])
        self.assertEqual([r["message_id"] for r in visible(tracker)], [e["message_id"] for e in initial])

    def test_occluded_row_moves_with_scroll_and_recovers(self):
        tracker = MessageTracker(max_missed_frames=3)
        initial = tracker.observe([row("Alice: Start here", 0), row("Bo: Bring the map", 30),
                                   row("Carol: Wait below", 60), row("Dora: Hold position", 90)], at(0))
        self.assertEqual(tracker.observe([row("Alice: Start here", 0), row("Carol: Wait below", 60),
                                          row("Dora: Hold position", 90)], at(1)), [])
        added = tracker.observe([row("Carol: Wait below", 30), row("Dora: Hold position", 60),
                                 row("Erin: New message", 90)], at(2))
        self.assertEqual([e["raw_text"] for e in added], ["Erin: New message"])
        self.assertEqual(tracker.observe([row("Bo: Bring the map", 0), row("Carol: Wait below", 30),
                                          row("Dora: Hold position", 60), row("Erin: New message", 90)], at(3)), [])
        self.assertEqual(visible(tracker)[0]["message_id"], initial[1]["message_id"])

    def test_hidden_duplicate_recovers_without_stealing_visible_duplicate(self):
        tracker = MessageTracker()
        initial = tracker.observe([row("Alice: Start here", 0), row("OK", 30),
                                   row("OK", 60), row("Bo: Hold position", 90)], at(0))
        self.assertEqual(tracker.observe([row("Alice: Start here", 0), row("OK", 60),
                                          row("Bo: Hold position", 90)], at(1)), [])
        self.assertEqual(visible(tracker)[1]["message_id"], initial[2]["message_id"])
        self.assertEqual(tracker.observe([row("Alice: Start here", 0), row("OK", 30),
                                          row("OK", 60), row("Bo: Hold position", 90)], at(2)), [])
        self.assertEqual([r["message_id"] for r in visible(tracker)], [e["message_id"] for e in initial])

    def test_short_empty_ocr_gap_keeps_identity_but_snapshot_is_empty(self):
        tracker = MessageTracker(max_missed_frames=3)
        first = tracker.observe([row("Alice: Start here", 0), row("Bo: Hold position", 30)], at(0))
        self.assertEqual(tracker.observe([], at(1)), [])
        self.assertEqual(visible(tracker), [])
        self.assertEqual(tracker.observe([row("Alice: Start here", 0), row("Bo: Hold position", 30)], at(2)), [])
        self.assertEqual([r["message_id"] for r in visible(tracker)], [e["message_id"] for e in first])

    def test_frame_retention_expires_after_long_occlusion(self):
        tracker = MessageTracker(max_missed_frames=1)
        old = tracker.observe([row("Alice: Start here", 0)], at(0))[0]
        tracker.observe([], at(1))
        tracker.observe([], at(2))
        new = tracker.observe([row("Alice: Start here", 0)], at(3))
        self.assertEqual(len(new), 1)
        self.assertNotEqual(new[0]["message_id"], old["message_id"])
        self.assertEqual(new[0]["revision"], 1)

    def test_large_timestamp_gap_expires_even_without_many_frames(self):
        tracker = MessageTracker(max_gap_seconds=5)
        old = tracker.observe([row("Alice: Start here", 0)], at(0))[0]
        new = tracker.observe([row("Alice: Start here", 0)], at(20))
        self.assertEqual(len(new), 1)
        self.assertNotEqual(new[0]["message_id"], old["message_id"])

    def test_hidden_track_memory_remains_bounded_during_long_nonoverlap_sequence(self):
        tracker = MessageTracker(max_missed_frames=3, max_gap_seconds=1000)
        all_ids = set()
        for second in range(20):
            events = tracker.observe([row(f"Unique message number {second}", second * 30)], at(second))
            self.assertEqual(len(events), 1)
            all_ids.add(events[0]["message_id"])
            self.assertEqual(len(visible(tracker)), 1)
        self.assertEqual(len(all_ids), 20)
        self.assertLessEqual(tracker.stats["peak_tracks"], 4)
        self.assertGreaterEqual(tracker.stats["expired_tracks"], 16)

    def test_anchored_low_confidence_degradation_does_not_replace_accepted_text(self):
        tracker = MessageTracker()
        good = "Rin: Bring the blue key"
        bad = "Rin: Bring the blve key"
        first = tracker.observe([row("Alice: Start here", 0), row(good, 30), row("Bo: Hold position", 60)], at(0))
        for second, text, confidence in ((1, bad, 0.50), (2, bad, 0.55), (3, good, 0.96)):
            with self.subTest(second=second):
                self.assertEqual(tracker.observe([row("Alice: Start here", 0), row(text, 30, confidence),
                                                  row("Bo: Hold position", 60)], at(second)), [])
                target = visible(tracker)[1]
                self.assertEqual(target["message_id"], first[1]["message_id"])
                self.assertEqual(target["raw_text"], good)
                self.assertEqual(target["revision"], 1)

    def test_unanchored_degradation_is_not_silently_assumed_same_message(self):
        tracker = MessageTracker()
        old = tracker.observe([row("Rin: Bring the blue key", 30)], at(0))[0]
        new = tracker.observe([row("Rin: Bring the blve key", 30, 0.50)], at(1))
        self.assertEqual(len(new), 1)
        self.assertNotEqual(new[0]["message_id"], old["message_id"])

    def test_former_low_score_alias_does_not_hide_high_confidence_new_text(self):
        tracker = MessageTracker()
        first = tracker.observe([row("Alice: Start here", 0), row("Rin: Bring the blue key", 30),
                                 row("Bo: Hold position", 60)], at(0))
        bad = "Rin: Bring the blve key"
        self.assertEqual(tracker.observe([row("Alice: Start here", 0), row(bad, 30, 0.50),
                                          row("Bo: Hold position", 60)], at(1)), [])
        events = tracker.observe([row("Alice: Start here", 0), row(bad, 30, 0.99),
                                  row("Bo: Hold position", 60)], at(2))
        self.assertEqual(len(events), 1)
        self.assertNotEqual(events[0]["message_id"], first[1]["message_id"])
        self.assertEqual(events[0]["raw_text"], bad)
        self.assertEqual(events[0]["revision"], 1)

    def test_former_low_score_alias_requires_fresh_anchor_evidence(self):
        tracker = MessageTracker()
        first = tracker.observe([row("Alice: Start here", 0), row("Rin: Bring the blue key", 30),
                                 row("Bo: Hold position", 60)], at(0))
        bad = "Rin: Bring the blve key"
        self.assertEqual(tracker.observe([row("Alice: Start here", 0), row(bad, 30, 0.50),
                                          row("Bo: Hold position", 60)], at(1)), [])
        events = tracker.observe([row(bad, 30, 0.50)], at(2))
        self.assertEqual(len(events), 1)
        self.assertNotEqual(events[0]["message_id"], first[1]["message_id"])
        self.assertEqual(events[0]["raw_text"], bad)
        self.assertEqual(events[0]["revision"], 1)

    def test_anchored_partial_prefix_occlusion_keeps_full_accepted_text(self):
        tracker = MessageTracker()
        good = "Alice: Meet at the eastern gate"
        first = tracker.observe([row("Anchor: Start here", 0), row(good, 30, 0.99),
                                 row("Carol: Ready below", 60)], at(0))
        partial = Observation("Alice: Meet at the", (10, 30, 140, 48), 0.50)
        self.assertEqual(tracker.observe([row("Anchor: Start here", 0), partial,
                                          row("Carol: Ready below", 60)], at(1)), [])
        self.assertEqual(visible(tracker)[1]["message_id"], first[1]["message_id"])
        self.assertEqual(visible(tracker)[1]["raw_text"], good)
        self.assertEqual(visible(tracker)[1]["revision"], 1)
        self.assertEqual(tracker.observe([row("Anchor: Start here", 0), row(good, 30, 0.98),
                                          row("Carol: Ready below", 60)], at(2)), [])
        self.assertEqual(visible(tracker)[1]["message_id"], first[1]["message_id"])

    def test_low_confidence_correction_after_occlusion_keeps_id_and_revision(self):
        tracker = MessageTracker()
        initial = tracker.observe([row("Alice: Start here", 0), row("Rin: Bring the blve key", 30, 0.60),
                                   row("Bo: Hold position", 60)], at(0))
        tracker.observe([row("Alice: Start here", 0), row("Bo: Hold position", 60)], at(1))
        events = tracker.observe([row("Alice: Start here", 0), row("Rin: Bring the blue key", 30, 0.98),
                                  row("Bo: Hold position", 60)], at(2))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["message_id"], initial[1]["message_id"])
        self.assertEqual(events[0]["revision"], 2)

    def test_two_new_identical_rows_after_scroll_each_get_new_id(self):
        tracker = MessageTracker()
        old = tracker.observe([row("Alice: Start here", 0), row("OK", 30), row("OK", 60),
                               row("Bo: Hold position", 90)], at(0))
        new = tracker.observe([row("OK", 0), row("OK", 30), row("Bo: Hold position", 60),
                               row("OK", 90), row("OK", 120)], at(1))
        self.assertEqual([e["raw_text"] for e in new], ["OK", "OK"])
        self.assertEqual(len({e["message_id"] for e in new}), 2)
        self.assertTrue({e["message_id"] for e in new}.isdisjoint({e["message_id"] for e in old}))
        self.assertEqual([r["message_id"] for r in visible(tracker)[:3]], [e["message_id"] for e in old[1:]])

    def test_high_confidence_similar_replacement_with_anchors_is_new(self):
        tracker = MessageTracker()
        first = tracker.observe([row("Alice: Start here", 0), row("Rin: Meet at gate 1", 30, 0.99),
                                 row("Bo: Hold position", 60)], at(0))
        events = tracker.observe([row("Alice: Start here", 0), row("Rin: Meet at gate 2", 30, 0.99),
                                  row("Bo: Hold position", 60)], at(1))
        self.assertEqual(len(events), 1)
        self.assertNotEqual(events[0]["message_id"], first[1]["message_id"])
        self.assertEqual(events[0]["revision"], 1)


if __name__ == "__main__":
    unittest.main()
