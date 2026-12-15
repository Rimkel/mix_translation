"""File-free, ordered delivery to the local core's v1 event HTTP endpoint.

The queue contains recognized events, never replaceable capture frames. A
failure stops delivery and retains every unacknowledged event in memory. There
are no automatic retries, journals, model calls, or filesystem operations here.
"""
from __future__ import annotations

from collections import deque
from copy import deepcopy
from dataclasses import dataclass
import errno
import http.client
import io
import json
import math
from numbers import Real
import socket
import select
import ssl
from threading import Condition, Event, Lock, Thread, current_thread
from time import monotonic
from urllib.parse import urlsplit


MAX_EVENT_BYTES = 1024 * 1024


class DeliveryError(RuntimeError):
    """Delivery failed; retry decisions belong to the caller, using the same IDs."""
    def __init__(self, message, *, pending_events=(), delivery_uncertain=False):
        super().__init__(message)
        self.pending_events = tuple(deepcopy(tuple(pending_events)))
        self.delivery_uncertain = bool(delivery_uncertain)


@dataclass(frozen=True)
class HttpDeliveryResult:
    status_code: int
    response_event: dict | None


def _seconds(value, name):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number")
    return float(value)


def _positive_int(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _reject_json_constant(value):
    raise ValueError("non-finite JSON value")


class _InterruptibleReader(io.RawIOBase):
    """Catch short socket polls internally, so BufferedReader keeps its state."""
    def __init__(self, connection_socket, cancelled, deadline):
        super().__init__()
        self.socket, self.cancelled, self.deadline = connection_socket, cancelled, deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        while True:
            if self.cancelled.is_set():
                raise OSError("HTTP sink is closed")
            if monotonic() >= self.deadline:
                raise TimeoutError("HTTP response deadline exceeded")
            try:
                return self.socket.recv_into(buffer)
            except socket.timeout:
                continue


class _InterruptibleSocket:
    """HTTP client adapter; the sink owns/always closes the underlying socket."""
    def __init__(self, connection_socket, cancelled, deadline):
        self.socket, self.cancelled, self.deadline = connection_socket, cancelled, deadline

    def sendall(self, data):
        pending = memoryview(data)
        while pending:
            if self.cancelled.is_set():
                raise OSError("HTTP sink is closed")
            if monotonic() >= self.deadline:
                raise TimeoutError("HTTP send deadline exceeded")
            try:
                sent = self.socket.send(pending)
                if not sent:
                    raise OSError("HTTP connection closed while sending")
                pending = pending[sent:]
            except socket.timeout:
                continue

    def makefile(self, mode):
        if mode != "rb":
            raise ValueError("Only a binary HTTP response reader is supported")
        return io.BufferedReader(_InterruptibleReader(self.socket, self.cancelled, self.deadline))

    def close(self):
        # HTTP/1.0 getresponse() releases its connection before returning a
        # response whose body still needs this socket. The sink owns its life.
        pass


class HttpEventSink:
    """One synchronous POST per event, no proxy environment or redirect handling.

    DNS resolves at construction, before any dispatcher thread or acquisition
    starts. Connect/read are bounded; close() interrupts the active socket,
    including an HTTP/1.0 response body whose connection has been detached.
    """
    def __init__(self, url, timeout=45, max_response_bytes=MAX_EVENT_BYTES):
        self.timeout = _seconds(timeout, "timeout")
        self.max_response_bytes = _positive_int(max_response_bytes, "max_response_bytes")
        if not isinstance(url, str):
            raise ValueError("HTTP event URL must be a string")
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Invalid HTTP event URL") from exc
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment):
            raise ValueError("Use an absolute http(s) event URL without credentials, query or fragment")
        self.url = url
        self.host = parsed.hostname
        self.port = (443 if parsed.scheme == "https" else 80) if port is None else port
        if not 1 <= self.port <= 65535:
            raise ValueError("Invalid HTTP event port")
        self.path = parsed.path or "/"
        try:
            self.path.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ValueError("HTTP path must use ASCII or percent encoding") from exc
        self._tls = ssl.create_default_context() if parsed.scheme == "https" else None
        # Resolving here prevents uncancellable OS DNS from holding a delivery
        # worker after close(). The production endpoint is normally loopback.
        try:
            self._addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError("Cannot resolve the event service host") from exc
        self._state = Lock()
        self._serial = Lock()
        self._cancelled = Event()
        self._closed = False
        self._socket = self._connection = self._response = None

    def _set_socket(self, connection_socket):
        with self._state:
            if self._closed:
                connection_socket.close()
                raise OSError("HTTP sink is closed")
            self._socket = connection_socket

    def _connect(self, deadline):
        last_error = None
        for family, kind, protocol, _, address in self._addresses:
            connection_socket = socket.socket(family, kind, protocol)
            try:
                self._set_socket(connection_socket)
                connection_socket.setblocking(False)
                code = connection_socket.connect_ex(address)
                allowed = {0, errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, 10035, 10036, 10037}
                if code not in allowed:
                    raise OSError(code, "HTTP connection failed")
                while code:
                    if self._cancelled.is_set():
                        raise OSError("HTTP sink is closed")
                    remaining = deadline-monotonic()
                    if remaining <= 0:
                        raise TimeoutError("HTTP connect deadline exceeded")
                    _, ready, failed = select.select([], [connection_socket], [connection_socket], min(.05, remaining))
                    if ready or failed:
                        code = connection_socket.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                        if code:
                            raise OSError(code, "HTTP connection failed")
                connection_socket.settimeout(min(.05, self.timeout))
                if self._tls is not None:
                    connection_socket = self._tls.wrap_socket(
                        connection_socket, server_hostname=self.host, do_handshake_on_connect=False)
                    self._set_socket(connection_socket)
                    while True:
                        if self._cancelled.is_set():
                            raise OSError("HTTP sink is closed")
                        if monotonic() >= deadline:
                            raise TimeoutError("HTTPS handshake deadline exceeded")
                        try:
                            connection_socket.do_handshake()
                            break
                        except socket.timeout:
                            continue
                return connection_socket
            except OSError as exc:
                connection_socket.close()
                last_error = exc
                with self._state:
                    if self._closed:
                        raise
                if monotonic() >= deadline:
                    break
        raise OSError("Cannot connect to the event service") from last_error

    def __call__(self, event):
        try:
            event = deepcopy(event)
            if (not isinstance(event, dict) or event.get("schema_version") != "1.0"
                    or event.get("type") != "chat.observed"
                    or not isinstance(event.get("event_id"), str) or not event["event_id"].strip()
                    or not isinstance(event.get("session_id"), str) or not event["session_id"].strip()
                    or event.get("request_id", object()) is not None
                    or not isinstance(event.get("payload"), dict)):
                raise ValueError("Expected a v1 chat.observed event")
            body = json.dumps(event, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
            if len(body) > MAX_EVENT_BYTES:
                raise ValueError("Event exceeds the core's 1 MiB request limit")
        except (TypeError, ValueError, UnicodeError) as exc:
            raise DeliveryError(f"Invalid event for HTTP delivery: {type(exc).__name__}",
                                pending_events=(event,), delivery_uncertain=False) from exc
        with self._serial:
            with self._state:
                if self._closed:
                    raise DeliveryError("HTTP sink is closed", pending_events=(event,))
            connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
            response, attempted = None, False
            connection_socket = None
            try:
                deadline = monotonic()+self.timeout
                connection_socket = self._connect(deadline)
                connection.sock = _InterruptibleSocket(connection_socket, self._cancelled, deadline)
                with self._state:
                    if self._closed:
                        raise OSError("HTTP sink is closed")
                    self._connection = connection
                attempted = True
                connection.request("POST", self.path, body=body,
                                   headers={"Content-Type": "application/json; charset=utf-8",
                                            "Content-Length": str(len(body)), "Accept": "application/json"})
                response = connection.getresponse()
                with self._state:
                    self._response = response
                if response.status not in (200, 204):
                    raise DeliveryError(f"Event service returned HTTP {response.status}; automatic retry is disabled",
                                        pending_events=(event,), delivery_uncertain=True)
                length = response.getheader("Content-Length")
                if length is not None and (not length.isdecimal() or int(length) > self.max_response_bytes):
                    raise ValueError("Invalid or oversized service response")
                if response.status == 204:
                    if length is not None and int(length) != 0:
                        raise ValueError("HTTP 204 must not contain a body")
                    return HttpDeliveryResult(204, None)
                content = response.read(self.max_response_bytes+1)
                if len(content) > self.max_response_bytes:
                    raise ValueError("Service response exceeds size limit")
                if length is not None and len(content) != int(length):
                    raise ValueError("Service response ended before Content-Length")
                if content.startswith(b"\xef\xbb\xbf"):
                    raise ValueError("Service JSON must not contain a UTF-8 BOM")
                decoded = json.loads(content.decode("utf-8"), parse_constant=_reject_json_constant)
                if not isinstance(decoded, dict):
                    raise ValueError("Service JSON must be an object")
                return HttpDeliveryResult(200, decoded)
            except DeliveryError:
                raise
            except Exception as exc:
                raise DeliveryError(f"HTTP event delivery failed ({type(exc).__name__}); automatic retry is disabled",
                                    pending_events=(event,), delivery_uncertain=attempted) from exc
            finally:
                if response is not None:
                    response.close()
                connection.close()
                if connection_socket is not None:
                    connection_socket.close()
                with self._state:
                    self._connection = self._response = self._socket = None

    def close(self):
        with self._state:
            self._closed = True
            self._cancelled.set()
            connection_socket, connection = self._socket, self._connection
        if connection_socket is not None:
            try:
                connection_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection_socket.close()
        if connection is not None:
            connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class OrderedEventDispatcher:
    """A bounded FIFO of unacknowledged events, including the in-flight item.

    publish/call accepts an owned copy into memory; it does not mean the core
    has acknowledged it yet. flush/close wait for acknowledgements. A callback
    must finish promptly; Python cannot forcibly stop arbitrary user code.
    Custom sinks must make close() interrupt their pending operation.
    """
    def __init__(self, sink, max_pending=32, on_response=None, drain_timeout=30):
        if not callable(sink) or not callable(getattr(sink, "close", None)):
            raise ValueError("sink must be callable and implement close()")
        if on_response is not None and not callable(on_response):
            raise ValueError("on_response must be callable or null")
        self.sink = sink
        self.max_pending = _positive_int(max_pending, "max_pending")
        self.drain_timeout = _seconds(drain_timeout, "drain_timeout")
        self.on_response = on_response
        self._condition = Condition()
        self._queue = deque()
        self._accepting = True
        self._stopping = self._closed = self._active = False
        self._error = None
        self._counters = dict(enqueued=0, acknowledged=0, responses=0, failures=0, pending_peak=0)
        self._worker = Thread(target=self._deliver, name="chat-capture-event-delivery", daemon=False)
        self._worker.start()

    @property
    def pending_events(self):
        with self._condition:
            return tuple(deepcopy(tuple(self._queue)))

    @property
    def worker_alive(self):
        return self._worker.is_alive()

    @property
    def stats(self):
        with self._condition:
            return {**self._counters, "pending": len(self._queue), "worker_alive": self.worker_alive,
                    "closed": self._closed, "failed": self._error is not None}

    def _failure(self, message=None, uncertain=None):
        previous = self._error
        return DeliveryError(message or (str(previous) if previous else "Event dispatcher is closed"),
                             pending_events=tuple(self._queue),
                             delivery_uncertain=(getattr(previous, "delivery_uncertain", False)
                                                 if uncertain is None else uncertain))

    def __call__(self, event):
        if not isinstance(event, dict):
            raise ValueError("event must be a dictionary")
        owned = deepcopy(event)
        with self._condition:
            while len(self._queue) >= self.max_pending and self._accepting and self._error is None:
                self._condition.wait(0.05)
            if self._error is not None:
                # The rejected event has NOT been accepted; the caller still
                # owns it. pending_events contains only earlier accepted work.
                raise self._failure()
            if not self._accepting:
                raise self._failure("Event dispatcher no longer accepts events")
            self._queue.append(owned)
            self._counters["enqueued"] += 1
            self._counters["pending_peak"] = max(self._counters["pending_peak"], len(self._queue))
            self._condition.notify_all()

    publish = __call__

    def _deliver(self):
        try:
            while True:
                with self._condition:
                    while not self._queue and not self._stopping:
                        self._condition.wait()
                    if self._stopping:
                        return
                    event = self._queue[0]
                    self._active = True
                try:
                    result = self.sink(deepcopy(event))
                except BaseException as exc:
                    with self._condition:
                        if self._error is None:
                            self._error = DeliveryError(
                                f"Event delivery stopped ({type(exc).__name__})",
                                pending_events=tuple(self._queue),
                                delivery_uncertain=getattr(exc, "delivery_uncertain", True))
                            self._counters["failures"] += 1
                        self._accepting = False
                        self._active = False
                        self._condition.notify_all()
                    return
                with self._condition:
                    self._queue.popleft()
                    self._counters["acknowledged"] += 1
                    self._condition.notify_all()
                try:
                    if self.on_response is not None:
                        self.on_response(result)
                        with self._condition:
                            self._counters["responses"] += 1
                except BaseException as exc:
                    with self._condition:
                        if self._error is None:
                            self._error = DeliveryError(
                                f"Response callback failed after HTTP acknowledgement ({type(exc).__name__})",
                                pending_events=tuple(self._queue), delivery_uncertain=False)
                            self._counters["failures"] += 1
                        self._accepting = False
                    return
                finally:
                    with self._condition:
                        self._active = False
                        self._condition.notify_all()
        finally:
            with self._condition:
                self._active = False
                self._condition.notify_all()

    def flush(self, timeout=None):
        duration = self.drain_timeout if timeout is None else _seconds(timeout, "timeout")
        deadline = monotonic()+duration
        with self._condition:
            while self._queue or self._active:
                if self._error is not None:
                    raise self._failure()
                remaining = deadline-monotonic()
                if remaining <= 0:
                    raise self._failure("Timed out waiting for event acknowledgements", uncertain=bool(self._active))
                self._condition.wait(min(remaining, 0.05))
            if self._error is not None:
                raise self._failure()

    def close(self):
        if current_thread() is self._worker:
            raise RuntimeError("A response callback must not close its own dispatcher")
        with self._condition:
            if self._closed:
                if self._error is not None:
                    raise self._failure()
                return
            self._accepting = False
            self._condition.notify_all()
        failure = None
        try:
            self.flush()
        except DeliveryError as exc:
            failure = exc
        finally:
            with self._condition:
                self._stopping = True
                if failure is not None and self._error is None:
                    self._error = failure
                    self._counters["failures"] += 1
                self._condition.notify_all()
            try:
                self.sink.close()
            finally:
                self._worker.join(timeout=2)
                with self._condition:
                    self._closed = True
        if self.worker_alive:
            raise self._failure("Delivery worker did not stop; custom sink/callback must support bounded close", uncertain=True)
        with self._condition:
            if self._error is not None:
                raise self._failure()

    def __enter__(self):
        return self

    def __exit__(self, exc_type=None, exc_value=None, traceback=None):
        try:
            self.close()
        except DeliveryError as closing:
            if exc_value is None:
                raise
            # The producer may have recognized the rest of a frame after the
            # dispatcher stopped accepting work. Those events never entered
            # our queue; closing must not mask the producer's pending payloads.
            pending, seen = [], set()
            for index, item in enumerate((*closing.pending_events,
                                          *getattr(exc_value, "pending_events", ()))):
                session = item.get("session_id") if isinstance(item, dict) else None
                event_id = item.get("event_id") if isinstance(item, dict) else None
                key = (session, event_id) if isinstance(session, str) and isinstance(event_id, str) else (index,)
                if key not in seen:
                    pending.append(item)
                    seen.add(key)
            uncertain = closing.delivery_uncertain
            previous, visited = exc_value, set()
            while previous is not None and id(previous) not in visited:
                visited.add(id(previous))
                uncertain = uncertain or getattr(previous, "delivery_uncertain", False)
                previous = getattr(previous, "__cause__", None) or getattr(previous, "cause", None)
            raise DeliveryError("Delivery stopped; queued and producer-unsubmitted events remain pending",
                                pending_events=pending, delivery_uncertain=uncertain) from exc_value
