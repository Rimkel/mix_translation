"""Real loopback HTTP I/O; no editor, external service or desktop control."""
from contextlib import contextmanager
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import unittest

from desktop_interaction.backend import MockBackend
from desktop_interaction.core import Controller, Snapshot, UnsafeInput
from desktop_interaction.http_backend import HttpBackendClient
from desktop_interaction.protocol import new_event, text_sha256


def requested(request_id="http-r1", version=1, text="  原始草稿  "):
    return new_event("draft.requested", "http-demo", request_id, {
        "draft_id": "http-draft", "draft_version": version, "original_text": text,
        "original_text_sha256": text_sha256(text), "native_language": "zh-CN",
        "context_cutoff": None, "explicit_target": None,
    })


def proposed(request, text="HTTP translated draft"):
    incoming = []
    backend = MockBackend(translated_text=text)
    backend.submit(request, incoming.append)
    backend.poll()
    return incoming[0]


def encoded(event):
    return json.dumps(event, ensure_ascii=False).encode("utf-8")


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass  # Timeout tests intentionally close sockets before the delayed reply.


@contextmanager
def http_server(responder):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            server.requests.append((self.path, raw, dict(self.headers)))
            status, media, body, headers = responder(self.path, raw, self.headers)
            self.send_response(status)
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", headers.get("Content-Length", str(len(body))))
            for key, value in headers.items():
                if key.lower() != "content-length":
                    self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

    server = QuietServer(("127.0.0.1", 0), Handler)
    server.requests = []
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}/events"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def reply_event(path, raw, headers):
    event = json.loads(raw)
    if event["type"] == "draft.result":
        return 204, "application/json", b"", {}
    return 200, "application/json; charset=utf-8", encoded(proposed(event)), {}


