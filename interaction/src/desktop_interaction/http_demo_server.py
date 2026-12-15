"""Loopback-only simulated HTTP peer for desktop integration tests.

This is not Java, DeepSeek, or a translation service. It returns an explicit fixed
mock string and never forwards requests, reads credentials, or controls an app.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import threading
import time

from .backend import MockBackend, append_jsonl
from .protocol import ProtocolError, validate_event


MAX_BODY_BYTES = 1024 * 1024


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ProtocolError("Duplicate JSON key")
        value[key] = item
    return value


def _constant(value):
    raise ProtocolError("Non-JSON constant")


class DemoServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port=0, *, translation="HTTP_UIA_v{draft_version}", delay=0.0, log=None):
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("Port must be within 0..65535")
        if not isinstance(translation, str):
            raise ValueError("Translation must be text")
        if not math.isfinite(delay) or not 0 <= delay <= 60:
            raise ValueError("Delay must be finite and within 0..60 seconds")
        self.translation, self.delay = translation, float(delay)
        self.log = Path(log) if log else None
        self._log_lock = threading.Lock()
        # No host argument: this integration peer cannot bind a public interface.
        super().__init__(("127.0.0.1", port), DemoHandler)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/events"

    def record(self, event):
        if self.log:
            with self._log_lock:
                append_jsonl(self.log, event)


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "InteractionSimulatedPeer/0.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, *args):
        # Do not echo URLs, request bodies, headers, or tokens to the terminal.
        pass

    def _reply(self, status, raw=b"", media="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if self.command != "HEAD" and raw:
            try:
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass  # A deliberately timed-out test client may already be gone.

    def _error(self, status, code):
        self._reply(status, (json.dumps({"error": code}) + "\n").encode("utf-8"))

    def do_POST(self):
        if self.path != "/events":
            self._error(404, "unknown_route")
            return
        if self.headers.get("Transfer-Encoding"):
            self._error(400, "unsupported_transfer_encoding")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1:
            self._error(411 if not lengths else 400, "content_length_required")
            return
        try:
            length = int(lengths[0])
        except ValueError:
            self._error(400, "invalid_content_length")
            return
        if not 0 < length <= MAX_BODY_BYTES:
            self._error(413 if length > MAX_BODY_BYTES else 400, "invalid_body_size")
            return
        try:
            raw = self.rfile.read(length)
            if len(raw) != length or raw.startswith(b"\xef\xbb\xbf"):
                raise ProtocolError("Incomplete body or BOM")
            event = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant)
            validate_event(event)
            if event["type"] not in ("draft.requested", "draft.result"):
                raise ProtocolError("Only request and actual result events are accepted")
        except (ValueError, UnicodeError, OSError, TypeError, KeyError):
            self._error(400, "invalid_event")
            return
        try:
            self.server.record(event)
            if event["type"] == "draft.result":
                self._reply(204)
                return
            if self.server.delay:
                time.sleep(self.server.delay)
            responses = []
            backend = MockBackend(translated_text=self.server.translation)
            backend.submit(event, responses.append)
            backend.poll()
            response = responses[0]
            self.server.record(response)
            self._reply(200, (json.dumps(response, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"),
                        "application/x-ndjson; charset=utf-8")
        except (OSError, ValueError, TypeError):
            self._error(500, "simulated_peer_failure")

    def _unsupported(self):
        self._error(405, "post_required")

    do_GET = _unsupported
    do_PUT = _unsupported
    do_PATCH = _unsupported
    do_DELETE = _unsupported
    do_OPTIONS = _unsupported
    do_HEAD = _unsupported


def parser():
    result = argparse.ArgumentParser(description="Loopback local simulated peer; no Java/DeepSeek")
    result.add_argument("--translation", default="HTTP_UIA_v{draft_version}")
    result.add_argument("--delay", type=float, default=0)
    result.add_argument("--port", type=int, default=0)
    result.add_argument("--ready-file", type=Path)
    result.add_argument("--log", type=Path)
    return result


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        server = DemoServer(args.port, translation=args.translation, delay=args.delay, log=args.log)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Could not start loopback simulated peer: {exc}") from None
    try:
        if args.ready_file:
            args.ready_file.parent.mkdir(parents=True, exist_ok=True)
            args.ready_file.write_text(json.dumps({"url": server.url, "pid": os.getpid(),
                                                   "simulated": True, "java": False,
                                                   "deepseek": False}) + "\n", encoding="utf-8")
        print("LOCAL SIMULATED PEER; NO JAVA OR DEEPSEEK; fixed mock output only", flush=True)
        print(server.url, flush=True)
        server.serve_forever(poll_interval=.1)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
