"""Explicit HTTP transport; callbacks and notices are delivered only by poll().

Transport contract (not an assertion about any Java endpoint): POST one v1 JSON
envelope to the configured URL. A draft.requested reply is one application/json
event or complete application/x-ndjson lines. A draft.result accepts an empty 2xx
acknowledgement. No retries, redirects, translation calls or desktop authority.
"""
from __future__ import annotations

import copy
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
import json
import math
from queue import Empty, SimpleQueue
import socket
import time
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .protocol import ProtocolError, new_event, validate_event


class TransportError(RuntimeError):
    """Sanitized transport failure; never contains response bodies or credentials."""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fp.close()
        raise TransportError("http_redirect_blocked", "HTTP redirects are disabled")


@dataclass
class _Job:
    future: Future
    event: dict
    callback: Callable[[dict], None] | None


def _json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError("Duplicate JSON object key")
        result[key] = value
    return result


def _reject_constant(value):
    raise ProtocolError("Non-JSON numeric constant")


class HttpBackendClient:
    """Bounded background HTTP I/O with a caller-thread delivery queue.

    ``cancel`` deliberately does not remove an already submitted response: the
    Controller remains responsible for rejecting late results locally. ``close``
    prevents new work and discards delivery; running socket calls finish or time
    out. Use a finite timeout; urllib cannot cancel a running DNS/socket call.
    """
    def __init__(self, url: str, *, timeout: float = 5.0, bearer_token: str | None = None,
                 max_response_bytes: int = 1024 * 1024, max_workers: int = 2,
                 max_inflight: int = 16, notify: Callable[[str], None] | None = None):
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid backend URL") from exc
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or
                parsed.username is not None or parsed.password is not None or parsed.fragment or
                any(character.isspace() for character in url)):
            raise ValueError("Backend URL must be an explicit HTTP(S) URL without credentials or fragment")
        if not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("HTTP timeout must be finite and within (0, 60] seconds")
        if type(max_response_bytes) is not int or not 1 <= max_response_bytes <= 1024 * 1024:
            raise ValueError("Response limit must be between 1 byte and 1 MiB")
        if type(max_workers) is not int or not 1 <= max_workers <= 8:
            raise ValueError("max_workers must be within 1..8")
        if type(max_inflight) is not int or not 1 <= max_inflight <= 64:
            raise ValueError("max_inflight must be within 1..64")
        if bearer_token is not None and (not isinstance(bearer_token, str) or not bearer_token or
                                         any(ord(c) < 33 or ord(c) > 126 for c in bearer_token)):
            raise ValueError("Bearer token must contain printable ASCII without whitespace")
        if bearer_token and parsed.scheme != "https" and parsed.hostname.lower() not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("A bearer token requires HTTPS except on an explicit loopback URL")
        self.url, self.timeout = url, float(timeout)
        self._token = bearer_token
        self.max_response_bytes, self.max_inflight = max_response_bytes, max_inflight
        self.notify = notify or (lambda message: None)
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="interaction-http")
        self._jobs: list[_Job] = []
        self._completed = SimpleQueue()
        self._closed = False

    def _queue(self, event, callback):
        if self._closed:
            raise RuntimeError("HTTP backend is closed")
        if len(self._jobs) >= self.max_inflight:
            raise RuntimeError("HTTP backend queue is full")
        # An adapter must not gain a mutable reference to the Controller's request.
        saved = copy.deepcopy(event)
        future = self._executor.submit(self._post, saved, callback is not None)
        job = _Job(future, saved, callback)
        self._jobs.append(job)
        # A completion callback only writes this queue, never desktop/UI state.
        # This preserves actual network completion order even if poll is late.
        future.add_done_callback(lambda completed: self._completed.put(job))

    def submit(self, request: dict, callback: Callable[[dict], None]) -> None:
        validate_event(request)
        if request["type"] != "draft.requested" or not callable(callback):
            raise ProtocolError("submit requires draft.requested and a callback")
        self._queue(request, callback)

    def publish(self, event: dict) -> None:
        """Publish one actually completed draft.result; no local outcome changes."""
        validate_event(event)
        if event["type"] != "draft.result":
            raise ProtocolError("publish accepts only draft.result")
        self._queue(event, None)

    def cancel(self, request_id: str) -> None:
        # Network cancellation is best-effort in real transports. Retaining the
        # response also tests that cancellation never relies on dropping a queue.
        pass

    def _post(self, event: dict, expect_reply: bool) -> list[dict]:
        body = (json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
        if len(body) > 1024 * 1024:
            raise TransportError("http_request_too_large", "Request exceeds the 1 MiB limit")
        headers = {"Content-Type": "application/json; charset=utf-8",
                   "Accept": "application/json, application/x-ndjson", "Accept-Encoding": "identity"}
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        request = Request(self.url, data=body, headers=headers, method="POST")
        # Explicit endpoint and credentials only; no ambient proxy credentials.
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        start = time.monotonic()
        try:
            with opener.open(request, timeout=self.timeout) as response:
                if not 200 <= response.status < 300:
                    raise TransportError("http_status", "Backend returned a non-success HTTP status")
                encoding = response.headers.get("Content-Encoding", "identity").lower()
                if encoding not in ("", "identity"):
                    raise TransportError("http_encoding", "Compressed responses are not enabled")
                length = response.headers.get("Content-Length")
                try:
                    length = int(length) if length is not None else None
                    if length is not None:
                        if length < 0:
                            raise TransportError("http_invalid_response", "Invalid response framing")
                        if length > self.max_response_bytes:
                            raise TransportError("http_response_too_large", "Response exceeds the configured limit")
                except ValueError:
                    raise TransportError("http_invalid_response", "Invalid response framing") from None
                chunks, size = [], 0
                while True:
                    if time.monotonic() - start >= self.timeout:
                        raise TransportError("http_timeout", "HTTP backend timed out")
                    chunk = response.read1(min(65536, self.max_response_bytes - size + 1))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > self.max_response_bytes:
                        raise TransportError("http_response_too_large", "Response exceeds the configured limit")
                raw = b"".join(chunks)
                if length is not None and size != length:
                    raise TransportError("http_invalid_response", "Response ended before its declared length")
                if not expect_reply:
                    return []
                media_type = response.headers.get_content_type()
                charset = response.headers.get_content_charset()
                if charset and charset.lower() not in ("utf-8", "utf8"):
                    raise TransportError("http_encoding", "Response must use UTF-8")
                return self._decode(raw, media_type, event)
        except TransportError:
            raise
        except HTTPError as exc:
            exc.close()
            code = "http_redirect_blocked" if 300 <= exc.code < 400 else "http_status"
            raise TransportError(code, f"Backend returned HTTP status {exc.code}") from None
        except (TimeoutError, socket.timeout):
            raise TransportError("http_timeout", "HTTP backend timed out") from None
        except URLError as exc:
            code = "http_timeout" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "http_network_error"
            raise TransportError(code, "HTTP backend could not be reached") from None
        except (OSError, ValueError):
            raise TransportError("http_network_error", "HTTP backend I/O failed") from None

    def _decode(self, raw: bytes, media_type: str, request: dict) -> list[dict]:
        try:
            if not raw or raw.startswith(b"\xef\xbb\xbf"):
                raise ProtocolError("Empty response or BOM")
            text = raw.decode("utf-8")
            if media_type == "application/json":
                values = [json.loads(text, object_pairs_hook=_json_object, parse_constant=_reject_constant)]
            elif media_type in ("application/x-ndjson", "application/ndjson"):
                if not text.endswith("\n"):
                    raise ProtocolError("JSONL requires a complete final line")
                values = [json.loads(line, object_pairs_hook=_json_object, parse_constant=_reject_constant)
                          for line in text.split("\n")[:-1]]
            else:
                raise ProtocolError("Unsupported response Content-Type")
            for event in values:
                validate_event(event)
                if event["type"] not in ("draft.proposed", "chat.translated"):
                    raise ProtocolError("Unexpected inbound event")
                if event["session_id"] != request["session_id"]:
                    raise ProtocolError("Other session")
                if event["type"] == "draft.proposed" and event["request_id"] != request["request_id"]:
                    raise ProtocolError("Other request")
            return values
        except (UnicodeError, ValueError, TypeError, KeyError):
            raise TransportError("http_invalid_response", "Backend response failed protocol validation") from None

    def _failure(self, request: dict, error: Exception) -> dict:
        code = error.code if isinstance(error, TransportError) else "http_internal_error"
        message = str(error) if isinstance(error, TransportError) else "HTTP adapter failed"
        payload = request["payload"]
        return new_event("draft.proposed", request["session_id"], request["request_id"], {
            "draft_id": payload["draft_id"], "draft_version": payload["draft_version"],
            "original_text_sha256": payload["original_text_sha256"], "status": "failed",
            "translated_text": None, "target": None, "evidence_message_ids": [],
            "context_version": None, "error": {"code": code, "message": message},
        })

    def poll(self, now: float | None = None) -> None:
        if self._closed:
            return
        completed = []
        while True:
            try:
                completed.append(self._completed.get_nowait())
            except Empty:
                break
        completed_ids = {id(job) for job in completed}
        self._jobs = [job for job in self._jobs if id(job) not in completed_ids]
        for job in completed:
            if self._closed:
                break
            try:
                events = job.future.result()
            except Exception as exc:
                if job.callback is not None:
                    job.callback(self._failure(job.event, exc))
                else:
                    code = exc.code if isinstance(exc, TransportError) else "http_internal_error"
                    self.notify(f"HTTP result publication failed: {code}")
            else:
                if job.callback is not None:
                    for event in events:
                        job.callback(event)
                else:
                    self.notify("HTTP result delivered")

    def close(self, *, wait: bool = False) -> None:
        self._closed = True
        self._jobs.clear()
        self._executor.shutdown(wait=wait, cancel_futures=True)
