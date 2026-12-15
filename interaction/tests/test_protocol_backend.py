import copy
import json
import unittest
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from desktop_interaction.backend import MockBackend, ReplayBackend, append_jsonl, read_jsonl
from desktop_interaction.protocol import ProtocolError, new_event, text_sha256, validate_event


@contextmanager
def writable_test_directory():
    # Python 3.13's private TemporaryDirectory ACL can exclude the managed
    # Windows process token; ordinary workspace directories retain its access.
    directory = Path(__file__).resolve().parents[1] / ".test-tmp" / uuid4().hex
    directory.mkdir(parents=True)
    try:
        yield directory
    finally:
        for child in directory.iterdir():
            child.unlink()
        directory.rmdir()


def request(request_id="request-1", text="  原文\r\n第二行  ", version=1, explicit=None):
    return new_event("draft.requested", "demo-001", request_id, {
        "draft_id": "draft-1", "draft_version": version, "original_text": text,
        "original_text_sha256": text_sha256(text), "native_language": "zh-CN",
        "context_cutoff": None, "explicit_target": explicit,
    })


class ProtocolTests(unittest.TestCase):
    def test_hash_is_exact_utf8_without_whitespace_or_newline_normalization(self):
        event = request()
        digest = event["payload"]["original_text_sha256"]
        self.assertNotEqual(digest, text_sha256(event["payload"]["original_text"].strip()))
        self.assertNotEqual(digest, text_sha256(event["payload"]["original_text"].replace("\r\n", "\n")))
        event["payload"]["original_text"] += " "
        with self.assertRaises(ProtocolError):
            validate_event(event)

    def test_envelope_rejects_missing_timezone_or_bad_session(self):
        for key, value in (("schema_version", "2"), ("created_at", "2026-10-31T01:02:03"),
                           ("session_id", ""), ("request_id", None)):
            with self.subTest(key=key):
                event = request()
                event[key] = value
                with self.assertRaises(ProtocolError):
                    validate_event(event)

    def test_ready_requires_explicit_language_and_structured_associations(self):
        received = []
        backend = MockBackend()
        backend.submit(request(), received.append)
        backend.poll()
        event = received[0]
        self.assertEqual(event["payload"]["target"]["language"], "en")
        for key, value in (("language", None), ("author_hint", 2)):
            invalid = copy.deepcopy(event)
            invalid["payload"]["target"][key] = value
            with self.assertRaises(ProtocolError):
                validate_event(invalid)

    def test_chat_requires_null_request_and_failed_error(self):
        payload = {"source_message_id": "m-1", "source_revision": 0,
                   "translated_text": None, "target_language": "zh-CN",
                   "detected_source_language": None, "status": "failed",
                   "error": {"code": "translation_failed", "message": "Unavailable"}}
        event = new_event("chat.translated", "demo-001", None, payload)
        event["request_id"] = "request-1"
        with self.assertRaises(ProtocolError):
            validate_event(event)
        event["request_id"] = None
        del event["payload"]["error"]
        with self.assertRaises(ProtocolError):
            validate_event(event)

    def test_jsonl_roundtrip_exact_unicode_no_bom(self):
        with writable_test_directory() as directory:
            path = Path(directory) / "events.jsonl"
            events = [request(text="原文\u2028继续"), request("request-2")]
            for event in events:
                append_jsonl(path, event)
            self.assertFalse(path.read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertEqual(read_jsonl(path), events)
            self.assertEqual(len(path.read_bytes().split(b"\n")), 3)

    def test_jsonl_refuses_bom_invalid_lines_and_missing_append_boundary(self):
        with writable_test_directory() as directory:
            path = Path(directory) / "events.jsonl"
            for content in (b"\xef\xbb\xbf{}\n", b"{}\n", b"\n", b"NaN\n", b"\xff\n"):
                with self.subTest(content=content):
                    path.write_bytes(content)
                    with self.assertRaises(ProtocolError):
                        read_jsonl(path)
            path.write_text(json.dumps(request()), encoding="utf-8")
            with self.assertRaises(ProtocolError):
                append_jsonl(path, request())


class MockBackendTests(unittest.TestCase):
    def test_poll_delivery_matching_request_and_cancellation(self):
        received = []
        backend = MockBackend(delay=2, clock=lambda: 10)
        req = request()
        backend.submit(req, received.append)
        backend.poll(11)
        self.assertEqual(received, [])
        backend.poll(12)
        proposal = received[0]
        self.assertEqual(proposal["request_id"], req["request_id"])
        for key in ("draft_id", "draft_version", "original_text_sha256"):
            self.assertEqual(proposal["payload"][key], req["payload"][key])
        backend.submit(request("cancel-me"), received.append)
        backend.cancel("cancel-me")
        backend.poll(99)
        self.assertEqual(len(received), 1)

    def test_out_of_order_retains_cancelled_old_response(self):
        received = []
        backend = MockBackend(mode="out_of_order", delay=1, clock=lambda: 0)
        backend.submit(request("old"), received.append)
        backend.cancel("old")
        backend.submit(request("current", version=2), received.append)
        backend.poll(1)
        self.assertEqual([event["request_id"] for event in received], ["current"])
        backend.poll(2)
        self.assertEqual([event["request_id"] for event in received], ["current", "old"])

    def test_failure_ambiguity_stale_and_hash_mismatch(self):
        for mode in ("fail", "ambiguous", "stale", "hash_mismatch"):
            with self.subTest(mode=mode):
                received = []
                backend = MockBackend(mode=mode)
                backend.submit(request(), received.append)
                backend.poll()
                proposal = received[0]["payload"]
                if mode == "fail":
                    self.assertEqual(proposal["status"], "failed")
                elif mode == "ambiguous":
                    self.assertEqual(len(proposal["candidates"]), 2)
                    chosen = proposal["candidates"][1]
                    received.clear()
                    backend.submit(request("selected", explicit={"message_id": chosen["message_id"],
                                                                 "language": chosen["language"]}), received.append)
                    backend.poll()
                    self.assertEqual(received[0]["payload"]["status"], "ready")
                    self.assertEqual(received[0]["payload"]["target"]["language"], "ja")
                elif mode == "stale":
                    self.assertNotEqual(proposal["draft_version"], 1)
                else:
                    self.assertNotEqual(proposal["original_text_sha256"], request()["payload"]["original_text_sha256"])

    def test_replay_preserves_ids_instead_of_granting_new_authority(self):
        recorded = []
        mock = MockBackend()
        mock.submit(request("old-recorded"), recorded.append)
        mock.poll()
        received = []
        replay = ReplayBackend(recorded, delay=1, clock=lambda: 0)
        replay.submit(request("current-live"), received.append)
        replay.poll(0.5)
        self.assertEqual(received, [])
        replay.cancel("current-live")
        replay.poll(1)
        self.assertEqual(received[0]["request_id"], "old-recorded")


if __name__ == "__main__":
    unittest.main()
