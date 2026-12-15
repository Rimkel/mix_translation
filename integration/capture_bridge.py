"""Ordered capture JSONL -> Java HTTP bridge with optional replay journals."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
from queue import Empty, Full, Queue
import re
import signal
import subprocess
import sys
from threading import Event, Lock, Thread
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


MAX_BYTES = 1024 * 1024
MAX_BATCH_SIZE = 3
_BATCH_PREFIX = b'{"events":['
_BATCH_SUFFIX = b']}'
_BATCH_WAIT = .012


def capture_environment():
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env.pop("DEEPSEEK_API_KEY", None)
    env.pop("MIX_SELF_AUTHORS", None)
    return env


def _normalized(text):
    return unicodedata.normalize("NFKC", text).strip()


def _own_observation(event, names):
    """Filter configured OCR display names before transfer. Never match a body substring."""
    payload = event["payload"]
    if payload["source"] != "ocr" or not names:
        return False
    author = _normalized(payload.get("author_hint") or "")
    if not author:
        match = re.match(r"([^\r\n:]{1,64}?)\s*:(?![:/])\s*\S", _normalized(payload["raw_text"]))
        if not match:
            return False
        author = match[1].strip()
    return author in names


class CaptureControl:
    """One-shot private child channel. Re-selection keeps the tracker's state on cancel."""

    def __init__(self, region):
        self.region = region
        self.stop = Event()
        self._paused = Event()
        self.status = "starting"
        self._child = None
        self._lock = Lock()

    def attach(self, child):
        with self._lock:
            if self.stop.is_set():
                child.terminate()
                return
            self._child = child
            child.stdin.write(json.dumps(self.region, ensure_ascii=True).encode("ascii") + b"\n")
            if self._paused.is_set():
                child.stdin.write(b"P")
            child.stdin.flush()

    def monitor(self, stream):
        # Drop library diagnostics, OCR and arbitrary exception text. Only
        # state transitions from this owned process cross into the tray.
        for line in iter(lambda: stream.readline(4096), b""):
            if line.strip() in (b"MIX_CAPTURE:capturing", b"MIX_CAPTURE:blocked", b"MIX_CAPTURE:paused"):
                self.status = line.strip().split(b":")[1].decode("ascii")
        self.status = "stopped"

    def pause(self, paused):
        with self._lock:
            if self.stop.is_set() or self._paused.is_set() == paused:
                return
            if paused:
                self._paused.set()
            else:
                self._paused.clear()
            if self._child:
                try:
                    self._child.stdin.write(b"P" if paused else b"R")
                    self._child.stdin.flush()
                except (OSError, ValueError):
                    self.status = "stopped"

    def wait_to_post(self):
        while self._paused.is_set() and not self.stop.wait(.05):
            pass

    def close(self):
        self.stop.set()
        with self._lock:
            child, self._child = self._child, None
            if child is not None and child.poll() is None:
                try:
                    child.stdin.close()  # Also notifies the interpreter behind a venv launcher.
                except OSError:
                    pass
                # Product mode has no file journals to drain. Stop grabbing
                # even if the bridge owner is waiting on an in-flight POST.
                try:
                    child.terminate()
                except OSError:
                    pass


class BridgeError(RuntimeError):
    """Stable, sanitized diagnostics; never includes chat or HTTP response text."""

    def __init__(self, code: str, counts: dict | None = None):
        super().__init__(code)
        self.code = code
        self.counts = counts or {}


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise BridgeError("duplicate_json_key")
        result[key] = value
    return result


def _constant(_):
    raise BridgeError("invalid_json_number")


