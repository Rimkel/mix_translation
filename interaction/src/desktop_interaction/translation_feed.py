"""Read-only, bounded HTTP chat feed. Delivery always happens on the UI caller."""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import json
import math
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import ProxyHandler, Request, build_opener

from .http_backend import TransportError, _NoRedirect, _json_object, _reject_constant
from .protocol import ProtocolError, validate_event


class TranslationFeedClient:
    """Poll /translations separately from draft POSTs, with one GET in flight.

    A 409 explicitly reports loss/restart and replays retained messages. An
    invalid batch never partly displays or advances the cursor. This client has
    no draft/input methods and only accepts chat.translated events.
    """

    def __init__(self, url, session_id, callback, *, timeout=5.0, interval=.5,
                 bearer_token=None, notify=lambda message: None,
                 clock=time.monotonic):
        try:
            parts = urlsplit(url)
            parts.port
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid translations URL") from exc
        if (parts.scheme not in ("http", "https") or not parts.hostname or
                parts.username is not None or parts.password is not None or parts.fragment or
                any(c.isspace() for c in url)):
            raise ValueError("Translations URL must be explicit HTTP(S) without credentials or fragment")
        if not isinstance(session_id, str) or not session_id or not callable(callback):
            raise ValueError("A session and event callback are required")
        if not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Feed timeout must be within (0, 60] seconds")
        if not math.isfinite(interval) or not .05 <= interval <= 60:
            raise ValueError("Feed interval must be within [0.05, 60] seconds")
        if bearer_token is not None and (not isinstance(bearer_token, str) or not bearer_token or
                any(ord(c) < 33 or ord(c) > 126 for c in bearer_token)):
            raise ValueError("Bearer token must contain printable ASCII without whitespace")
        if bearer_token and parts.scheme != "https" and parts.hostname.lower() not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("A bearer token requires HTTPS except on loopback")
        if any(k in ("session_id", "after", "instance_id") for k, _ in parse_qsl(parts.query)):
            raise ValueError("Feed cursor and session are configured by the client, not the URL")
        self.url, self.session_id, self.callback = url, session_id, callback
        self.timeout, self.interval, self.token = timeout, interval, bearer_token
        self.notify, self.clock = notify, clock
        self.cursor, self.instance_id = 0, None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="translation-feed")
        self._future = None
        self._closed = False
        self._next_poll = 0.0
        self._seen = OrderedDict()
        self._last_error = None

    def _get(self, cursor, instance_id):
        parts = urlsplit(self.url)
        query = parse_qsl(parts.query) + [("session_id", self.session_id), ("after", str(cursor))]
        if instance_id is not None:
            query.append(("instance_id", instance_id))
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
        headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        started = time.monotonic()
        try:
            try:
                response = opener.open(Request(url, headers=headers), timeout=self.timeout)
            except HTTPError as exc:
                if exc.code != 409:
                    exc.close()
                    raise TransportError("http_status", f"Translation feed returned HTTP {exc.code}") from None
                response = exc
            with response:
                status = response.status
                if status not in (200, 409):
                    raise TransportError("http_status", "Translation feed returned an unexpected HTTP status")
                if (response.headers.get_content_type() != "application/json" or
                    response.headers.get_content_charset("utf-8").lower() not in ("utf-8", "utf8") or
                    response.headers.get("Content-Encoding", "identity").lower() not in ("", "identity")):
                    raise TransportError("feed_invalid_response", "Translation feed must return uncompressed UTF-8 JSON")
                chunks, size = [], 0
                while True:
                    if time.monotonic() - started >= self.timeout:
                        raise TransportError("http_timeout", "Translation feed timed out")
                    chunk = response.read1(min(65536, 1048576 - size + 1))
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > 1048576:
                        raise TransportError("feed_too_large", "Translation feed exceeds 1 MiB")
                    chunks.append(chunk)
                raw = b"".join(chunks)
                length = response.headers.get("Content-Length")
                if length is not None and int(length) != size:
                    raise ProtocolError("Incomplete feed response")
                if not raw or raw.startswith(b"\xef\xbb\xbf"):
                    raise ProtocolError("Empty feed or BOM")
                data = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object, parse_constant=_reject_constant)
                if not isinstance(data, dict) or not isinstance(data.get("instance_id"), str) or not data["instance_id"]:
                    raise ProtocolError("Missing server instance")
                if status == 409:
                    code = data.get("error", {}).get("code")
                    if code not in ("cursor_expired", "instance_changed") or data.get("reset_cursor") != 0:
                        raise ProtocolError("Unknown feed reset")
                    return "reset", data
                if type(data.get("cursor")) is not int or data["cursor"] < 0 or not isinstance(data.get("events"), list):
                    raise ProtocolError("Invalid cursor or event list")
                if instance_id is not None and data["instance_id"] != instance_id:
                    raise ProtocolError("Server instance changed without an explicit reset")
                if data["cursor"] < cursor or len(data["events"]) > 10000:
                    raise ProtocolError("Cursor regression or excessive event list")
                for event in data["events"]:
                    validate_event(event)
                    if event["type"] != "chat.translated" or event["session_id"] != self.session_id:
                        raise ProtocolError("Feed crossed session or display-only event boundary")
                return "events", data
        except TransportError:
            raise
        except (TimeoutError, socket.timeout):
            raise TransportError("http_timeout", "Translation feed timed out") from None
        except URLError:
            raise TransportError("http_network_error", "Translation feed is unavailable") from None
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            raise TransportError("feed_invalid_response", "Translation feed failed response validation") from None

    def poll(self, now=None):
        if self._closed:
            return
        now = self.clock() if now is None else now
        if self._future is not None and self._future.done():
            completed, self._future = self._future, None
            self._next_poll = now + self.interval
            try:
                kind, data = completed.result()
            except Exception as exc:
                code = exc.code if isinstance(exc, TransportError) else "feed_internal_error"
                if code != self._last_error:
                    self.notify("公屏通信暂不可用：" + code + "；将自动重连")
                self._last_error = code
            else:
                if self._last_error is not None:
                    self.notify("公屏通信已恢复")
                    self._last_error = None
                if kind == "reset":
                    changed = data["error"]["code"] == "instance_changed"
                    self.notify("公屏服务已重启；重新加载保留消息" if changed else
                                "公屏游标已过期；部分旧消息可能缺失，将重新加载保留消息")
                    if changed:
                        self._seen.clear()
                    self.cursor, self.instance_id = 0, None
                else:
                    for event in data["events"]:
                        if event["event_id"] not in self._seen:
                            self.callback(event)
                            self._seen[event["event_id"]] = None
                            if len(self._seen) > 4096:
                                self._seen.popitem(last=False)
                    self.cursor, self.instance_id = data["cursor"], data["instance_id"]
        if self._future is None and now >= self._next_poll:
            self._future = self._executor.submit(self._get, self.cursor, self.instance_id)

    def close(self, *, wait=False):
        self._closed = True
        self._executor.shutdown(wait=wait, cancel_futures=True)
