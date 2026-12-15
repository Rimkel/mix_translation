"""Identity tests for cosmetic jitter and conservative near-duplicate association."""
import unittest

from chat_capture.models import OCRBox, Observation
from chat_capture.layout import group_messages
from chat_capture.tracking import MessageTracker


TIME = "2026-11-03T19:00:00+08:00"


def row(text, y, score=0.98):
    return Observation(text, (10, y, 450, y+20), score)


class ScrollDedupTests(unittest.TestCase):
    def wrapped(self, top=0):
        return group_messages([
            OCRBox("Alice: Please continue along the corridor and wait beside the blue", (10, top, 600, top+20), 0.99),
            OCRBox("storage box until everyone arrives.", (10, top+25, 350, top+45), 0.99),
        ], frame_width=620)[0]

    def test_scrolled_wrapped_tail_keeps_id_and_can_restore_full_message(self):
        for viewport_top in (0, 100):
            with self.subTest(viewport_top=viewport_top):
                tracker = MessageTracker()
                full = self.wrapped(viewport_top)
                initial = tracker.observe([full, row("Bo: Ready", viewport_top+50),
                                           row("Cy: Wait", viewport_top+75)], TIME, frame_top=viewport_top)
                tail = row("storage box until everyone arrives.", viewport_top, 0.99)
                partial_frame = [tail, row("Bo:Ready", viewport_top+25), row("Cy:Wait", viewport_top+50)]
                for _ in range(2):
                    self.assertEqual(tracker.observe(partial_frame, TIME, frame_top=viewport_top), [])
                    observed = tracker.snapshot()[0]
                    self.assertEqual(observed["message_id"], initial[0]["message_id"])
                    self.assertEqual(observed["raw_text"], full.raw_text)
                    self.assertEqual(observed["observed_text"], tail.raw_text)
                    self.assertEqual(observed["status"], "clipped")
                self.assertEqual(tracker.observe([full, row("Bo:Ready", viewport_top+50),
                                                 row("Cy:Wait", viewport_top+75)], TIME,
                                                frame_top=viewport_top), [])
                self.assertEqual(tracker.snapshot()[0]["message_id"], initial[0]["message_id"])

    def test_same_tail_newly_appended_is_still_a_new_message(self):
        tracker = MessageTracker()
        full = self.wrapped()
        initial = tracker.observe([full, row("Bo: Ready", 50), row("Cy: Wait", 75)], TIME)
        tail = "storage box until everyone arrives."
        self.assertEqual(tracker.observe([row(tail, 0), row("Bo: Ready", 25), row("Cy: Wait", 50)], TIME), [])
        events = tracker.observe([row(tail, 0), row("Bo: Ready", 25), row("Cy: Wait", 50), row(tail, 75)], TIME)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["raw_text"], tail)
        self.assertNotIn(events[0]["message_id"], [item["message_id"] for item in initial])

    def test_three_line_suffix_rejoins_from_history_and_survives_further_scroll(self):
        tracker = MessageTracker()
        full = group_messages([
            OCRBox("Alice: Please continue along the corridor and wait beside the blue", (10, 0, 600, 20), .99),
            OCRBox("storage area while checking the corridor for approaching players", (10, 25, 600, 45), .99),
            OCRBox("and wait until everyone arrives.", (10, 50, 350, 70), .99),
        ], frame_width=620)[0]
        self.assertEqual(full.metadata["line_count"], 3)
        initial = tracker.observe([full, row("Bo: Ready", 75), row("Cy: Wait", 100)], TIME)
        part1 = full.metadata["lines"][1]["text"]
        part2 = full.metadata["lines"][2]["text"]
        suffix = [row(part1, 0), row(part2, 25), row("Bo:Ready", 50), row("Cy:Wait", 75)]
        suffix[0].metadata["output_bbox"] = [510, 1000, 950, 1020]
        for _ in range(2):
            self.assertEqual(tracker.observe(suffix, TIME), [])
            self.assertEqual(len(tracker.current_observations), 3)
            self.assertEqual(tracker.current_observations[0].metadata["output_bbox"], [510, 1000, 950, 1045])
            self.assertEqual(tracker.snapshot()[0]["message_id"], initial[0]["message_id"])
            self.assertEqual(tracker.snapshot()[0]["raw_text"], full.raw_text)
            self.assertEqual(tracker.snapshot()[0]["observed_text"], part1+"\n"+part2)
        self.assertEqual(tracker.observe([row(part2, 0), row("Bo:Ready", 25), row("Cy:Wait", 50)], TIME), [])
        self.assertEqual(tracker.snapshot()[0]["message_id"], initial[0]["message_id"])
        self.assertEqual(tracker.observe(suffix, TIME), [])
        self.assertEqual(tracker.snapshot()[0]["message_id"], initial[0]["message_id"])
        self.assertEqual(tracker.observe([full, row("Bo: Ready", 75), row("Cy: Wait", 100)], TIME), [])
        self.assertEqual(tracker.snapshot()[0]["message_id"], initial[0]["message_id"])

    def test_unlabelled_rows_are_not_blindly_joined_without_known_suffix(self):
        tracker = MessageTracker()
        tracker.observe([self.wrapped(), row("Bo: Ready", 50), row("Cy: Wait", 75)], TIME)
        events = tracker.observe([row("A different independent sentence", 0), row("Another independent sentence", 25),
                                  row("Bo:Ready", 50), row("Cy:Wait", 75)], TIME)
        self.assertEqual(len(events), 2)
        self.assertEqual(len(tracker.current_observations), 4)

    def test_tail_without_scroll_anchors_cannot_hide_an_independent_message(self):
        tracker = MessageTracker()
        first, = tracker.observe([self.wrapped()], TIME)
        events = tracker.observe([row("storage box until everyone arrives.", 0)], TIME)
        self.assertEqual(len(events), 1)
        self.assertNotEqual(events[0]["message_id"], first["message_id"])

    def test_cosmetic_jitter_scroll_emits_only_new_message(self):
        tracker = MessageTracker()
        initial = tracker.observe([row("小明: 我带了钥匙，先别开门。", 0),
                                   row("민수: 회복약 두 개 있어요.", 30),
                                   row("ユキ: 回復アイテムはありますか？", 60)], TIME)
        updates = tracker.observe([row("민수:회복약 두 개있어요.", 0),
                                   row("ユキ：回復アイテムはありますか?", 30),
                                   row("小明: 新消息", 60)], TIME)
        self.assertEqual([item["raw_text"] for item in updates], ["小明: 新消息"])
        self.assertEqual([item["message_id"] for item in tracker.snapshot()[:2]],
                         [item["message_id"] for item in initial[1:]])
        self.assertEqual(tracker.frame_info["vertical_shift"], -30)

    def test_repeated_jitter_never_rewrites_exported_raw_or_creates_revision(self):
        tracker = MessageTracker()
        original = "小明: 我带了钥匙，先别开门。"
        first, = tracker.observe([row(original, 0)], TIME)
        for value in ("小明：我带了钥匙，先别开门。", "小明:我带了钥匙,先别开门。", original):
            self.assertEqual(tracker.observe([row(value, 0, 0.99)], TIME), [])
            self.assertEqual(tracker.snapshot()[0]["message_id"], first["message_id"])
            self.assertEqual(tracker.snapshot()[0]["raw_text"], original)
            self.assertEqual(tracker.snapshot()[0]["revision"], 1)
        self.assertEqual(tracker.stats["equivalent_observations"], 2)

    def test_genuinely_repeated_long_message_appended_after_scroll_is_new(self):
        tracker = MessageTracker()
        text = "小明: 我带了钥匙，先别开门。"
        initial = tracker.observe([row(text, 0), row("OK", 30), row("ユキ: 等待", 60)], TIME)
        updates = tracker.observe([row("OK", 0), row("ユキ:等待", 30), row(text, 60)], TIME)
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["raw_text"], text)
        self.assertNotIn(updates[0]["message_id"], [item["message_id"] for item in initial])

    def test_new_highly_similar_append_is_not_swallowed_by_old_text(self):
        tracker = MessageTracker()
        a = "Alice: Please meet me at the northern entrance after collecting the blue key."
        b = a.replace("blue", "blur")
        initial = tracker.observe([row(a, 0), row("Bo: Ready", 30), row("Cy: Wait", 60)], TIME)
        updates = tracker.observe([row("Bo:Ready", 0), row("Cy:Wait", 30), row(b, 60, 0.95)], TIME)
        self.assertEqual([item["raw_text"] for item in updates], [b])
        self.assertNotIn(updates[0]["message_id"], [item["message_id"] for item in initial])

    def test_only_tiny_lower_confidence_noise_with_neighbors_is_suppressed(self):
        tracker = MessageTracker()
        good = "Alice: Please meet me at the northern entrance after collecting the blue key."
        noisy = good.replace("blue", "blve")
        initial = tracker.observe([row("Bo: Ready", 0), row(good, 30, 0.99), row("Cy: Wait", 60)], TIME)
        updates = tracker.observe([row("Bo:Ready", 0), row(noisy, 30, 0.95), row("Cy:Wait", 60)], TIME)
        self.assertEqual(updates, [])
        self.assertEqual(tracker.snapshot()[1]["message_id"], initial[1]["message_id"])
        self.assertEqual(tracker.snapshot()[1]["raw_text"], good)
        self.assertEqual(tracker.snapshot()[1]["observed_text"], noisy)
        self.assertEqual(tracker.stats["suppressed_similar_observations"], 1)

    def test_numbers_names_high_confidence_or_no_anchors_keep_new_content(self):
        base = "Alice: Please meet at checkpoint 12 after collecting the blue key from storage."
        changes = [(base.replace("12", "13"), 0.95, True),
                   (base.replace("Alice", "Alicf"), 0.95, True),
                   (base.replace("blue", "blve"), 0.99, True),
                   (base.replace("blue", "blve"), 0.95, False)]
        for text, score, anchors in changes:
            with self.subTest(text=text, score=score, anchors=anchors):
                tracker = MessageTracker()
                prefix, suffix = ([row("Bo: Ready", 0)], [row("Cy: Wait", 60)]) if anchors else ([], [])
                initial = tracker.observe(prefix+[row(base, 30, 0.99)]+suffix, TIME)
                updates = tracker.observe(prefix+[row(text, 30, score)]+suffix, TIME)
                self.assertEqual(len(updates), 1)
                self.assertEqual(updates[0]["raw_text"], text)
                self.assertNotIn(updates[0]["message_id"], [item["message_id"] for item in initial])

    def test_lower_or_improving_scores_cannot_bypass_number_and_name_guards(self):
        base = "Alice: Please meet at checkpoint 12 after collecting the blue key from storage."
        for old_score, new_score in ((0.99, 0.8), (0.7, 0.99)):
            for changed in (base.replace("12", "13"), base.replace("Alice", "Alicf")):
                with self.subTest(old_score=old_score, new_score=new_score, changed=changed):
                    tracker = MessageTracker()
                    initial = tracker.observe([row("Bo: Ready", 0), row(base, 30, old_score),
                                               row("Cy: Wait", 60)], TIME)
                    updates = tracker.observe([row("Bo:Ready", 0), row(changed, 30, new_score),
                                               row("Cy:Wait", 60)], TIME)
                    self.assertEqual(len(updates), 1)
                    self.assertNotEqual(updates[0]["message_id"], initial[1]["message_id"])
                    self.assertEqual(updates[0]["revision"], 1)
                    self.assertEqual(updates[0]["raw_text"], changed)

    def test_score_supported_digit_glyph_correction_is_still_a_revision(self):
        tracker = MessageTracker()
        first, = tracker.observe([row("Alice: Meet at gate l", 0, .6)], TIME)
        fixed, = tracker.observe([row("Alice: Meet at gate 1", 0, .99)], TIME)
        self.assertEqual(fixed["message_id"], first["message_id"])
        self.assertEqual(fixed["revision"], 2)
        self.assertEqual(fixed["raw_text"], "Alice: Meet at gate 1")


if __name__ == "__main__":
    unittest.main()
