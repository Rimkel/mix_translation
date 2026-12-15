"""Real localhost HTTP delivery of fixture events; no desktop or model calls.

Fixtures prove the transport/pipeline, not OCR accuracy. The downstream receiver
reads request bodies directly in memory and never tails an event file.
"""
from contextlib import contextmanager
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Event, Lock, Thread
from time import monotonic, sleep
import unittest
from uuid import uuid4

from chat_capture.cli import main


ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT/"run.py"


@contextmanager
def receiver(*, fail_at=None, first_response_gate=None):
    received, requests = [], []
    lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            value = json.loads(raw.decode("utf-8"))
            with lock:
                received.append(value)
                requests.append({"path": self.path, "headers": dict(self.headers), "raw": raw})
                index = len(received)
            if index == 1 and first_response_gate is not None and not first_response_gate.wait(5):
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if index == fail_at:
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if index % 2 == 0:
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            reply = {"schema_version": "1.0", "type": "chat.translated",
                     "event_id": f"translated-{index}", "session_id": value["session_id"],
                     "created_at": value["created_at"], "request_id": None,
                     "payload": {"source_message_id": value["payload"]["message_id"],
                                 "source_revision": value["payload"]["revision"],
                                 "translated_text": "本地测试回复", "target_language": "zh-CN",
                                 "detected_source_language": "und", "status": "ready"}}
            encoded = json.dumps(reply, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = Thread(target=server.serve_forever, name="capture-http-test", daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/events", received, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        if thread.is_alive():
            raise AssertionError("local test HTTP server did not exit")


class LiveDeliveryCLITests(unittest.TestCase):
    def setUp(self):
        self.directory = (ROOT/".tmp"/f"delivery-cli-{uuid4().hex}").resolve()
        self.directory.mkdir(parents=True)

    def tearDown(self):
        self.assertEqual(self.directory.parent, (ROOT/".tmp").resolve())
        shutil.rmtree(self.directory)

    def invoke(self, *args):
        return subprocess.run([sys.executable, str(RUN), *map(str, args)], cwd=self.directory,
                              capture_output=True, encoding="utf-8", timeout=15)

    def test_http_default_delivers_without_event_file_or_stdout_mirror(self):
        with receiver() as (url, events, requests):
            result = self.invoke("fixture", ROOT/"samples/fixture_boxes.jsonl", "--post-url", url)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(len(events), 8)
        self.assertEqual(len({event["event_id"] for event in events}), 8)
        ok_ids = {event["payload"]["message_id"] for event in events if event["payload"]["raw_text"] == "OK"}
        self.assertEqual(len(ok_ids), 2)
        for event, request in zip(events, requests):
            self.assertEqual(event["type"], "chat.observed")
            self.assertEqual(event["schema_version"], "1.0")
            self.assertIsNone(event["request_id"])
            self.assertEqual(event["payload"]["source"], "fixture")
            self.assertEqual(request["path"], "/events")
            self.assertEqual(int(request["headers"]["Content-Length"]), len(request["raw"]))
            self.assertIn("application/json", request["headers"]["Content-Type"])
            self.assertNotIn("Transfer-Encoding", request["headers"])
            self.assertFalse(request["raw"].startswith(b"\xef\xbb\xbf"))

    def test_http_preserves_revision_order_and_stable_message_id(self):
        with receiver() as (url, events, _):
            result = self.invoke("fixture", ROOT/"samples/correction_boxes.jsonl", "--post-url", url)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(events), 2)
        self.assertEqual([event["payload"]["revision"] for event in events], [1, 2])
        self.assertEqual(events[0]["payload"]["message_id"], events[1]["payload"]["message_id"])
        self.assertNotEqual(events[0]["event_id"], events[1]["event_id"])
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_explicit_stdout_is_a_live_mirror_not_a_regular_file(self):
        with receiver() as (url, events, _):
            result = self.invoke("fixture", ROOT/"samples/correction_boxes.jsonl", "--post-url", url,
                                 "--output", "-")
        self.assertEqual(result.returncode, 0, result.stderr)
        mirrored = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(mirrored, events)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_slow_http_response_does_not_block_processing_while_queue_has_room(self):
        gate = Event()
        output, errors, returned = io.StringIO(), io.StringIO(), []
        with receiver(first_response_gate=gate) as (url, events, _):
            def run():
                try:
                    returned.append(main(["fixture", str(ROOT/"samples/fixture_boxes.jsonl"), "--post-url", url]))
                except BaseException as exc:
                    returned.append(exc)

            worker = Thread(target=run, name="capture-cli-in-memory-test", daemon=True)
            with redirect_stdout(output), redirect_stderr(errors):
                worker.start()
                try:
                    deadline = monotonic()+3
                    while "frame=2" not in errors.getvalue() and worker.is_alive() and monotonic() < deadline:
                        sleep(.005)
                    self.assertIn("frame=2", errors.getvalue(), "HTTP wait blocked recognition/processing before queue filled")
                    self.assertTrue(worker.is_alive(), "producer should finish only after the HTTP queue drains")
                    deadline = monotonic()+2
                    while not events and worker.is_alive() and monotonic() < deadline:
                        sleep(.005)
                    self.assertEqual(len(events), 1, "server must still be waiting to acknowledge the first event")
                finally:
                    gate.set()
                    worker.join(timeout=8)
            self.assertFalse(worker.is_alive(), "CLI/dispatcher did not close after receiver resumed")
        self.assertEqual(returned, [0], str(returned)+errors.getvalue())
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(len(events), 8)

    def test_http_failure_exposes_pending_original_events_and_does_not_blindly_retry(self):
        with receiver(fail_at=2) as (url, events, _):
            result = self.invoke("fixture", ROOT/"samples/correction_boxes.jsonl", "--post-url", url)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(events), 2, "failed event must not be automatically retried")
        pending = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(pending), 1, result.stderr)
        self.assertEqual(pending[0], events[1])
        self.assertEqual(pending[0]["payload"]["revision"], 2)
        self.assertIn("unconfirmed", result.stderr.lower())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_failure_fallback_does_not_repeat_explicitly_mirrored_events(self):
        with receiver(fail_at=2) as (url, events, _):
            result = self.invoke("fixture", ROOT/"samples/correction_boxes.jsonl", "--post-url", url,
                                 "--output", "-")
        self.assertEqual(result.returncode, 1)
        stdout_events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(stdout_events, events)
        self.assertEqual(len({event["event_id"] for event in stdout_events}), len(stdout_events))


if __name__ == "__main__":
    unittest.main()
