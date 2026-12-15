"""Real loopback HTTP, durable files and child lifecycle; no paid API or desktop."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Queue
import sys
from threading import Event, Thread
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from integration.capture_bridge import BridgeError, CaptureControl, MAX_BYTES, _collect_batch, _Queued, run_bridge


def observation(index=1, text="Alice: 晚饭吃什么？ お風呂に行きます。"):
    return {"schema_version": "1.0", "type": "chat.observed", "event_id": f"obs-{index}",
            "session_id": "bridge-test", "created_at": "2026-11-01T01:00:00+08:00",
            "request_id": None, "payload": {"message_id": f"local-{index}", "revision": 1,
                "raw_text": text, "author_hint": None, "channel_hint": None, "source": "fixture",
                "captured_at": "2026-11-01T01:00:00+08:00", "ocr_confidence": .97,
                "metadata": {"fixture_note": "保留可选字段"}}}


def translation(event):
    return {"schema_version": "1.0", "type": "chat.translated", "event_id": "translation-" + event["event_id"],
            "session_id": event["session_id"], "created_at": "2026-11-01T01:00:01+08:00",
            "request_id": None, "payload": {"source_message_id": event["payload"]["message_id"],
                "source_revision": event["payload"]["revision"], "translated_text": "一起吃饭吧。",
                "target_language": "zh-CN", "detected_source_language": "ja", "status": "ready"}}


def encoded(event):
    return json.dumps(event, ensure_ascii=False, allow_nan=False).encode("utf-8")


@contextmanager
def server(responder):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            self.server.requests.append(raw)
            self.server.paths.append(self.path)
            status, body, content_type = responder(raw)
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if status == 302:
                self.send_header("Location", "/must-not-follow")
            self.end_headers()
            self.wfile.write(body)

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    http.requests = []
    http.paths = []
    worker = Thread(target=http.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
    worker.start()
    try:
        yield http, f"http://127.0.0.1:{http.server_address[1]}/events"
    finally:
        http.shutdown()
        http.server_close()
        worker.join(timeout=2)


def ready(raw):
    return 200, encoded(translation(json.loads(raw))), "application/json; charset=utf-8"


class CaptureBridgeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1] / ".test-tmp" / uuid4().hex
        self.root.mkdir(parents=True)
        self.input = self.root / "input.jsonl"
        self.journal = self.root / "events.jsonl"
        self.responses = self.root / "responses.jsonl"

    def tearDown(self):
        for item in self.root.iterdir():
            item.unlink()
        self.root.rmdir()

    def write(self, *events):
        self.input.write_bytes(b"".join(encoded(event) + b"\n" for event in events))

    def run_bridge(self, url, **kwargs):
        return run_bridge(backend_url=url, session_id="bridge-test", journal=self.journal,
                          input_path=self.input, response_journal=self.responses, timeout=2, **kwargs)

    def test_order_unicode_original_ids_and_journal_before_http(self):
        original = [observation(i) for i in range(4)]
        original[2]["payload"]["revision"] = 2
        self.write(*original)
        seen_at_post = []

        def responder(raw):
            event = json.loads(raw)
            durable = [json.loads(line) for line in self.journal.read_bytes().splitlines()]
            seen_at_post.append(any(item == event for item in durable))
            return ready(raw)

        with server(responder) as (http, url):
            result = self.run_bridge(url)
        self.assertEqual([json.loads(raw) for raw in http.requests], original)
        self.assertEqual(seen_at_post, [True] * 4)
        self.assertEqual(self.journal.read_bytes(), self.input.read_bytes())
        self.assertEqual(result, {"journaled": 4, "posted": 4, "translated": 4, "duplicates": 0, "pending": 0})
        self.assertEqual(len(self.responses.read_bytes().splitlines()), 4)
        self.assertIn("一起吃饭吧", self.responses.read_text(encoding="utf-8"))

    def test_private_transport_skips_own_rows_and_counts_only_ready_as_translated(self):
        rows = [observation(i, text) for i, text in enumerate(
            ("我：Hi", " Ｍｉｘ ： 晚安", "Hello!", "Mia: 我：Hello", "我://example", "Mix: Test"))]
        for row in rows[:-1]:
            row["payload"]["source"] = "ocr"
        rows[2]["payload"]["author_hint"] = "Mix"
        self.write(*rows)

        def responder(raw):
            event = json.loads(raw)
            if event["event_id"] == "obs-3":
                return ready(raw)
            if event["event_id"] == "obs-4":
                return 204, b"", "application/json"
            result = translation(event)
            result["payload"].update(status="failed", translated_text=None,
                                     error={"code": "timeout", "message": "private"})
            return 200, encoded(result), "application/json"

        with server(responder) as (http, url):
            counts = run_bridge(backend_url=url, session_id="bridge-test", input_path=self.input,
                                self_authors="我, Mix")
        self.assertEqual([json.loads(row) for row in http.requests], rows[3:])
        self.assertEqual(counts, {"observed": 6, "skipped_self": 3, "failed": 1,
                                  "journaled": 0, "posted": 3, "translated": 1,
                                  "duplicates": 1, "pending": 0})
        self.assertEqual(list(self.root.iterdir()), [self.input])
        with self.assertRaises(BridgeError):
            run_bridge(backend_url=url, session_id="bridge-test", input_path=self.input,
                       response_journal=self.responses)
        self.assertFalse(self.responses.exists())

    def test_private_transport_reports_uncertain_delivery_without_plaintext_journals(self):
        self.write(observation(1))
        with server(lambda _: (503, b"sensitive text", "text/plain")) as (_, url):
            with self.assertRaises(BridgeError) as caught:
                run_bridge(backend_url=url, session_id="bridge-test", input_path=self.input)
        self.assertEqual(caught.exception.counts["pending"], 1)
        self.assertEqual(caught.exception.counts["journaled"], 0)
        self.assertNotIn("sensitive", str(caught.exception))
        self.assertEqual(list(self.root.iterdir()), [self.input])

    def test_managed_child_pauses_and_stops_while_a_post_is_still_pending(self):
        region = {"config_version": "1", "coordinate_space": "output_pixels", "backend": "dxcam",
                  "left": 0, "top": 0, "width": 1, "height": 1, "output_width": 2, "output_height": 2,
                  "device_idx": 0, "output_idx": 0, "created_at": "2026-12-16T01:00:00+08:00",
                  "target_window": {"hwnd": 123, "pid": 456}}
        control = CaptureControl(region)
        child = self.root / "fake-live.py"
        frames = self.root / "numeric-test-counter"
        src = Path(__file__).resolve().parents[2] / "capture/src"
        child.write_text(
            "import os, sys, time\n"
            "assert 'DEEPSEEK_API_KEY' not in os.environ\n"
            "assert 'MIX_SELF_AUTHORS' not in os.environ\n"
            f"sys.path.insert(0, {str(src)!r})\n"
            "from chat_capture.live import GracefulStop\n"
            "from chat_capture.managed import LiveControl\n"
            "stop = GracefulStop()\ncontrol = LiveControl(stop)\n"
            f"assert control.connect() == {region!r}\n"
            "class Guard:\n"
            "    def pause(self): pass\n"
            "    def grab(self):\n"
            f"        with open({str(frames)!r}, 'ab') as f: f.write(b'1')\n"
            "        return object()\n"
            "guard = Guard()\n"
            f"sys.stdout.buffer.write({encoded(observation(1))!r} + b'\\n')\n"
            f"sys.stdout.buffer.write({encoded(observation(2))!r} + b'\\n')\n"
            "while not stop.requested:\n    control.grab(guard)\n    time.sleep(.02)\n", encoding="utf-8")
        sent, finish = Event(), Event()

        def stall(raw):
            sent.set()
            finish.wait(5)
            return ready(raw)

        def await_status(state):
            deadline = time.monotonic() + 3
            while control.status != state and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(control.status, state)

        outcome = {}

        def work():
            outcome.update(run_bridge(backend_url=url, session_id="bridge-test", control=control,
                                      capture_python=sys.executable, capture_args=[child], timeout=8))

        with (server(stall) as (http, url), patch.dict(os.environ, DEEPSEEK_API_KEY="not-for-child",
                                                      MIX_SELF_AUTHORS="private")):
            worker = Thread(target=work, daemon=True)
            worker.start()
            try:
                self.assertTrue(sent.wait(4))
                await_status("capturing")
                control.pause(True)
                await_status("paused")
                paused_at = frames.stat().st_size
                time.sleep(.1)
                self.assertEqual(frames.stat().st_size, paused_at)
                control.pause(False)
                await_status("capturing")
                self.assertGreater(frames.stat().st_size, paused_at)
                control.close()
                await_status("stopped")
                stopped_at = frames.stat().st_size
                time.sleep(.1)
                self.assertEqual(frames.stat().st_size, stopped_at)
            finally:
                control.close()
                finish.set()
                worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(http.requests), 1)
            self.assertEqual(outcome["posted"], 1)
            self.assertFalse(self.journal.exists())

    def test_duplicate_ack_204_and_same_event_identity(self):
        event = observation()
        self.write(event, event)
        seen = set()

        def responder(raw):
            event_id = json.loads(raw)["event_id"]
            if event_id in seen:
                return 204, b"", "application/json"
            seen.add(event_id)
            return ready(raw)

        with server(responder) as (http, url):
            result = self.run_bridge(url)
        self.assertEqual(http.requests[0], http.requests[1])
        self.assertEqual(result["duplicates"], 1)
        self.assertEqual(result["translated"], 1)
        self.assertEqual(result["posted"], 2)

    def test_batch_orders_durable_events_and_validates_null_and_failed_results(self):
        items = [observation(i) for i in range(4)]
        items[1]["payload"]["revision"] = 2
        self.write(*items)
        timing = self.root / "timing.jsonl"
        durable = []
        failed = translation(items[2])
        failed["payload"].update(status="failed", translated_text=None,
                                  error={"code": "model_error", "message": "Translation unavailable"})

        def responder(raw):
            durable.append([json.loads(row) for row in self.journal.read_bytes().splitlines()])
            if "events" not in json.loads(raw):
                return ready(raw)
            return 200, encoded({"results": [translation(items[0]), None, failed]}), "application/json"

        with server(responder) as (http, url), patch("integration.capture_bridge._BATCH_WAIT", .5):
            result = self.run_bridge(url, batch_size=3, timing_path=timing)
        self.assertEqual(http.paths, ["/events/batch", "/events"])
        self.assertEqual([json.loads(raw) for raw in http.requests], [{"events": items[:3]}, items[3]])
        self.assertEqual(durable[0][:3], items[:3])
        self.assertEqual(durable[1], items)
        self.assertEqual(self.journal.read_bytes(), self.input.read_bytes())
        self.assertEqual(result, {"journaled": 4, "posted": 4, "translated": 3, "duplicates": 1, "pending": 0})
        self.assertEqual([json.loads(row) for row in self.responses.read_bytes().splitlines()],
                         [translation(items[0]), failed, translation(items[3])])
        times = [json.loads(row) for row in timing.read_bytes().splitlines()]
        self.assertEqual([row.get("batch_size", 1) for row in times], [3, 3, 3, 1])
        self.assertEqual(len({row["post_ms"] for row in times[:3]}), 1)

    def test_batch_rejects_unsafe_urls_and_sizes_before_journaling(self):
        self.write(observation())
        for size in (False, True, 0, 4, -1, 2.0, "3", None):
            with self.subTest(size=size), self.assertRaises(BridgeError) as raised:
                self.run_bridge("http://127.0.0.1:1/events", batch_size=size)
            self.assertEqual(raised.exception.code, "invalid_batch_size")
        for url in ("http://192.0.2.1/events", "http://127.0.0.1/another", "http://localhost/events?q=1"):
            with self.subTest(url=url), self.assertRaises(BridgeError) as raised:
                self.run_bridge(url, batch_size=2)
            self.assertEqual(raised.exception.code, "batch_requires_local_events_url")
        self.assertFalse(self.journal.exists())

    def test_batch_uses_one_deadline_for_all_following_entries(self):
        item = _Queued(b"{}", {}, None, None)
        queue = Mock()
        queue.get.return_value = item
        with patch("integration.capture_bridge.time.monotonic", side_effect=[10, 10, 10.009]):
            batch, carry = _collect_batch(item, queue, Event(), 3)
        self.assertEqual(len(batch), 3)
        self.assertIsNone(carry)
        self.assertAlmostEqual(queue.get.call_args_list[0].kwargs["timeout"], .012)
        self.assertAlmostEqual(queue.get.call_args_list[1].kwargs["timeout"], .003)

    def test_batch_boundary_and_overflow_retain_fifo_prefix(self):
        queue = Queue()
        item = _Queued(b"{}", {}, None, None)
        exactly = MAX_BYTES - len(b'{"events":[{},]}')
        queue.put(item)
        queue.put(item)
        first = _Queued(b"x" * exactly, {}, None, None)
        batch, carry = _collect_batch(first, queue, Event(), 3)
        self.assertEqual(batch, [first, item])
        self.assertIsNone(carry)
        self.assertEqual(queue.qsize(), 1)
        first = _Queued(b"x" * (exactly + 1), {}, None, None)
        batch, carry = _collect_batch(first, queue, Event(), 3)
        self.assertEqual(batch, [first])
        self.assertIs(carry, item)

    def test_too_large_to_batch_is_sent_alone_and_remainder_is_combined(self):
        items = [observation(1, "x" * (MAX_BYTES - 600)), observation(2), observation(3)]
        self.assertLess(len(encoded(items[0])), MAX_BYTES - 20)
        self.assertGreater(len(encoded(items[0])) + len(encoded(items[1])), MAX_BYTES)
        self.write(*items)

        def responder(raw):
            request = json.loads(raw)
            if "events" not in request:
                return ready(raw)
            return 200, encoded({"results": [translation(e) for e in request["events"]]}), "application/json"

        with server(responder) as (http, url), patch("integration.capture_bridge._BATCH_WAIT", .5):
            result = self.run_bridge(url, batch_size=3)
        self.assertEqual(http.paths, ["/events", "/events/batch"])
        self.assertEqual(json.loads(http.requests[1]), {"events": items[1:]})
        self.assertEqual(result["posted"], 3)
        self.assertEqual([json.loads(row) for row in self.responses.read_bytes().splitlines()],
                         [translation(e) for e in items])

    def test_batch_malformed_replies_reject_all_positions_and_never_retry(self):
        a, b = observation(1), observation(2)
        self.write(a, b)
        broken = translation(b)
        broken["payload"]["translated_text"] = "\ud800"
        variants = [(204, b""), (503, b"private"), (200, encoded({"results": [None]})),
                    (200, json.dumps({"results": [translation(a), broken]}).encode()),
                    (200, encoded({"results": [None, None, None]})),
                    (200, encoded({"results": [translation(a), translation(a)]})),
                    (200, encoded({"results": [translation(a), False]})),
                    (200, encoded({"results": [translation(a), {"bad": 1}]})),
                    (200, b'{"results":[null,null],"results":[null,null]}')]
        for index, (status, raw) in enumerate(variants):
            with (self.subTest(index=index), server(lambda _: (status, raw, "application/json")) as (http, url),
                  patch("integration.capture_bridge._BATCH_WAIT", .5)):
                with self.assertRaises(BridgeError) as raised:
                    self.run_bridge(url, batch_size=2)
                self.assertEqual(http.paths, ["/events/batch"])
                self.assertEqual(raised.exception.counts["pending"], 2)
                self.assertEqual(raised.exception.counts["posted"], 0)
                self.assertEqual(self.responses.read_bytes(), b"")

    def test_batch_response_limit_applies_to_individual_results(self):
        a, b = observation(1), observation(2)
        self.write(a, b)
        first, second = translation(a), translation(b)
        for result in (first, second):
            result["payload"]["translated_text"] = "x" * (MAX_BYTES // 2)
        body = encoded({"results": [first, second]})
        self.assertGreater(len(body), MAX_BYTES)
        with server(lambda _: (200, body, "application/json")) as (_, url), patch("integration.capture_bridge._BATCH_WAIT", .5):
            self.assertEqual(self.run_bridge(url, batch_size=2)["posted"], 2)
            for text in ("x" * MAX_BYTES, "你" * (MAX_BYTES // 6 + 1)):
                first["payload"]["translated_text"] = text
                body = json.dumps({"results": [first, None]}, ensure_ascii=True).encode()
                with self.assertRaises(BridgeError) as raised:
                    self.run_bridge(url, batch_size=2)
                self.assertEqual(raised.exception.code, "http_response_too_large")
                self.assertEqual(raised.exception.counts["pending"], 2)

    def test_stop_during_batch_coalescing_leaves_all_observations_pending(self):
        stop = Event()
        self.write(observation(1), observation(2))

        def collect(*args):
            prefix = _collect_batch(*args)
            stop.set()
            return prefix

        with (server(ready) as (http, url), patch("integration.capture_bridge._BATCH_WAIT", .5),
              patch("integration.capture_bridge._collect_batch", side_effect=collect)):
            result = self.run_bridge(url, batch_size=2, stop_event=stop)
        self.assertEqual(http.paths, [])
        self.assertEqual(result["pending"], 2)
        self.assertEqual(self.journal.read_bytes(), self.input.read_bytes())

    def test_optional_timings_include_blocked_wait_and_ack_with_no_content(self):
        self.write(observation(1), observation(2))
        timing = self.root / "bridge-timings.jsonl"

        def responder(raw):
            if json.loads(raw)["event_id"] == "obs-1":
                # Ensure the reader has the second event before delaying the reply.
                deadline = time.monotonic() + 1
                while len(self.journal.read_bytes().splitlines()) < 2 and time.monotonic() < deadline:
                    time.sleep(.005)
                time.sleep(.04)
                return ready(raw)
            return 204, b"", "application/json"

        with server(responder) as (_, url):
            result = self.run_bridge(url, timing_path=timing)
        rows = [json.loads(line) for line in timing.read_bytes().splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(result["duplicates"], 1)
        for row in rows:
            self.assertEqual(set(row), {"journal_ms", "queue_wait_ms", "post_ms", "queue_depth_after_get"})
            self.assertTrue(all(type(v) in (int, float) and v >= 0 for v in row.values()))
        self.assertGreaterEqual(rows[0]["post_ms"], 35)
        self.assertGreaterEqual(rows[1]["queue_wait_ms"], 30)

    def test_timing_path_cannot_overwrite_or_alias_input_or_journals(self):
        self.write(observation())
        existing = self.root / "old.jsonl"
        existing.write_bytes(b"preserve")
        for path in (self.input, self.journal, self.responses, existing):
            with self.subTest(path=path.name), self.assertRaises(BridgeError) as raised:
                self.run_bridge("http://127.0.0.1:1/events", timing_path=path)
            expected = "timing_file_already_exists" if path == existing else "input_and_journals_must_differ"
            self.assertEqual(raised.exception.code, expected)
        self.assertEqual(existing.read_bytes(), b"preserve")
        alias = self.root / "alias.jsonl"
        os.link(self.input, alias)
        with self.assertRaises(BridgeError) as raised:
            self.run_bridge("http://127.0.0.1:1/events", timing_path=alias)
        self.assertEqual(raised.exception.code, "input_and_journals_must_differ")

    def test_http_failure_stops_without_retry_and_retains_pending(self):
        self.write(*(observation(i) for i in range(10)))
        timing = self.root / "bridge-timings.jsonl"
        with server(lambda raw: (503, b"private response must not be logged", "text/plain")) as (http, url):
            with self.assertRaises(BridgeError) as raised:
                self.run_bridge(url, timing_path=timing)
        self.assertEqual(timing.read_bytes(), b"")
        self.assertEqual(len(http.requests), 1)
        self.assertEqual(raised.exception.code, "http_status_503")
        self.assertEqual(raised.exception.counts["posted"], 0)
        self.assertGreaterEqual(raised.exception.counts["pending"], 1)
        self.assertNotIn("private", str(raised.exception))
        self.assertEqual(json.loads(self.journal.read_bytes().splitlines()[0]), observation(0))

    def test_mismatched_source_revision_or_session_rejected(self):
        self.write(observation())
        variants = [("session_id", "other-session"), ("source_message_id", "other-message"),
                    ("source_revision", 2), ("source_revision", True)]
        for key, value in variants:
            with self.subTest(key=key, value=value):
                def responder(raw):
                    reply = translation(json.loads(raw))
                    (reply if key == "session_id" else reply["payload"])[key] = value
                    return 200, encoded(reply), "application/json"
                with server(responder) as (http, url):
                    with self.assertRaises(BridgeError):
                        self.run_bridge(url)
                self.assertEqual(len(http.requests), 1)

    def test_failed_translation_is_valid_and_retained(self):
        self.write(observation())

        def responder(raw):
            reply = translation(json.loads(raw))
            reply["payload"].update(status="failed", translated_text=None,
                                     error={"code": "model_timeout", "message": "Translation unavailable"})
            return 200, encoded(reply), "application/json"

        with server(responder) as (_, url):
            result = self.run_bridge(url)
        self.assertEqual(result["posted"], 1)
        self.assertEqual(json.loads(self.responses.read_bytes())["payload"]["status"], "failed")

    def test_redirect_is_not_followed(self):
        self.write(observation())
        with server(lambda raw: (302, b"", "application/json")) as (http, url):
            with self.assertRaises(BridgeError) as raised:
                self.run_bridge(url)
        self.assertEqual(raised.exception.code, "http_redirect_blocked")
        self.assertEqual(len(http.requests), 1)

    def test_invalid_utf8_bom_duplicate_keys_blank_and_oversize_stop_before_http(self):
        valid = encoded(observation())
        variants = [b"\xff\n", b"\xef\xbb\xbf" + valid + b"\n", b"\n",
                    valid.replace(b'"revision": 1', b'"revision": 1, "revision": 2') + b"\n",
                    b" " * (MAX_BYTES + 1) + b"\n"]
        for raw in variants:
            with self.subTest(first=raw[:12]):
                self.input.write_bytes(raw)
                with server(ready) as (http, url):
                    with self.assertRaises(BridgeError):
                        self.run_bridge(url)
                self.assertEqual(http.requests, [])
        self.assertEqual(self.journal.read_bytes(), b"")

    def test_cross_session_wrong_type_and_invalid_confidence_rejected(self):
        variants = []
        wrong_session = observation()
        wrong_session["session_id"] = "other-session"
        variants.append(wrong_session)
        variants.append(translation(observation()))
        for value in (True, -1, 1.1, 10**1000):
            event = observation()
            event["payload"]["ocr_confidence"] = value
            variants.append(event)
        for event in variants:
            with self.subTest(event=event):
                self.write(event)
                with server(ready) as (http, url):
                    with self.assertRaises(BridgeError):
                        self.run_bridge(url)
                self.assertEqual(http.requests, [])

    def test_invalid_response_bytes_and_content_type(self):
        self.write(observation())
        variants = [(b"not-json", "application/json"),
                    (encoded(translation(observation())), "text/plain"),
                    (b"\xef\xbb\xbf" + encoded(translation(observation())), "application/json"),
                    (b" " * (MAX_BYTES + 1), "application/json")]
        for body, kind in variants:
            with self.subTest(kind=kind, first=body[:20]):
                with server(lambda raw: (200, body, kind)) as (_, url):
                    with self.assertRaises(BridgeError):
                        self.run_bridge(url)

    def test_rejects_same_input_journal_and_partial_journal(self):
        self.write(observation())
        with self.assertRaises(BridgeError) as raised:
            run_bridge(backend_url="http://127.0.0.1:1/events", session_id="bridge-test",
                       journal=self.input, input_path=self.input)
        self.assertEqual(raised.exception.code, "input_and_journals_must_differ")
        self.journal.write_bytes(b'{"partial":')
        with self.assertRaises(BridgeError) as raised:
            self.run_bridge("http://127.0.0.1:1/events")
        self.assertEqual(raised.exception.code, "journal_has_incomplete_final_line")

    def test_already_stopped_does_not_start_capture(self):
        stop = Event()
        stop.set()
        result = run_bridge(backend_url="http://127.0.0.1:1/events", session_id="bridge-test",
                            journal=self.journal, capture_python="nonexistent-python",
                            capture_args=["nonexistent-capture.py"], stop_event=stop)
        self.assertEqual(result["journaled"], 0)
        self.assertFalse(self.journal.exists())

    def test_subprocess_real_stdout_utf8_and_nonzero_exit_reported(self):
        event = observation()
        child_script = self.root / "capture_test.py"
        child_script.write_text("import sys\nsys.stdout.buffer.write(" + repr(encoded(event) + b"\n")
                                + ")\nsys.stdout.buffer.flush()\n", encoding="utf-8")
        with server(ready) as (_, url):
            result = run_bridge(backend_url=url, session_id="bridge-test", journal=self.journal,
                                capture_python=sys.executable, capture_args=[str(child_script)], timeout=2)
        self.assertEqual(result["posted"], 1)
        self.assertEqual(json.loads(self.journal.read_bytes()), event)
        child_script.write_text("raise SystemExit(3)\n", encoding="utf-8")
        with server(ready) as (_, url):
            with self.assertRaises(BridgeError) as raised:
                run_bridge(backend_url=url, session_id="bridge-test", journal=self.journal,
                           capture_python=sys.executable, capture_args=[str(child_script)], timeout=2)
        self.assertEqual(raised.exception.code, "capture_process_failed")

    def test_stop_event_finishes_capture_and_journals_last_event(self):
        # The child emulates live capture's existing SIGINT GracefulStop handler.
        # Emitting a final event on shutdown proves the stdout pipe is drained.
        stopped_file = self.root / "child-stopped.txt"
        child_script = self.root / "capture_until_stop.py"
        first, last = observation(1), observation(2)
        child_script.write_text(
            "import signal, sys, time\nfrom pathlib import Path\nstopped = False\n"
            "def stop(signum, frame):\n    global stopped\n    stopped = True\n"
            "signal.signal(signal.SIGINT, stop)\n"
            "sys.stdout.buffer.write(" + repr(encoded(first) + b"\n") + ")\n"
            "sys.stdout.buffer.flush()\n"
            "while not stopped:\n    time.sleep(.02)\n"
            "sys.stdout.buffer.write(" + repr(encoded(last) + b"\n") + ")\n"
            "sys.stdout.buffer.flush()\n"
            "Path(" + repr(str(stopped_file)) + ").write_text('stopped')\n", encoding="utf-8")
        stop = Event()

        def responder(raw):
            stop.set()
            return ready(raw)

        with server(responder) as (http, url):
            result = run_bridge(backend_url=url, session_id="bridge-test", journal=self.journal,
                                capture_python=sys.executable, capture_args=[str(child_script)],
                                timeout=2, stop_event=stop)
        self.assertTrue(stopped_file.exists())
        self.assertEqual(len(http.requests), 1)
        self.assertEqual([json.loads(line) for line in self.journal.read_bytes().splitlines()], [first, last])
        self.assertEqual(result["pending"], 1)


if __name__ == "__main__":
    unittest.main()
