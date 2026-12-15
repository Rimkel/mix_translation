"""Message boundaries that geometry and a high OCR score cannot prove away."""
import unittest

from chat_capture.layout import group_messages
from chat_capture.models import OCRBox, Observation
from chat_capture.tracking import MessageTracker


TIME = "2026-12-15T10:00:00+08:00"


def row(text, y, score):
    return Observation(text, (4, y, 300, y+20), score)


class ConservativeBoundariesTests(unittest.TestCase):
    def test_indented_short_reply_after_complete_sentence_is_independent(self):
        for first, reply in (("Alice: Where are you?", "OK"), ("小明：准备好了吗？", "好了"),
                             ("Alice: Ready!", "?"), ("민수: 출발할까요?", "네")):
            with self.subTest(first=first, reply=reply):
                messages = group_messages([OCRBox(first, (0, 0, 240, 20), .98),
                                           OCRBox(reply, (62, 24, 95, 44), .96)], frame_width=400)
                self.assertEqual([m.raw_text for m in messages], [first, reply])

    def test_short_indented_tail_can_finish_an_incomplete_sentence(self):
        messages = group_messages([OCRBox("Alice: Let's meet at the", (0, 0, 380, 20), .98),
                                   OCRBox("gate", (62, 24, 108, 44), .96)], frame_width=400)
        self.assertEqual([m.raw_text for m in messages], ["Alice: Let's meet at the\ngate"])

    def test_explicit_english_negation_changes_are_not_ocr_revisions_or_degradations(self):
        pairs = (("Alice: I can help you", "Alice: I cannot help you"),
                 ("Alice: We should wait at the entrance", "Alice: We should NOT wait at the entrance"),
                 ("Alice: They should join us right away", "Alice: They shouldn't join us right away"),
                 ("Alice: We can wait by the gate", "Alice: We can’t wait by the gate"))
        for before, after in pairs:
            for a, b in ((before, after), (after, before)):
                for old, new in ((.82, .99), (.99, .82)):
                    with self.subTest(a=a, b=b, old=old, new=new):
                        tracker = MessageTracker()
                        bounds = [row("Top", 0, .99), row("Bottom", 60, .99)]
                        previous = tracker.observe([*bounds, row(a, 30, old)], TIME)
                        update, = tracker.observe([*bounds, row(b, 30, new)], TIME)
                        self.assertEqual(update["raw_text"], b)
                        self.assertEqual(update["revision"], 1)
                        self.assertNotEqual(previous[1]["message_id"], update["message_id"])

    def test_word_boundary_changes_do_not_disappear_or_trigger_a_revision(self):
        for old, new in ((.99, .99), (.7, .99), (.99, .7)):
            with self.subTest(old=old, new=new):
                tracker = MessageTracker()
                before, = tracker.observe([row("A: now here", 30, old)], TIME)
                update, = tracker.observe([row("A: nowhere", 30, new)], TIME)
                self.assertNotEqual(before["message_id"], update["message_id"])
                self.assertEqual(update["revision"], 1)

    def test_jitter_around_words_punctuation_and_hangul_still_tracks_scroll(self):
        tracker = MessageTracker()
        initial = tracker.observe([row("Earlier", 0, .95), row("A: Ready now!", 30, .99),
                                   row("민수: 회복약 두 개 있어요.", 60, .99)], TIME)
        events = tracker.observe([row("A：Ready  now !", 0, .97),
                                  row("민수:회복약 두 개있어요.", 30, .97),
                                  row("OK", 60, .98)], TIME)
        self.assertEqual([item["raw_text"] for item in events], ["OK"])
        self.assertEqual([o["message_id"] for o in tracker.snapshot()[:2]],
                         [o["message_id"] for o in initial[1:]])
