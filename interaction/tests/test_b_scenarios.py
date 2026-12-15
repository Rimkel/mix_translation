"""B scenarios with the real queueing MockBackend, without desktop or sleeps.

Every late-response assertion also checks that its callback actually arrived.
These complement the separately recorded Windows desktop scenarios.
"""
import unittest

from desktop_interaction.backend import MockBackend
from desktop_interaction.core import Controller, Snapshot, State, UnsafeInput


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Input:
    """Independent focus and activity history, including edits undone to equality."""
    def __init__(self):
        self.text = "最初的草稿"
        self.activity = 0
        self.focused = True
        self.composing = False
        self.writes = []

    def read(self):
        if not self.focused:
            raise UnsafeInput("focus_changed")
        if self.composing:
            raise UnsafeInput("ime_composing")
        return Snapshot(self.text, "verified-host-window", "configured-draft-input", self.activity)

    def replace(self, expected, text):
        if self.read() != expected:
            raise UnsafeInput("atomic_compare_failed")
        self.writes.append(text)
        self.text = text
        self.activity += 1
        return self.read()

    def copy(self, text):
        raise AssertionError("B automatic scenarios must never touch the clipboard")

    def edit(self, text):
        self.text = text
        self.activity += 1

    def focus(self, focused):
        self.focused = focused
        self.activity += 1


class RecordingMock(MockBackend):
    """Observe real scheduled callback delivery without altering its authority."""
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.arrivals = []

    def submit(self, request, callback):
        def delivered(event):
            self.arrivals.append(event)
            callback(event)
        super().submit(request, delivered)


class Harness:
    def __init__(self, *, mode="delay", delay=10, timeout=30, retain_cancelled=True):
        self.clock, self.input = Clock(), Input()
        self.events, self.notices = [], []
        self.backend = RecordingMock(
            mode=mode, delay=delay, retain_cancelled=retain_cancelled, clock=self.clock,
            translated_text="version={draft_version}; original={original_text}",
        )
        self.controller = Controller(self.input, self.backend, timeout=timeout,
                                     clock=self.clock, emit=self.events.append,
                                     notify=self.notices.append)

    def advance(self, now):
        self.clock.now = now
        self.controller.tick()

    def outcomes(self):
        return [(e["request_id"], e["payload"]["outcome"], e["payload"]["reason"])
                for e in self.events if e["type"] == "draft.result"]

    def arrivals(self):
        return [e["request_id"] for e in self.backend.arrivals]