def drain(backend, until, timeout=2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        backend.poll()
        if until():
            return
        time.sleep(.003)
    raise AssertionError("HTTP callback did not arrive")


class Input:
    def __init__(self):
        self.text, self.activity, self.writes = "原始草稿", 0, []

    def read(self):
        return Snapshot(self.text, "configured-window", "configured-control", self.activity)

    def replace(self, expected, text):
        if self.read() != expected:
            raise UnsafeInput("changed")
        self.text, self.activity = text, self.activity + 1
        self.writes.append(text)
        return self.read()


class HttpBackendTests(unittest.TestCase):
    def test_real_utf8_post_and_callback_only_on_poll_caller(self):
        received, release = threading.Event(), threading.Event()

        def responder(path, raw, headers):
            received.set()
            release.wait(1)
            return reply_event(path, raw, headers)

        with http_server(responder) as (server, url):
            client = HttpBackendClient(url, bearer_token="test-token")
            results, threads = [], []
            try:
                client.submit(requested(), lambda event: (results.append(event), threads.append(threading.get_ident())))
                self.assertTrue(received.wait(1))
                self.assertEqual(results, [])
                path, raw, headers = server.requests[0]
                self.assertEqual(path, "/events")
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
                self.assertTrue(raw.endswith(b"\n"))
                self.assertIn("原始草稿".encode("utf-8"), raw)
                self.assertEqual(json.loads(raw)["payload"]["original_text"], "  原始草稿  ")
                self.assertEqual(headers["Authorization"], "Bearer test-token")
                release.set()
                end = time.monotonic() + 1
                while not client._jobs[0].future.done() and time.monotonic() < end:
                    time.sleep(.003)
                self.assertEqual(results, [])
                client.poll()
                self.assertEqual(results[0]["payload"]["status"], "ready")
                self.assertEqual(threads, [threading.get_ident()])
            finally:
                release.set()
                client.close(wait=True)

    def test_jsonl_can_deliver_chat_and_proposal_atomically(self):
        def responder(path, raw, headers):
            request = json.loads(raw)
            chat = new_event("chat.translated", request["session_id"], None, {
                "source_message_id": "http-chat", "source_revision": 1, "translated_text": "公屏译文",
                "target_language": "zh-CN", "detected_source_language": "en", "status": "ready",
            })
            return 200, "application/x-ndjson", encoded(chat) + b"\n" + encoded(proposed(request)) + b"\n", {}

        with http_server(responder) as (_, url):
            client, results = HttpBackendClient(url), []
            try:
                client.submit(requested(), results.append)
                drain(client, lambda: len(results) == 2)
                self.assertEqual([e["type"] for e in results], ["chat.translated", "draft.proposed"])
            finally:
                client.close(wait=True)

    def test_invalid_batch_delivers_no_partial_chat_or_ready(self):
        def responder(path, raw, headers):
            event = proposed(json.loads(raw))
            return 200, "application/x-ndjson", encoded(event) + b"\n{invalid}\n", {}

        self.assert_failure(responder, "http_invalid_response")

    def assert_failure(self, responder, code, **options):
        with http_server(responder) as (_, url):
            client, results = HttpBackendClient(url, **options), []
            try:
                source = requested()
                client.submit(source, results.append)
                drain(client, lambda: bool(results))
                self.assertEqual(len(results), 1)
                event = results[0]
                self.assertEqual(event["request_id"], source["request_id"])
                self.assertEqual(event["payload"]["status"], "failed")
                self.assertEqual(event["payload"]["draft_version"], source["payload"]["draft_version"])
                self.assertEqual(event["payload"]["original_text_sha256"], source["payload"]["original_text_sha256"])
                self.assertEqual(event["payload"]["error"]["code"], code)
                self.assertNotIn("SECRET_BODY", encoded(event).decode("utf-8"))
                return event
            finally:
                client.close(wait=True)

    def test_non_success_is_one_sanitized_failed_proposal_without_retry(self):
        calls = []

        def responder(path, raw, headers):
            calls.append(path)
            return 503, "text/plain", b"SECRET_BODY", {}

        self.assert_failure(responder, "http_status")
        self.assertEqual(calls, ["/events"])

    def test_redirect_never_forwards_token_or_body(self):
        destination_calls = []

        def destination(path, raw, headers):
            destination_calls.append((path, raw, headers))
            return reply_event(path, raw, headers)

        with http_server(destination) as (_, other_url):
            self.assert_failure(lambda *args: (307, "text/plain", b"SECRET_BODY", {"Location": other_url}),
                                "http_redirect_blocked", bearer_token="sensitive-token")
        self.assertEqual(destination_calls, [])

    def test_timeout_maps_to_current_request_failure(self):
        def responder(*args):
            time.sleep(.15)
            return 200, "application/json", b"SECRET_BODY", {}

        self.assert_failure(responder, "http_timeout", timeout=.03)

    def test_unavailable_connection_is_sanitized_current_request_failure(self):
        import socket
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        client, results = HttpBackendClient(f"http://127.0.0.1:{port}/unavailable", timeout=.2), []
        try:
            source = requested()
            client.submit(source, results.append)
            drain(client, lambda: bool(results))
            self.assertEqual(results[0]["request_id"], source["request_id"])
            # Windows/network policy may drop a closed port rather than send RST.
            self.assertIn(results[0]["payload"]["error"]["code"], ("http_network_error", "http_timeout"))
        finally:
            client.close(wait=True)

    def test_malformed_bom_charset_framing_and_wrong_identity_are_rejected(self):
        def response(mode, raw):
            event = proposed(json.loads(raw))
            if mode == "session":
                event["session_id"] = "other-session"
            if mode == "request":
                event["request_id"] = "other-request"
            body, media = encoded(event), "application/json"
            if mode == "bom": body = b"\xef\xbb\xbf" + body
            if mode == "utf8": body = b"\xff"
            if mode == "json": body = b"{invalid SECRET_BODY}"
            if mode == "type": media = "text/html"
            if mode == "charset": media = "application/json; charset=iso-8859-1"
            if mode == "tail": media = "application/x-ndjson"
            if mode == "duplicate": body = body[:-1] + b',"request_id":"duplicate"}'
            return 200, media, body, {}

        for mode in ("session", "request", "bom", "utf8", "json", "type", "charset", "tail", "duplicate"):
            with self.subTest(mode=mode):
                expected = "http_encoding" if mode == "charset" else "http_invalid_response"
                self.assert_failure(lambda path, raw, headers: response(mode, raw), expected)

    def test_response_size_is_bounded(self):
        self.assert_failure(lambda *args: (200, "application/json", b"x" * 200, {}),
                            "http_response_too_large", max_response_bytes=100)

    def test_complete_json_with_truncated_http_framing_is_not_accepted(self):
        def responder(path, raw, headers):
            body = encoded(proposed(json.loads(raw)))
            return 200, "application/json", body, {"Content-Length": str(len(body) + 10)}

        self.assert_failure(responder, "http_invalid_response")

    def test_cancel_still_delivers_late_ready_and_controller_keeps_new_input(self):
        release = threading.Event()

        def responder(path, raw, headers):
            release.wait(1)
            return reply_event(path, raw, headers)

        with http_server(responder) as (_, url):
            client = HttpBackendClient(url)
            adapter, audits = Input(), []
            controller = Controller(adapter, client, audit=lambda kind, data: audits.append((kind, data)))
            try:
                old = controller.request()
                controller.cancel()
                adapter.text, adapter.activity = "用户新的输入", 1
                release.set()
                drain(client, lambda: any(kind == "inbound" for kind, _ in audits))
                self.assertTrue(any(k == "inbound" and d["event"]["request_id"] == old["request_id"] for k, d in audits))
                self.assertEqual(adapter.text, "用户新的输入")
                self.assertEqual(adapter.writes, [])
            finally:
                release.set()
                client.close(wait=True)

    def test_wrong_hash_is_preserved_for_local_controller_rejection(self):
        def responder(path, raw, headers):
            event = proposed(json.loads(raw))
            event["payload"]["original_text_sha256"] = "0" * 64
            return 200, "application/json", encoded(event), {}

        with http_server(responder) as (_, url):
            client, adapter, results = HttpBackendClient(url), Input(), []
            controller = Controller(adapter, client, emit=results.append)
            try:
                controller.request()
                drain(client, lambda: controller.pending.terminal)
                self.assertEqual(adapter.writes, [])
                self.assertEqual(results[-1]["payload"]["outcome"], "cancelled")
                self.assertIn("original_text_sha256 mismatch", results[-1]["payload"]["reason"])
            finally:
                client.close(wait=True)

    def test_publish_real_result_gets_empty_204_ack_on_poll_thread(self):
        notices, threads = [], []
        with http_server(reply_event) as (server, url):
            client = HttpBackendClient(url, notify=lambda message: (notices.append(message), threads.append(threading.get_ident())))
            result = new_event("draft.result", "http-demo", "http-r1", {
                "draft_id": "http-draft", "draft_version": 1, "outcome": "applied",
                "reason": "replacement_verified_not_sent",
            })
            try:
                client.publish(result)
                drain(client, lambda: bool(notices))
                self.assertEqual(notices, ["HTTP result delivered"])
                self.assertEqual(threads, [threading.get_ident()])
                self.assertEqual(json.loads(server.requests[0][1]), result)
            finally:
                client.close(wait=True)

    def test_publish_failure_is_notice_and_does_not_synthesize_draft_operation(self):
        notices = []
        with http_server(lambda *args: (500, "text/plain", b"SECRET_BODY", {})) as (_, url):
            client = HttpBackendClient(url, notify=notices.append)
            result = new_event("draft.result", "http-demo", "http-r1", {
                "draft_id": "http-draft", "draft_version": 1, "outcome": "cancelled", "reason": "user_cancelled",
            })
            try:
                client.publish(result)
                drain(client, lambda: bool(notices))
                self.assertEqual(notices, ["HTTP result publication failed: http_status"])
            finally:
                client.close(wait=True)

    def test_two_real_requests_can_arrive_in_reverse_order(self):
        def responder(path, raw, headers):
            request = json.loads(raw)
            if request["payload"]["draft_version"] == 1:
                time.sleep(.12)
            return 200, "application/json", encoded(proposed(request)), {}

        with http_server(responder) as (_, url):
            client, results = HttpBackendClient(url), []
            try:
                client.submit(requested("old", 1), results.append)
                client.cancel("old")
                client.submit(requested("new", 2), results.append)
                drain(client, lambda: len(results) == 2)
                self.assertEqual([e["request_id"] for e in results], ["new", "old"])
            finally:
                client.close(wait=True)

    def test_configuration_rejects_unbounded_or_unsafe_values(self):
        for url in ("file:///tmp/data", "http://user:password@localhost/events", "http://localhost/#fragment", "http://localhost:bad"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                HttpBackendClient(url)
        for options in ({"timeout": float("nan")}, {"timeout": 0}, {"timeout": 61},
                        {"max_response_bytes": 1048577}, {"max_response_bytes": 0},
                        {"max_workers": 0}, {"max_inflight": 0}, {"bearer_token": "token\nheader"}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                HttpBackendClient("http://127.0.0.1/events", **options)
        with self.assertRaises(ValueError):
            HttpBackendClient("http://example.com/events", bearer_token="secret")

    def test_queue_is_bounded_closed_client_rejects_new_work(self):
        release = threading.Event()

        def responder(path, raw, headers):
            release.wait(1)
            return reply_event(path, raw, headers)

        with http_server(responder) as (_, url):
            client = HttpBackendClient(url, max_inflight=1)
            try:
                client.submit(requested(), lambda event: None)
                with self.assertRaisesRegex(RuntimeError, "queue is full"):
                    client.submit(requested("second"), lambda event: None)
                client.close()
                with self.assertRaisesRegex(RuntimeError, "closed"):
                    client.submit(requested("closed"), lambda event: None)
            finally:
                release.set()
                client.close(wait=True)

    def test_completed_network_order_is_retained_when_poll_was_delayed(self):
        def responder(path, raw, headers):
            request = json.loads(raw)
            if request["payload"]["draft_version"] == 1:
                time.sleep(.10)
            return 200, "application/json", encoded(proposed(request)), {}

        with http_server(responder) as (_, url):
            client, results = HttpBackendClient(url), []
            try:
                client.submit(requested("old", 1), results.append)
                client.submit(requested("new", 2), results.append)
                end = time.monotonic() + 1
                while not all(job.future.done() for job in client._jobs) and time.monotonic() < end:
                    time.sleep(.003)
                self.assertTrue(all(job.future.done() for job in client._jobs))
                self.assertEqual(results, [])
                drain(client, lambda: len(results) == 2)
                self.assertEqual([e["request_id"] for e in results], ["new", "old"])
                self.assertEqual(client._jobs, [])
            finally:
                client.close(wait=True)


if __name__ == "__main__":
    unittest.main()
