"""Exercise the real host polling method without creating or controlling windows."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from PySide6.QtCore import QPoint, QRect

from desktop_interaction.app import TestHost as HostMethods
from desktop_interaction.backend import MockBackend, append_jsonl
from desktop_interaction.core import Controller, Snapshot, State, UnsafeInput
from desktop_interaction.protocol import new_event


class Adapter:
    def __init__(self):
        self.text, self.activity = "原始草稿", 0
        self.focused = True
        self.writes = []

    def read(self):
        if not self.focused:
            raise UnsafeInput("focus_changed")
        return Snapshot(self.text, "window-1", "control-1", self.activity)

    def replace(self, expected, text):
        if self.read() != expected:
            raise UnsafeInput("snapshot_changed")
        self.text, self.activity = text, self.activity + 1
        self.writes.append(text)
        return self.read()

    def copy(self, text):
        raise AssertionError("Inbox processing must not modify clipboard")


class Text:
    def __init__(self):
        self.text = ""

    def toPlainText(self):
        return self.text

    def setPlainText(self, text):
        self.text = text

    def setText(self, text):
        self.text = text


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(__file__).resolve().parents[1] / ".test-tmp" / uuid4().hex
        self.directory.mkdir(parents=True)
        self.path = self.directory / "inbox.jsonl"
        self.adapter = Adapter()
        self.events, self.notices, self.chats = [], [], []
        self.controller = Controller(self.adapter, MockBackend(delay=60, clock=lambda: 0),
                                     timeout=120, clock=lambda: 0, emit=self.events.append,
                                     notify=self.notices.append, display_chat=self.chats.append)
        self.host = SimpleNamespace(
            args=SimpleNamespace(inbox=self.path), _inbox_signature=None, _inbox_seen=set(),
            controller=self.controller, recovery_text=Text(), capture_warning=Text(),
            status=self.notices.append,
            chat=SimpleNamespace(rect=lambda: QRect(0, 0, 100, 100), mapToGlobal=lambda point: QPoint(0, 0)),
            overlay=SimpleNamespace(_candidate_data=[], show_candidates=lambda candidates: None,
                                    frameGeometry=lambda: QRect(300, 300, 100, 100), setVisible=lambda visible: None),
        )
        self.request = self.controller.request()

    def tearDown(self):
        for child in self.directory.iterdir():
            child.unlink()
        self.directory.rmdir()

    def proposal(self, request=None):
        generated = []
        mock = MockBackend(translated_text="Matching JSONL translation", clock=lambda: 0)
        mock.submit(request or self.request, generated.append)
        mock.poll()
        return generated[0]

    def tick(self):
        HostMethods.tick(self.host)

    def outcomes(self):
        return [event["payload"]["outcome"] for event in self.events if event["type"] == "draft.result"]

    def test_matching_current_proposal_applies_and_records_verified_replacement(self):
        append_jsonl(self.path, self.proposal())
        self.tick()
        self.assertEqual(self.adapter.text, "Matching JSONL translation")
        self.assertEqual(self.outcomes(), ["applied"])
        self.assertEqual(self.events[-1]["payload"]["reason"], "replacement_verified_not_sent")
        self.assertEqual(self.controller.recovery.original, "原始草稿")

    def test_old_request_id_is_ignored_without_cancelling_current_request(self):
        proposal = self.proposal()
        proposal["request_id"] = "old-recorded-request"
        append_jsonl(self.path, proposal)
        self.tick()
        self.assertEqual(self.adapter.text, "原始草稿")
        self.assertEqual(self.adapter.writes, [])
        self.assertEqual(self.outcomes(), [])
        self.assertEqual(self.controller.state, State.WAITING)

    def test_partial_line_is_not_delivered_until_newline_arrives(self):
        encoded = json.dumps(self.proposal(), ensure_ascii=False).encode("utf-8")
        self.path.write_bytes(encoded)
        self.tick()
        self.assertEqual(self.adapter.writes, [])
        self.assertEqual(self.host._inbox_seen, set())
        with self.path.open("ab") as output:
            output.write(b"\n")
        self.tick()
        self.assertEqual(self.outcomes(), ["applied"])

    def test_bom_is_rejected_without_any_write(self):
        encoded = json.dumps(self.proposal(), ensure_ascii=False).encode("utf-8")
        self.path.write_bytes(b"\xef\xbb\xbf" + encoded + b"\n")
        self.tick()
        self.assertEqual(self.adapter.writes, [])
        self.assertEqual(self.outcomes(), [])
        self.assertTrue(any("BOM" in notice for notice in self.notices))

    def test_repeated_ticks_and_appends_never_apply_same_event_twice(self):
        proposal = self.proposal()
        append_jsonl(self.path, proposal)
        self.tick()
        self.tick()
        append_jsonl(self.path, proposal)
        self.tick()
        self.assertEqual(len(self.adapter.writes), 1)
        self.assertEqual(self.outcomes(), ["applied"])
        self.assertEqual(self.host._inbox_seen, {proposal["event_id"]})

    def test_complete_line_before_partial_tail_is_not_partially_replayed(self):
        encoded = json.dumps(self.proposal(), ensure_ascii=False).encode("utf-8")
        self.path.write_bytes(encoded + b"\n{\"schema_version\":")
        self.tick()
        self.assertEqual(self.adapter.writes, [])
        self.assertEqual(self.host._inbox_seen, set())

    def test_display_only_event_is_delivered_once_after_file_append(self):
        chat = new_event("chat.translated", "demo-001", None, {
            "source_message_id": "chat-1", "source_revision": 1,
            "translated_text": "仅显示", "target_language": "zh-CN",
            "detected_source_language": "en", "status": "ready",
        })
        append_jsonl(self.path, chat)
        self.tick()
        append_jsonl(self.path, self.proposal())
        self.tick()
        self.assertEqual(self.chats, [chat])
        self.assertEqual(len(self.adapter.writes), 1)

    def test_focus_change_before_arrival_revokes_matching_proposals_authority(self):
        append_jsonl(self.path, self.proposal())
        self.adapter.focused = False
        self.tick()
        self.assertEqual(self.adapter.writes, [])
        self.assertEqual(self.adapter.text, "原始草稿")
        self.assertEqual(self.outcomes(), ["cancelled"])


if __name__ == "__main__":
    unittest.main()