class BScenarioTests(unittest.TestCase):
    def test_switch_away_return_and_new_request_reject_late_old_proposal(self):
        h = Harness()
        old = h.controller.request()
        h.clock.now = 1
        h.input.focus(False)
        h.controller.tick()
        self.assertEqual(h.outcomes(), [(old["request_id"], "cancelled", "focus_changed")])
        h.clock.now = 2
        h.input.focus(True)
        h.input.edit("返回窗口后输入的新草稿")
        current = h.controller.request()
        h.advance(10)
        self.assertEqual(h.arrivals(), [old["request_id"]])
        self.assertEqual(h.input.text, "返回窗口后输入的新草稿")
        self.assertEqual(h.input.writes, [])
        self.assertFalse(h.controller.pending.terminal)
        self.assertEqual(h.controller.state, State.WAITING)
        self.assertEqual(h.controller.pending.request["request_id"], current["request_id"])
        h.advance(12)
        self.assertEqual(h.arrivals(), [old["request_id"], current["request_id"]])
        self.assertEqual(h.input.writes, ["version=2; original=返回窗口后输入的新草稿"])

    def test_switch_away_and_back_between_ticks_invalidates_even_identical_text(self):
        h = Harness()
        original = h.input.text
        old = h.controller.request()
        h.input.focus(False)
        h.input.focus(True)
        h.advance(10)
        self.assertEqual(h.arrivals(), [old["request_id"]])
        self.assertEqual(h.input.text, original)
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.outcomes()[0][1:], ("cancelled", "draft_focus_or_activity_changed"))

    def test_new_hotkey_held_revokes_old_response_before_next_request_exists(self):
        h = Harness(delay=5)
        old = h.controller.request()
        h.clock.now = 1
        h.controller.waiting_release()
        h.advance(5)
        self.assertEqual(h.arrivals(), [old["request_id"]])
        self.assertEqual(h.controller.state, State.RELEASE)
        self.assertEqual(h.controller.version, 1)
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.outcomes(), [(old["request_id"], "cancelled", "superseded_by_hotkey")])
        h.clock.now = 6
        current = h.controller.request()
        self.assertNotEqual(old["request_id"], current["request_id"])
        h.advance(11)
        self.assertEqual(h.arrivals(), [old["request_id"], current["request_id"]])
        self.assertEqual(h.input.writes, ["version=2; original=最初的草稿"])

    def test_repeated_hotkeys_deliver_new_version_before_old_without_overwrite(self):
        h = Harness(mode="out_of_order", delay=4)
        old = h.controller.request()  # t=8
        h.clock.now = 1
        h.controller.waiting_release()
        current = h.controller.request()  # t=5
        h.advance(5)
        expected = "version=2; original=最初的草稿"
        self.assertEqual(h.input.text, expected)
        self.assertEqual(h.arrivals(), [current["request_id"]])
        h.advance(8)
        self.assertEqual(h.arrivals(), [current["request_id"], old["request_id"]])
        self.assertEqual(h.input.text, expected)
        self.assertEqual(h.input.writes, [expected])
        self.assertEqual([v[1] for v in h.outcomes()], ["cancelled", "applied"])

    def test_out_of_order_old_result_cannot_overwrite_edits_after_new_result(self):
        h = Harness(mode="out_of_order", delay=4)
        old = h.controller.request()
        h.clock.now = 1
        h.input.edit("新版原文")
        current = h.controller.request()
        h.advance(5)
        self.assertEqual(h.input.text, "version=2; original=新版原文")
        h.clock.now = 6
        h.input.edit("用户在新版译文后又输入的内容")
        h.advance(8)
        self.assertEqual(h.arrivals(), [current["request_id"], old["request_id"]])
        self.assertEqual(h.input.text, "用户在新版译文后又输入的内容")
        self.assertEqual(h.input.writes, ["version=2; original=新版原文"])
        self.assertEqual(h.controller.recovery.original, "新版原文")
        self.assertEqual(h.controller.recovery.translated, "version=2; original=新版原文")

    def test_timeout_and_late_ready_preserve_new_unrequested_text(self):
        h = Harness(delay=10, timeout=3)
        old = h.controller.request()
        h.advance(3)
        self.assertEqual(h.outcomes(), [(old["request_id"], "cancelled", "timeout")])
        h.input.edit("超时后用户继续输入的新草稿")
        h.advance(10)
        self.assertEqual(h.arrivals(), [old["request_id"]])
        self.assertEqual(h.input.text, "超时后用户继续输入的新草稿")
        self.assertEqual(h.input.writes, [])
        self.assertEqual(len(h.outcomes()), 1)

    def test_timed_out_old_result_cannot_cancel_or_apply_during_new_request_wait(self):
        h = Harness(delay=10, timeout=3)
        old = h.controller.request()
        h.advance(3)
        h.clock.now = 4
        h.controller.timeout = 20
        h.backend.delay = 15
        h.input.edit("有效的新请求草稿")
        current = h.controller.request()
        h.advance(10)
        self.assertEqual(h.arrivals(), [old["request_id"]])
        self.assertEqual(h.input.text, "有效的新请求草稿")
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.controller.pending.request["request_id"], current["request_id"])
        self.assertFalse(h.controller.pending.terminal)
        h.advance(19)
        self.assertEqual(h.arrivals(), [old["request_id"], current["request_id"]])
        self.assertEqual(h.input.writes, ["version=2; original=有效的新请求草稿"])

    def test_callback_exactly_at_deadline_rechecks_timeout_without_a_prior_tick(self):
        h = Harness(delay=3, timeout=3)
        old = h.controller.request()
        h.clock.now = 3
        h.backend.poll()  # Deliver first; Controller.tick has not revoked anything yet.
        self.assertEqual(h.arrivals(), [old["request_id"]])
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.outcomes()[0][1], "cancelled")
        self.assertIn("timeout", h.outcomes()[0][2])

    def test_ime_composition_in_wait_rejects_genuinely_delivered_proposal(self):
        h = Harness()
        old = h.controller.request()
        h.input.composing = True
        h.advance(10)
        self.assertEqual(h.arrivals(), [old["request_id"]])
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.outcomes()[0][1:], ("cancelled", "ime_composing"))
        self.assertEqual(h.input.text, "最初的草稿")

    def test_edit_then_undo_in_wait_rejects_genuinely_delivered_proposal(self):
        h = Harness()
        old = h.controller.request()
        original = h.input.text
        h.input.edit(original + " edited")
        h.input.edit(original)
        h.advance(10)
        self.assertEqual(h.arrivals(), [old["request_id"]])
        self.assertEqual(h.input.writes, [])
        self.assertEqual(h.input.text, original)
        self.assertEqual(h.outcomes()[0][1:], ("cancelled", "draft_focus_or_activity_changed"))

    def test_retained_cancelled_delivery_is_opt_in_for_delay_mode(self):
        h = Harness(retain_cancelled=False)
        h.controller.request()
        h.controller.cancel()
        h.advance(10)
        self.assertEqual(h.arrivals(), [])
        self.assertEqual(h.input.writes, [])


if __name__ == "__main__":
    unittest.main()
