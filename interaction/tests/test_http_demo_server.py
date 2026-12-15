"""Real loopback requests to the explicitly simulated integration peer."""
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from desktop_interaction.backend import read_jsonl
from desktop_interaction.http_backend import HttpBackendClient
from desktop_interaction.http_demo_server import DemoServer, MAX_BODY_BYTES, main, parser
from desktop_interaction.protocol import new_event, text_sha256


def request():
    return new_event("draft.requested", "http-uia-demo", "uia-network-request", {
        "draft_id": "uia-draft", "draft_version": 3, "original_text": "  网络草稿  ",
        "original_text_sha256": text_sha256("  网络草稿  "), "native_language": "zh-CN",
        "context_cutoff": None, "explicit_target": {"message_id": "message-1", "language": "en"},
    })


@contextmanager
def running_peer(**options):
    server = DemoServer(**options)
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
    worker.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=1)


def post(server, body, *, path="/events", method="POST", headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=1)
    try:
        connection.request(method, path, body=body, headers=headers or {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read(), dict(response.headers)
    finally:
        connection.close()


class HttpDemoServerTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(__file__).resolve().parents[1] / ".test-tmp" / uuid4().hex
        self.directory.mkdir(parents=True)

    def tearDown(self):
        for file in self.directory.iterdir():
            file.unlink()
        self.directory.rmdir()

    def test_loopback_request_generates_matching_jsonl_and_logs_both_events(self):
        log = self.directory / "wire.jsonl"
        with running_peer(log=log) as server:
            original = request()
            status, body, headers = post(server, json.dumps(original, ensure_ascii=False).encode("utf-8"))
            self.assertEqual(server.server_address[0], "127.0.0.1")
            self.assertEqual(status, 200)
            self.assertIn("application/x-ndjson", headers["Content-Type"])
            self.assertTrue(body.endswith(b"\n"))
            proposal = json.loads(body)
            self.assertEqual(proposal["request_id"], original["request_id"])
            for field in ("draft_id", "draft_version", "original_text_sha256"):
                self.assertEqual(proposal["payload"][field], original["payload"][field])
            self.assertEqual(proposal["payload"]["translated_text"], "HTTP_UIA_v3")
            self.assertEqual(proposal["payload"]["target"]["message_id"], "message-1")
            self.assertEqual(proposal["payload"]["target"]["language"], "en")
            events = read_jsonl(log)
            self.assertEqual([e["type"] for e in events], ["draft.requested", "draft.proposed"])
            self.assertFalse(log.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_actual_result_is_logged_and_acknowledged_without_proposal(self):
        log = self.directory / "wire.jsonl"
        result = new_event("draft.result", "http-uia-demo", "uia-network-request", {
            "draft_id": "uia-draft", "draft_version": 3, "outcome": "applied",
            "reason": "replacement_verified_not_sent",
        })
        with running_peer(log=log) as server:
            status, body, _ = post(server, json.dumps(result).encode("utf-8"))
            self.assertEqual((status, body), (204, b""))
            self.assertEqual(read_jsonl(log), [result])

    def test_http_client_completes_real_roundtrip_and_result_publication(self):
        log = self.directory / "wire.jsonl"
        with running_peer(log=log) as server:
            replies, notices = [], []
            client = HttpBackendClient(server.url, notify=notices.append)
            try:
                source = request()
                client.submit(source, replies.append)
                end = time.monotonic() + 1
                while not replies and time.monotonic() < end:
                    client.poll()
                    time.sleep(.003)
                self.assertEqual(replies[0]["payload"]["translated_text"], "HTTP_UIA_v3")
                result = new_event("draft.result", source["session_id"], source["request_id"], {
                    "draft_id": source["payload"]["draft_id"], "draft_version": 3,
                    "outcome": "applied", "reason": "replacement_verified_not_sent",
                })
                client.publish(result)
                while not notices and time.monotonic() < end:
                    client.poll()
                    time.sleep(.003)
                self.assertEqual(notices, ["HTTP result delivered"])
                self.assertEqual([e["type"] for e in read_jsonl(log)],
                                 ["draft.requested", "draft.proposed", "draft.result"])
            finally:
                client.close(wait=True)

    def test_invalid_utf8_bom_json_duplicate_keys_and_unknown_type_are_rejected(self):
        outgoing = request()
        bad_type = dict(outgoing, type="draft.proposed")
        wrong_direction = new_event("chat.translated", "http-uia-demo", None, {
            "source_message_id": "incoming-only", "source_revision": 1,
            "translated_text": "display only", "target_language": "en",
            "detected_source_language": "zh-CN", "status": "ready",
        })
        bodies = [b"\xff", b"\xef\xbb\xbf" + json.dumps(outgoing).encode(), b"{bad}",
                  b'{"schema_version":"1.0","schema_version":"1.0"}',
                  json.dumps(bad_type).encode(), json.dumps(wrong_direction).encode(), b'{"extra":NaN}']
        with running_peer(log=self.directory / "wire.jsonl") as server:
            for body in bodies:
                with self.subTest(body=body[:25]):
                    status, response, _ = post(server, body)
                    self.assertEqual(status, 400)
                    self.assertEqual(json.loads(response), {"error": "invalid_event"})
            self.assertFalse((self.directory / "wire.jsonl").exists())

    def test_body_limit_route_and_non_post_methods_are_rejected(self):
        with running_peer() as server:
            # Rejection happens from headers without reading the oversized body.
            # Sending a full MiB first can cause Windows to reset the closed TCP
            # connection before the HTTP error is readable by this test client.
            status, _, _ = post(server, b"x", headers={"Content-Type": "application/json",
                                                       "Content-Length": str(MAX_BODY_BYTES + 1)})
            self.assertEqual(status, 413)
            status, _, _ = post(server, b"{}", path="/wrong")
            self.assertEqual(status, 404)
            for method in ("GET", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
                with self.subTest(method=method):
                    status, _, _ = post(server, b"", method=method)
                    self.assertEqual(status, 405)

    def test_config_has_no_arbitrary_bind_host_and_rejects_invalid_delay(self):
        self.assertNotIn("host", vars(parser().parse_args([])))
        for options in ({"delay": -1}, {"delay": float("nan")}, {"delay": 61}, {"port": -1}, {"port": 65536}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                DemoServer(**options)
        with self.assertRaises(TypeError):
            DemoServer(host="0.0.0.0")

    def test_ready_file_is_utf8_and_explicitly_marks_simulated_service(self):
        ready = self.directory / "ready.json"
        with patch.object(DemoServer, "serve_forever"):
            self.assertEqual(main(["--ready-file", str(ready)]), 0)
        raw = ready.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        info = json.loads(raw)
        self.assertTrue(info["url"].startswith("http://127.0.0.1:"))
        self.assertTrue(info["url"].endswith("/events"))
        self.assertTrue(info["simulated"])
        self.assertFalse(info["java"])
        self.assertFalse(info["deepseek"])
        self.assertGreater(info["pid"], 0)


if __name__ == "__main__":
    unittest.main()
