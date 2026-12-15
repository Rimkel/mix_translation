"""Synthetic local HTTP transport tests; no Java, model, desktop or disk IO."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import socket
from threading import Event, Thread
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from chat_capture.delivery import (DeliveryError, HttpDeliveryResult, HttpEventSink,
                                   OrderedEventDispatcher)


def observed(index=1, text="小明: 你好\n민수: 안녕\nユキ: こんにちは"):
    return {"schema_version": "1.0", "type": "chat.observed", "event_id": f"event-{index}",
            "session_id": "transport-synthetic", "created_at": "2026-11-04T10:00:00+08:00",
            "request_id": None, "payload": {"message_id": f"local-{index}", "revision": 1,
            "raw_text": text, "author_hint": None, "channel_hint": None, "source": "fixture",
            "captured_at": "2026-11-04T10:00:00+08:00", "ocr_confidence": .9}}


@contextmanager
def server(actions):
    state = {"received": [], "entered": Event(), "release": Event(), "errors": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            body = self.rfile.read(length)
            index = len(state["received"])
            state["received"].append({"path": self.path, "body": body,
                                      "headers": dict(self.headers), "decoded": json.loads(body)})
            action = actions[min(index, len(actions)-1)]
            state["entered"].set()
            if action.get("wait_before_headers"):
                state["release"].wait(3)
            content = action.get("body", b'{"type":"chat.translated","text":"translated"}')
            try:
                self.send_response(action.get("status", 200))
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(action.get("length", len(content))))
                if action.get("location"):
                    self.send_header("Location", action["location"])
                self.end_headers()
                self.wfile.write(content)
                self.wfile.flush()
                if action.get("wait_body"):
                    state["release"].wait(3)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def log_message(self, *args):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    worker = Thread(target=lambda: http.serve_forever(poll_interval=.01), name="synthetic-http-server")
    worker.start()
    try:
        yield f"http://127.0.0.1:{http.server_port}/events", state
    finally:
        state["release"].set()
        http.shutdown()
        http.server_close()
        worker.join(2)
        if worker.is_alive():
            raise AssertionError("Synthetic server failed to close")


class HttpSinkTests(unittest.TestCase):
    def test_utf8_single_object_content_length_and_json_response_without_file_io(self):
        response = {"schema_version": "1.0", "type": "chat.translated", "translated_text": "你好\n안녕"}
        with server([{"body": json.dumps(response, ensure_ascii=False).encode("utf-8")},
                     {"status": 204, "body": b""}]) as (url, state):
            output, errors = io.StringIO(), io.StringIO()
            with patch("builtins.open", side_effect=AssertionError("No file IO permitted")), \
                    patch.object(Path, "open", side_effect=AssertionError("No Path IO permitted")), \
                    patch("os.open", side_effect=AssertionError("No OS file IO permitted")), \
                    redirect_stdout(output), redirect_stderr(errors):
                with HttpEventSink(url) as sink:
                    a = sink(observed())
                    b = sink(observed(2))
            self.assertEqual(a, HttpDeliveryResult(200, response))
            self.assertEqual(b, HttpDeliveryResult(204, None))
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(errors.getvalue(), "")
            for record in state["received"]:
                self.assertEqual(record["path"], "/events")
                self.assertEqual(record["headers"]["Content-Type"], "application/json; charset=utf-8")
                self.assertEqual(int(record["headers"]["Content-Length"]), len(record["body"]))
                self.assertNotIn("Transfer-Encoding", record["headers"])
                self.assertNotIn("Content-Encoding", record["headers"])
                self.assertFalse(record["body"].startswith(b"\xef\xbb\xbf"))
                self.assertIn("\n", record["decoded"]["payload"]["raw_text"])
                self.assertEqual(record["decoded"]["event_id"], f"event-{state['received'].index(record)+1}")

    def test_environment_proxy_is_not_used(self):
        with server([{"status": 204, "body": b""}]) as (url, state), \
                patch.dict("os.environ", {"HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1",
                                          "ALL_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""}):
            with HttpEventSink(url, timeout=.5) as sink:
                self.assertEqual(sink(observed()).status_code, 204)
            self.assertEqual(len(state["received"]), 1)

    def test_redirect_http_failure_and_bad_json_never_retry_or_leak_response(self):
        actions = [{"status": 302, "location": "/elsewhere"}, {"status": 409}, {"status": 500},
                   {"body": b"[1,2]"}, {"body": b"private-marker-not-json"},
                   {"body": b'\xef\xbb\xbf{"a":1}'}, {"body": b'{"value":NaN}'},
                   {"body": b'{"value":"\xff"}'}]
        for action in actions:
            with self.subTest(action=action), server([action]) as (url, state):
                event = observed()
                with HttpEventSink(url, timeout=.3) as sink:
                    with self.assertRaises(DeliveryError) as raised:
                        sink(event)
                self.assertEqual(len(state["received"]), 1)
                self.assertEqual(raised.exception.pending_events, (event,))
                self.assertTrue(raised.exception.delivery_uncertain)
                self.assertNotIn("private-marker", str(raised.exception))
                self.assertNotIn(event["payload"]["raw_text"], str(raised.exception))

    def test_timeout_preserves_original_event_and_stable_id(self):
        with server([{"wait_before_headers": True}]) as (url, state):
            event = observed()
            with HttpEventSink(url, timeout=.06) as sink:
                with self.assertRaises(DeliveryError) as raised:
                    sink(event)
            self.assertTrue(raised.exception.delivery_uncertain)
            self.assertEqual(raised.exception.pending_events[0], event)
            event["event_id"] = "caller-mutated"
            self.assertEqual(raised.exception.pending_events[0]["event_id"], "event-1")
            self.assertEqual(len(state["received"]), 1)

    def test_direct_call_retains_sent_envelope_when_caller_mutates_during_request(self):
        with server([{"wait_before_headers": True}]) as (url, state):
            sink = HttpEventSink(url, timeout=.08)
            event, failures = observed(1), []
            worker = Thread(target=lambda: self._capture_failure(lambda: sink(event), failures))
            worker.start()
            self.assertTrue(state["entered"].wait(1))
            event["event_id"] = "changed-by-caller"
            event["payload"]["raw_text"] = "changed-by-caller"
            worker.join(1)
            sink.close()
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(failures), 1)
            self.assertEqual(failures[0].pending_events[0], observed(1))

    def test_close_interrupts_an_incomplete_http10_response_body(self):
        with server([{"body": b"{", "length": 100, "wait_body": True}]) as (url, state):
            sink = HttpEventSink(url, timeout=10)
            failures = []
            worker = Thread(target=lambda: self._capture_failure(lambda: sink(observed()), failures))
            worker.start()
            self.assertTrue(state["entered"].wait(1))
            sleep(.02)
            started = monotonic()
            sink.close()
            worker.join(1)
            self.assertFalse(worker.is_alive())
            self.assertLess(monotonic()-started, 1)
            self.assertEqual(len(failures), 1)
            self.assertIsInstance(failures[0], DeliveryError)

    @staticmethod
    def _capture_failure(callback, failures):
        try:
            callback()
        except Exception as exc:
            failures.append(exc)

    def test_request_and_response_size_limits_and_invalid_event(self):
        with server([{"body": b'{"long":"private-marker"}', "length": 25}]) as (url, state):
            with HttpEventSink(url, max_response_bytes=10) as sink:
                with self.assertRaises(DeliveryError):
                    sink(observed())
            self.assertEqual(len(state["received"]), 1)
        with server([{"status": 204, "body": b""}]) as (url, state):
            with HttpEventSink(url) as sink:
                for event in ({}, observed(1, "a"*(1024*1024)), {**observed(), "request_id": "wrong"}):
                    with self.subTest(kind=bool(event)), self.assertRaises(DeliveryError) as raised:
                        sink(event)
                    self.assertFalse(raised.exception.delivery_uncertain)
            self.assertEqual(state["received"], [])

    def test_constructor_and_closed_sink_validation(self):
        for url in (None, "file:///tmp/data", "http://user:password@127.0.0.1/events",
                    "http://127.0.0.1/events?x=1", "http://127.0.0.1/events#x", "http://127.0.0.1:0/events"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                HttpEventSink(url)
        for kwargs in ({"timeout": 0}, {"timeout": float("nan")}, {"max_response_bytes": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                HttpEventSink("http://127.0.0.1/events", **kwargs)
        sink = HttpEventSink("http://127.0.0.1/events")
        sink.close()
        with self.assertRaises(DeliveryError) as raised:
            sink(observed())
        self.assertFalse(raised.exception.delivery_uncertain)


class ControlledSink:
    def __init__(self, fail=False):
        self.entered, self.release, self.closed = Event(), Event(), Event()
        self.calls = []
        self.fail = fail

    def __call__(self, event):
        self.calls.append(deepcopy(event))
        self.entered.set()
        if not self.release.wait(3):
            raise RuntimeError("synthetic test release timed out")
        if self.fail or self.closed.is_set():
            raise DeliveryError("synthetic failed", delivery_uncertain=True)
        return HttpDeliveryResult(204, None)

    def close(self):
        self.closed.set()
        self.release.set()


class DispatcherTests(unittest.TestCase):
    def test_custom_sink_cannot_mutate_retained_pending_envelope(self):
        class MutatingSink(ControlledSink):
            def __call__(self, event):
                event["event_id"] = "changed-by-sink"
                event["payload"]["raw_text"] = "changed-by-sink"
                raise DeliveryError("synthetic failure", delivery_uncertain=True)

        sink = MutatingSink()
        dispatcher = OrderedEventDispatcher(sink)
        dispatcher(observed(1))
        with self.assertRaises(DeliveryError) as raised:
            dispatcher.flush(timeout=1)
        self.assertEqual(raised.exception.pending_events, (observed(1),))
        with self.assertRaises(DeliveryError):
            dispatcher.close()
        self.assertFalse(dispatcher.worker_alive)

    def test_context_close_combines_queued_and_producer_pending_without_masking_frame(self):
        class FrameFailure(RuntimeError):
            def __init__(self, pending):
                self.pending_events = pending
                super().__init__("synthetic producer frame failed")

        sink = ControlledSink(fail=True)
        dispatcher = OrderedEventDispatcher(sink)
        producer_error = FrameFailure((observed(2), observed(3), observed(4)))
        with self.assertRaises(DeliveryError) as raised:
            with dispatcher:
                dispatcher(observed(1))
                self.assertTrue(sink.entered.wait(1))
                dispatcher(observed(2))
                sink.release.set()
                try:
                    dispatcher.flush(timeout=1)
                except DeliveryError:
                    raise producer_error
        self.assertEqual([item["event_id"] for item in raised.exception.pending_events],
                         ["event-1", "event-2", "event-3", "event-4"])
        self.assertIs(raised.exception.__cause__, producer_error)
        self.assertTrue(raised.exception.delivery_uncertain)
        self.assertFalse(dispatcher.worker_alive)
        self.assertEqual(dispatcher.stats["enqueued"], 2, "Unsubmitted frame events stay caller-owned")

    def test_context_close_does_not_restore_acked_event_from_callback_failure(self):
        sink = ControlledSink()
        sink.release.set()

        def fail_response(response):
            raise RuntimeError("synthetic response consumer failed")

        dispatcher = OrderedEventDispatcher(sink, on_response=fail_response)
        with self.assertRaises(DeliveryError) as raised:
            with dispatcher:
                dispatcher(observed(1))
                try:
                    dispatcher.flush(timeout=1)
                except DeliveryError as callback_error:
                    producer_error = RuntimeError("synthetic next frame remains unsubmitted")
                    producer_error.pending_events = (observed(2), observed(3))
                    raise producer_error from callback_error
        self.assertEqual([item["event_id"] for item in raised.exception.pending_events], ["event-2", "event-3"])
        self.assertFalse(raised.exception.delivery_uncertain)
        self.assertEqual(dispatcher.stats["acknowledged"], 1)
        self.assertFalse(dispatcher.worker_alive)

    def test_fifo_owned_copies_and_bounded_backpressure(self):
        with server([{"status": 204, "body": b"", "wait_before_headers": True},
                     {"status": 204, "body": b""}]) as (url, state):
            dispatcher = OrderedEventDispatcher(HttpEventSink(url), max_pending=2)
            third_done, third_errors = Event(), []
            try:
                dispatcher(observed(1))
                self.assertTrue(state["entered"].wait(1))
                second = observed(2)
                dispatcher(second)
                second["payload"]["raw_text"] = "changed by caller"

                def publish_third():
                    try:
                        dispatcher(observed(3))
                    except Exception as exc:
                        third_errors.append(exc)
                    finally:
                        third_done.set()

                thread = Thread(target=publish_third)
                thread.start()
                self.assertFalse(third_done.wait(.05))
                self.assertEqual(dispatcher.stats["enqueued"], 2)
                self.assertEqual(dispatcher.stats["pending"], 2)
                state["release"].set()
                self.assertTrue(third_done.wait(2))
                thread.join(1)
                dispatcher.flush(timeout=2)
                self.assertEqual(third_errors, [])
                self.assertEqual([item["decoded"]["event_id"] for item in state["received"]],
                                 ["event-1", "event-2", "event-3"])
                self.assertNotEqual(state["received"][1]["decoded"]["payload"]["raw_text"], "changed by caller")
                self.assertEqual(dispatcher.stats["acknowledged"], 3)
                self.assertEqual(dispatcher.stats["pending_peak"], 2)
            finally:
                state["release"].set()
                dispatcher.close()
            self.assertFalse(dispatcher.worker_alive)
            self.assertEqual(dispatcher.pending_events, ())

    def test_first_failure_retains_current_and_queued_without_accepting_new_work(self):
        sink = ControlledSink(fail=True)
        dispatcher = OrderedEventDispatcher(sink)
        first, second = observed(1), observed(2)
        dispatcher(first)
        self.assertTrue(sink.entered.wait(1))
        dispatcher(second)
        sink.release.set()
        with self.assertRaises(DeliveryError) as raised:
            dispatcher.flush(timeout=1)
        self.assertEqual([event["event_id"] for event in raised.exception.pending_events], ["event-1", "event-2"])
        self.assertTrue(raised.exception.delivery_uncertain)
        with self.assertRaises(DeliveryError):
            dispatcher(observed(3))
        self.assertEqual(dispatcher.stats["enqueued"], 2)
        self.assertEqual([event["event_id"] for event in dispatcher.pending_events], ["event-1", "event-2"])
        self.assertEqual(len(sink.calls), 1, "No blind retry or later-event overtaking")
        with self.assertRaises(DeliveryError):
            dispatcher.close()
        self.assertFalse(dispatcher.worker_alive)
        self.assertTrue(sink.closed.is_set())

    def test_acknowledged_event_is_not_pending_when_response_callback_fails(self):
        sink = ControlledSink()
        callback_entered, allow_callback = Event(), Event()

        def response(result):
            callback_entered.set()
            self.assertTrue(allow_callback.wait(2))
            raise ValueError("synthetic response consumer failed")

        dispatcher = OrderedEventDispatcher(sink, on_response=response)
        dispatcher(observed(1))
        self.assertTrue(sink.entered.wait(1))
        dispatcher(observed(2))
        sink.release.set()
        self.assertTrue(callback_entered.wait(1))
        allow_callback.set()
        with self.assertRaises(DeliveryError) as raised:
            dispatcher.flush(timeout=1)
        self.assertEqual([event["event_id"] for event in raised.exception.pending_events], ["event-2"])
        self.assertFalse(raised.exception.delivery_uncertain)
        self.assertEqual(dispatcher.stats["acknowledged"], 1)
        with self.assertRaises(DeliveryError):
            dispatcher.close()
        self.assertFalse(dispatcher.worker_alive)

    def test_close_timeout_interrupts_http_and_preserves_unacknowledged_data(self):
        with server([{"wait_before_headers": True}]) as (url, state):
            dispatcher = OrderedEventDispatcher(HttpEventSink(url, timeout=10), drain_timeout=.06)
            dispatcher(observed(1))
            dispatcher(observed(2))
            self.assertTrue(state["entered"].wait(1))
            started = monotonic()
            with self.assertRaises(DeliveryError) as raised:
                dispatcher.close()
            self.assertLess(monotonic()-started, 1)
            self.assertFalse(dispatcher.worker_alive)
            self.assertEqual([event["event_id"] for event in dispatcher.pending_events], ["event-1", "event-2"])
            self.assertTrue(raised.exception.delivery_uncertain)

    def test_flush_timeout_does_not_silently_discard_queue(self):
        sink = ControlledSink()
        dispatcher = OrderedEventDispatcher(sink)
        dispatcher(observed())
        self.assertTrue(sink.entered.wait(1))
        with self.assertRaises(DeliveryError):
            dispatcher.flush(timeout=.02)
        self.assertEqual(len(dispatcher.pending_events), 1)
        sink.release.set()
        dispatcher.flush(timeout=1)
        dispatcher.close()
        dispatcher.close()
        self.assertEqual(dispatcher.pending_events, ())
        self.assertFalse(dispatcher.worker_alive)

    def test_dispatcher_has_no_file_or_stdout_operations(self):
        sink = ControlledSink()
        sink.release.set()
        output, errors = io.StringIO(), io.StringIO()
        with patch("builtins.open", side_effect=AssertionError("No file IO permitted")), \
                patch.object(Path, "open", side_effect=AssertionError("No file IO permitted")), \
                patch("os.open", side_effect=AssertionError("No OS file IO permitted")), \
                redirect_stdout(output), redirect_stderr(errors):
            with OrderedEventDispatcher(sink) as dispatcher:
                dispatcher(observed())
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(errors.getvalue(), "")
        self.assertEqual(dispatcher.stats["acknowledged"], 1)


if __name__ == "__main__":
    unittest.main()
