"""Actual loopback GET feed I/O, without native input or a model service."""
from contextlib import contextmanager
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from desktop_interaction.protocol import new_event
from desktop_interaction.translation_feed import TranslationFeedClient


def chat(session="feed-session"):
    return new_event("chat.translated", session, None, {
        "source_message_id": "captured-1", "source_revision": 1, "translated_text": "吃饭了",
        "target_language": "zh-CN", "detected_source_language": "en", "status": "ready"})


def batch(events=(), cursor=1, instance="server-one"):
    return {"events": list(events), "cursor": cursor, "instance_id": instance}


@contextmanager
def feed_server(responder):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            query = parse_qs(urlsplit(self.path).query)
            server.calls.append(query)
            status, data = responder(query, len(server.calls))
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.calls = []
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}/translations"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(1)


def drain(client, condition):
    end = time.monotonic() + 3
    while time.monotonic() < end:
        client.poll()
        if condition():
            return
        time.sleep(.003)
    raise AssertionError("Feed did not reach expected state")


class TranslationFeedTests(unittest.TestCase):
    def test_one_inflight_background_get_and_ui_thread_delivery(self):
        started, release = threading.Event(), threading.Event()
        event = chat()

        def responder(query, count):
            started.set()
            release.wait(2)
            return 200, batch([event])

        with feed_server(responder) as (server, url):
            delivered, threads = [], []
            client = TranslationFeedClient(url, "feed-session",
                lambda e: (delivered.append(e), threads.append(threading.get_ident())), interval=.05)
            try:
                client.poll()
                self.assertTrue(started.wait(1))
                for _ in range(20):
                    client.poll()
                self.assertEqual(len(server.calls), 1)
                self.assertEqual(delivered, [])
                release.set()
                drain(client, lambda: bool(delivered))
                self.assertEqual(threads, [threading.get_ident()])
                self.assertEqual(server.calls[0], {"session_id": ["feed-session"], "after": ["0"]})
                drain(client, lambda: len(server.calls) >= 2 and client._future is None)
                self.assertEqual(len(delivered), 1)
                self.assertEqual(server.calls[1]["instance_id"], ["server-one"])
                self.assertEqual(server.calls[1]["after"], ["1"])
            finally:
                release.set()
                client.close(wait=True)

    def test_failed_batch_never_delivers_partially_and_recovers_without_cursor_loss(self):
        event = chat()
        invalid = chat("other-session")
        with feed_server(lambda q, n: (200, batch([event, invalid] if n == 1 else [event]))) as (server, url):
            delivered, notices = [], []
            client = TranslationFeedClient(url, "feed-session", delivered.append, interval=.05, notify=notices.append)
            try:
                drain(client, lambda: bool(notices))
                self.assertEqual(delivered, [])
                self.assertEqual(client.cursor, 0)
                drain(client, lambda: bool(delivered))
                self.assertEqual(server.calls[1]["after"], ["0"])
                self.assertTrue(any("恢复" in notice for notice in notices))
            finally:
                client.close(wait=True)

    def test_http_failure_reconnects_and_preserves_session(self):
        with feed_server(lambda q, n: (503, {}) if n == 1 else (200, batch([chat()]))) as (_, url):
            delivered, notices = [], []
            client = TranslationFeedClient(url, "feed-session", delivered.append, interval=.05, notify=notices.append)
            try:
                drain(client, lambda: bool(delivered))
                self.assertTrue(any("http_status" in n for n in notices))
                self.assertTrue(any("恢复" in n for n in notices))
            finally:
                client.close(wait=True)

    def test_cursor_expiration_is_visible_and_replay_is_deduplicated(self):
        event, later = chat(), chat()

        def responder(query, count):
            if count == 1:
                return 200, batch([event], 5)
            if count == 2:
                return 409, {"instance_id": "server-one", "reset_cursor": 0,
                             "error": {"code": "cursor_expired"}}
            return 200, batch([event, later], 50)

        with feed_server(responder) as (server, url):
            delivered, notices = [], []
            client = TranslationFeedClient(url, "feed-session", delivered.append, interval=.05, notify=notices.append)
            try:
                drain(client, lambda: len(delivered) == 2)
                self.assertEqual(server.calls[2]["after"], ["0"])
                self.assertNotIn("instance_id", server.calls[2])
                self.assertTrue(any("缺失" in n for n in notices))
                self.assertEqual(client.cursor, 50)
            finally:
                client.close(wait=True)

    def test_server_restart_resets_instance_and_allows_new_event(self):
        first, later = chat(), chat()

        def responder(query, count):
            if count == 1:
                return 200, batch([first], 5)
            if count == 2:
                return 409, {"instance_id": "server-two", "reset_cursor": 0,
                             "error": {"code": "instance_changed"}}
            return 200, batch([later], 1, "server-two")

        with feed_server(responder) as (_, url):
            delivered, notices = [], []
            client = TranslationFeedClient(url, "feed-session", delivered.append, interval=.05, notify=notices.append)
            try:
                drain(client, lambda: len(delivered) == 2)
                self.assertEqual(client.instance_id, "server-two")
                self.assertTrue(any("重启" in n for n in notices))
            finally:
                client.close(wait=True)

    def test_feed_rejects_draft_event_and_invalid_cursor_before_delivery(self):
        wrong = chat()
        wrong["type"] = "draft.proposed"
        for data in (batch([wrong]), batch([chat()], cursor=True), batch([chat()], cursor=-1)):
            with self.subTest(data=data), feed_server(lambda q, n: (200, data)) as (_, url):
                events, notices = [], []
                client = TranslationFeedClient(url, "feed-session", events.append, notify=notices.append)
                try:
                    drain(client, lambda: bool(notices))
                    self.assertEqual(events, [])
                    self.assertEqual(client.cursor, 0)
                finally:
                    client.close(wait=True)

    def test_close_drops_late_delivery(self):
        with feed_server(lambda q, n: (200, batch([chat()]))) as (_, url):
            events = []
            client = TranslationFeedClient(url, "feed-session", events.append)
            client.poll()
            client.close(wait=True)
            client.poll()
            self.assertEqual(events, [])

    def test_url_and_token_constraints(self):
        for url in ("ftp://localhost/feed", "http://user:secret@localhost/feed", "http://localhost/feed?after=2"):
            with self.assertRaises(ValueError):
                TranslationFeedClient(url, "session", lambda e: None)
        with self.assertRaises(ValueError):
            TranslationFeedClient("http://example.com/feed", "session", lambda e: None, bearer_token="secret")