def _decode(raw: bytes, limit=MAX_BYTES) -> dict:
    if len(raw) > limit:
        raise BridgeError("event_too_large")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise BridgeError("utf8_bom_not_allowed")
    try:
        value = json.loads(raw.decode("utf-8", errors="strict"),
                           object_pairs_hook=_pairs, parse_constant=_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise BridgeError("invalid_utf8_json") from None
    if not isinstance(value, dict):
        raise BridgeError("event_must_be_object")
    return value


def _nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def _timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.tzinfo is not None and parsed.utcoffset() is not None
    except (AttributeError, TypeError, ValueError):
        return False


def _envelope(event, session_id, kind):
    if (event.get("schema_version") != "1.0" or event.get("type") != kind
            or event.get("session_id") != session_id
            or not _nonblank(event.get("event_id"))
            or "request_id" not in event or event["request_id"] is not None
            or not _timestamp(event.get("created_at"))
            or not isinstance(event.get("payload"), dict)):
        raise BridgeError("invalid_event_envelope")


def _observed(event, session_id):
    _envelope(event, session_id, "chat.observed")
    p = event["payload"]
    required = {"message_id", "revision", "raw_text", "author_hint", "channel_hint",
                "source", "captured_at", "ocr_confidence"}
    if (not required.issubset(p) or not _nonblank(p.get("message_id"))
            or type(p.get("revision")) is not int or p["revision"] < 1
            or not isinstance(p.get("raw_text"), str)
            or p.get("source") not in ("ocr", "fixture")
            or not _timestamp(p.get("captured_at"))
            or any(p.get(key) is not None and not isinstance(p[key], str)
                   for key in ("author_hint", "channel_hint"))):
        raise BridgeError("invalid_observation")
    score = p["ocr_confidence"]
    if score is not None and (type(score) not in (int, float)
                              or not 0 <= score <= 1 or not math.isfinite(score)):
        raise BridgeError("invalid_observation_confidence")


def _translated(event, observed):
    _envelope(event, observed["session_id"], "chat.translated")
    p, source = event["payload"], observed["payload"]
    if (p.get("source_message_id") != source["message_id"]
            or type(p.get("source_revision")) is not int
            or p["source_revision"] != source["revision"]
            or not _nonblank(p.get("target_language"))
            or not _nonblank(p.get("detected_source_language"))
            or "translated_text" not in p):
        raise BridgeError("translation_correlation_mismatch")
    if p.get("status") == "ready" and _nonblank(p.get("translated_text")):
        return
    if p.get("status") == "failed" and p.get("translated_text") is None:
        error = p.get("error")
        if isinstance(error, dict) and _nonblank(error.get("code")) and _nonblank(error.get("message")):
            return
    raise BridgeError("invalid_translation_status")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fp.close()
        raise BridgeError("http_redirect_blocked")


@dataclass(frozen=True, slots=True)
class _Queued:
    raw: bytes
    event: dict
    started: float | None
    journaled: float | None


def _collect_batch(first, queue, completed, batch_size):
    """Take a FIFO prefix under one deadline. Carry overflow before the next dequeue."""
    items = [first]
    if batch_size == 1:
        return items, None
    deadline = time.monotonic() + _BATCH_WAIT
    size = len(_BATCH_PREFIX) + len(first.raw) + len(_BATCH_SUFFIX)
    while len(items) < batch_size and size < MAX_BYTES:
        wait = 0 if completed.is_set() else max(0, deadline - time.monotonic())
        try:
            item = queue.get(timeout=wait)
        except Empty:
            break
        size += 1 + len(item.raw)  # comma, then the original validated JSON bytes
        if size > MAX_BYTES:
            return items, item
        items.append(item)
    return items, None


def _batch_results(raw: bytes, count: int) -> list[dict | None]:
    reply = _decode(raw, count * MAX_BYTES + 64)
    results = reply.get("results")
    if set(reply) != {"results"} or not isinstance(results, list) or len(results) != count:
        raise BridgeError("invalid_batch_response")
    if len(raw) > MAX_BYTES:
        # The single array wrapper has been validated. Measure original JSON
        # spans only for large responses: re-encoding may shrink escaped text.
        text = raw.decode("utf-8")
        cursor = text.index("[") + 1
        decoder = json.JSONDecoder()
        for _ in range(count):
            while text[cursor] in " \t\r\n,":
                cursor += 1
            end = decoder.raw_decode(text, cursor)[1]
            if len(text[cursor:end].encode("utf-8")) > MAX_BYTES:
                raise BridgeError("http_response_too_large")
            cursor = end
    return results


class EventPoster:
    """One request at a time; an uncertain delivery is never silently retried."""

    def __init__(self, backend_url: str, timeout: float = 40):
        try:
            parsed = urlsplit(backend_url)
            valid = (parsed.scheme in ("http", "https") and parsed.hostname
                     and not parsed.username and not parsed.password and not parsed.fragment)
            _ = parsed.port
        except ValueError:
            valid = False
        if not valid:
            raise BridgeError("invalid_backend_url")
        if not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise BridgeError("invalid_http_timeout")
        self.url, self.timeout = backend_url, float(timeout)
        self.batch_url = None
        if (parsed.hostname in ("127.0.0.1", "localhost", "::1") and parsed.path == "/events"
                and not parsed.query):
            self.batch_url = parsed._replace(path="/events/batch").geturl()
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def post(self, raw: bytes, event: dict) -> dict | None:
        data = self._request(self.url, raw, MAX_BYTES, allow_empty=True)
        if data is None:
            return None
        result = _decode(data)
        _translated(result, event)
        return result

    def post_batch(self, items: list[_Queued]) -> list[dict | None]:
        if len(items) == 1:
            return [self.post(items[0].raw, items[0].event)]
        if not self.batch_url or not 2 <= len(items) <= MAX_BATCH_SIZE:
            raise BridgeError("invalid_batch_request")
        body = _BATCH_PREFIX + b','.join(item.raw for item in items) + _BATCH_SUFFIX
        if len(body) > MAX_BYTES:
            raise BridgeError("event_too_large")
        data = self._request(self.batch_url, body, len(items) * MAX_BYTES + 64, allow_empty=False)
        results = _batch_results(data, len(items))
        # Validate every position before acknowledging or journaling any result.
        for result, item in zip(results, items):
            if result is None:
                continue
            if not isinstance(result, dict):
                raise BridgeError("invalid_batch_response")
            _translated(result, item.event)
        return results

    def _request(self, url, raw, limit, *, allow_empty):
        request = Request(url, data=raw, method="POST", headers={
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json", "Accept-Encoding": "identity",
        })
        started = time.monotonic()
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                if response.status == 204 and allow_empty:
                    return None
                if response.status != 200:
                    raise BridgeError("unexpected_http_status")
                if (response.headers.get_content_type() != "application/json"
                        or response.headers.get_content_charset("utf-8").lower() not in ("utf-8", "utf8")
                        or response.headers.get("Content-Encoding", "identity").lower() not in ("identity", "")):
                    raise BridgeError("invalid_http_content_type")
                length = response.headers.get("Content-Length")
                try:
                    length = int(length) if length is not None else None
                except ValueError:
                    raise BridgeError("invalid_http_length") from None
                if length is not None and not 0 <= length <= limit:
                    raise BridgeError("http_response_too_large")
                chunks, size = [], 0
                while True:
                    if time.monotonic() - started >= self.timeout:
                        raise BridgeError("http_timeout")
                    chunk = response.read1(min(65536, limit - size + 1))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > limit:
                        raise BridgeError("http_response_too_large")
                if length is not None and size != length:
                    raise BridgeError("incomplete_http_response")
                return b"".join(chunks)
        except BridgeError:
            raise
        except HTTPError as exc:
            code = "http_redirect_blocked" if 300 <= exc.code < 400 else "http_status_" + str(exc.code)
            exc.close()
            raise BridgeError(code) from None
        except (TimeoutError, URLError, OSError, ValueError, HTTPException):
            raise BridgeError("http_connection_failed_or_timed_out") from None


def _append_file(stack, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size:
        with path.open("rb") as existing:
            if existing.read(3) == b"\xef\xbb\xbf":
                raise BridgeError("journal_has_bom")
            existing.seek(-1, os.SEEK_END)
            if existing.read(1) != b"\n":
                raise BridgeError("journal_has_incomplete_final_line")
    return stack.enter_context(path.open("ab"))


def _write_durable(stream, raw):
    stream.write(raw if raw.endswith(b"\n") else raw + b"\n")
    stream.flush()
    os.fsync(stream.fileno())


class _TimingLog:
    """Best-effort numeric diagnostics, independent of the durable event journals."""
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open("xb")  # Never mix unrelated runs or append to a user's file.

    def close(self):
        try:
            self.file.close()
        except OSError:
            print("Bridge timing log could not be closed cleanly", file=sys.stderr)

    def write(self, started, journaled, posting, received, queue_depth, batch_size=1):
        if self.file.closed:
            return
        values = {"journal_ms": round((journaled - started) * 1000, 3),
                  "queue_wait_ms": round((posting - journaled) * 1000, 3),
                  "post_ms": round((received - posting) * 1000, 3),
                  "queue_depth_after_get": queue_depth}
        if batch_size > 1:
            values["batch_size"] = batch_size
        try:
            self.file.write((json.dumps(values, separators=(",", ":")) + "\n").encode("ascii"))
            self.file.flush()  # A diagnostic failure cannot invalidate an acknowledged POST.
        except OSError:
            self.close()
            print("Bridge timing log disabled after a write failure", file=sys.stderr)


# A private wrapper converts targeted Windows CTRL_BREAK into the SIGINT handler
# installed by capture's GracefulStop. It also works when the launcher is a
# background thread (Python signal handlers belong to the child main thread).
_CHILD_WRAPPER = """import runpy, signal, sys
if hasattr(signal, 'SIGBREAK'):
    signal.signal(signal.SIGBREAK, lambda signum, frame: signal.raise_signal(signal.SIGINT))
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""


def run_bridge(*, backend_url: str, session_id: str, journal=None,
               input_path=None, capture_python=None, capture_args=None,
               timeout: float = 40.0, response_journal=None, timing_path=None,
               stop_event: Event | None = None, batch_size: int = 1,
               control: CaptureControl | None = None, self_authors="") -> dict[str, int]:
    """Forward observations. A non-null journal enables durable developer replay.

    Without a journal no observation or response is persisted. In this mode
    pending counts unacknowledged non-self observations, not replayable lines.

    ``capture_args`` begins with a Python script path (normally capture/run.py).
    A bounded reader queue decouples pipe draining from HTTP; beyond 32 queued
    events it applies backpressure. On stop, the child finishes its current OCR,
    and remaining valid stdout events are journaled but not submitted. Replaying
    this journal with the same session and event IDs is the explicit recovery
    mechanism. Backend restart may lose its in-memory idempotence state.
    Optional loopback batching coalesces at most three events for 12 ms total.
    One event always uses the original endpoint. Optional timing_path must be
    a new file. Each acknowledged event (including 204) records its queue wait
    through coalescing, approximate depth and shared batch POST duration.
    """
    counts = {"journaled": 0, "posted": 0, "translated": 0, "duplicates": 0, "pending": 0}
    private = journal is None
    if private:
        counts.update(observed=0, skipped_self=0, failed=0)
        if response_journal is not None:
            raise BridgeError("response_journal_requires_journal", counts)
    if control is not None:
        if not private or capture_python is None or stop_event is not None:
            raise BridgeError("invalid_managed_transport", counts)
        stop_event = control.stop
    names = {_normalized(name) for name in self_authors.split(",") if name.strip()}
    if names and not private:
        raise BridgeError("self_filter_requires_private_mode", counts)
    if not _nonblank(session_id):
        raise BridgeError("invalid_session_id", counts)
    if type(batch_size) is not int or not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise BridgeError("invalid_batch_size", counts)
    if (input_path is None) == (capture_python is None):
        raise BridgeError("choose_one_input_mode", counts)
    if capture_python is not None and (not capture_args or str(capture_args[0]).startswith("-")):
        raise BridgeError("capture_args_require_script", counts)
    paths = [] if private else [Path(journal).resolve()]
    if response_journal is not None:
        paths.append(Path(response_journal).resolve())
    if input_path is not None:
        paths.append(Path(input_path).resolve())
    if timing_path is not None:
        paths.append(Path(timing_path).resolve())
    aliased = any(first.exists() and second.exists() and os.path.samefile(first, second)
                  for index, first in enumerate(paths) for second in paths[index + 1:])
    if len(set(paths)) != len(paths) or aliased:
        raise BridgeError("input_and_journals_must_differ", counts)
    if timing_path is not None and Path(timing_path).exists():
        raise BridgeError("timing_file_already_exists", counts)
    poster = EventPoster(backend_url, timeout)
    if batch_size > 1 and not poster.batch_url:
        raise BridgeError("batch_requires_local_events_url", counts)
    stop_event = stop_event or Event()
    if stop_event.is_set():
        return counts
    abort = Event()
    completed = Event()
    queue = Queue(maxsize=32)
    errors = []
    child = None
    reader = None
    monitor = None
    signal_lock = Lock()
    stop_sent = False

    def summary():
        total = counts["observed"] - counts["skipped_self"] if private else counts["journaled"]
        counts["pending"] = total - counts["posted"]
        return dict(counts)

    def stopping():
        return stop_event.is_set() or abort.is_set()

    def request_child_stop():
        nonlocal stop_sent
        with signal_lock:
            if child is None or child.poll() is not None or stop_sent:
                return
            stop_sent = True
            if control:
                control.close()
                return
            try:
                child.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
            except (OSError, ValueError):
                # Cleanup has a bounded fallback for environments without a
                # console; this is reported rather than called a graceful stop.
                pass

    def watch_stop():
        while not completed.wait(.05):
            if stopping():
                request_child_stop()
                return

    try:
        with ExitStack() as stack:
            observed_log = None if private else _append_file(stack, journal)
            translated_log = _append_file(stack, response_journal) if response_journal is not None else None
            timings = _TimingLog(timing_path) if timing_path is not None else None
            if timings is not None:
                stack.callback(timings.close)
            if input_path is not None:
                source = stack.enter_context(Path(input_path).open("rb"))
            else:
                flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
                if control and os.name == "nt":
                    flags = subprocess.CREATE_NO_WINDOW
                isolation = ["-I", "-B"] if control else []
                child = subprocess.Popen([str(capture_python), *isolation, "-u", "-c", _CHILD_WRAPPER,
                                          *map(str, capture_args)], stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE if control else subprocess.DEVNULL if private else None,
                                         stdin=subprocess.PIPE if control else subprocess.DEVNULL,
                                         creationflags=flags, env=capture_environment())
                source = child.stdout
                if control:
                    stack.enter_context(child)
                    status = Thread(target=control.monitor, args=(child.stderr,),
                                    name="capture-status", daemon=True)
                    status.start()
                    stack.callback(status.join, 1)
                    stack.callback(control.close)
                    control.attach(child)

            def read_events():
                try:
                    while True:
                        if (child is None or private) and stopping():
                            break
                        raw = source.readline(MAX_BYTES + 3)
                        if not raw or (private and stopping()):
                            break
                        content = raw[:-1] if raw.endswith(b"\n") else raw
                        if content.endswith(b"\r"):
                            content = content[:-1]
                        event = _decode(content)
                        _observed(event, session_id)
                        started = time.monotonic() if timings is not None else None
                        if private:
                            counts["observed"] += 1
                            if _own_observation(event, names):
                                counts["skipped_self"] += 1
                                continue
                        else:
                            _write_durable(observed_log, raw)
                            counts["journaled"] += 1
                        journaled = time.monotonic() if timings is not None else None
                        while not stopping():
                            try:
                                queue.put(_Queued(content, event, started, journaled), timeout=.05)
                                break
                            except Full:
                                pass
                except BridgeError as exc:
                    errors.append(exc)
                except (OSError, ValueError):
                    errors.append(BridgeError("capture_input_or_journal_failed"))
                finally:
                    completed.set()

            reader = Thread(target=read_events, name="capture-bridge-reader", daemon=True)
            reader.start()
            if child is not None:
                monitor = Thread(target=watch_stop, name="capture-bridge-stop", daemon=True)
                monitor.start()
            try:
                carry = None
                while not stopping():
                    try:
                        first = carry if carry is not None else queue.get(timeout=.05)
                    except Empty:
                        if completed.is_set() and queue.empty():
                            break
                        continue
                    items, carry = _collect_batch(first, queue, completed, batch_size)
                    if control:
                        control.wait_to_post()
                    if stopping():
                        break
                    if timings is not None:
                        depth = queue.qsize() + int(carry is not None)
                        posting = time.monotonic()
                    results = poster.post_batch(items)
                    # Materialize the whole response before the first durable
                    # write, even for escaped invalid Unicode in a later item.
                    try:
                        rows = [None if result is None else json.dumps(
                            result, ensure_ascii=False, allow_nan=False, separators=(",", ":")
                        ).encode("utf-8") for result in results]
                    except (ValueError, RecursionError):
                        raise BridgeError("invalid_translation_encoding") from None
                    if timings is not None:
                        received = time.monotonic()
                        for item in items:
                            timings.write(item.started, item.journaled, posting, received, depth, len(items))
                    for row, result in zip(rows, results):
                        if row is not None and translated_log is not None:
                            _write_durable(translated_log, row)
                        counts["posted"] += 1
                        if private and result is not None and result["payload"]["status"] == "failed":
                            counts["failed"] += 1
                        else:
                            counts["duplicates" if row is None else "translated"] += 1
                if errors:
                    raise errors[0]
            finally:
                need_stop = (stop_event.is_set() or not completed.is_set() or bool(errors)
                             or sys.exc_info()[0] is not None)
                abort.set()
                if need_stop:
                    request_child_stop()
                if child is not None:
                    try:
                        returncode = child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait(timeout=5)
                        errors.append(BridgeError("capture_forced_shutdown"))
                        returncode = child.returncode
                    if returncode != 0 and not stop_event.is_set():
                        errors.append(BridgeError("capture_process_failed"))
                reader.join(timeout=5)
                if reader.is_alive():
                    raise BridgeError("capture_reader_did_not_stop")
                if source is not None and child is not None:
                    source.close()
                if monitor is not None:
                    monitor.join(timeout=.2)
            if errors:
                raise errors[0]
    except KeyboardInterrupt:
        raise BridgeError("interrupted", summary()) from None
    except BridgeError as exc:
        exc.counts = summary()
        raise
    except (OSError, ValueError, subprocess.SubprocessError):
        raise BridgeError("bridge_io_failed", summary()) from None
    return summary()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-url", default="http://127.0.0.1:8765/events")
    parser.add_argument("--session-id", default="demo-001")
    parser.add_argument("--journal", type=Path, help="Opt in to local plaintext observation replay")
    parser.add_argument("--response-journal", type=Path)
    parser.add_argument("--timing-path", type=Path, help="New optional numeric bridge timing JSONL")
    parser.add_argument("--timeout", type=float, default=40)
    parser.add_argument("--batch-size", type=int, default=1, choices=range(1, MAX_BATCH_SIZE + 1),
                        help="Allow ordered micro-batches for the local Java /events endpoint")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", dest="input_path", type=Path)
    source.add_argument("--capture-python", type=Path)
    parser.add_argument("--capture-args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        counts = run_bridge(**vars(args))
    except BridgeError as exc:
        print(json.dumps({"bridge": "stopped", "reason": exc.code, **exc.counts}), file=sys.stderr)
        return 130 if exc.code == "interrupted" else 1
    print(json.dumps({"bridge": "complete", **counts}), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
