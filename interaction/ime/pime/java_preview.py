"""Explicit native IME previews. Never touch the document or the TSF thread.

The launcher publishes one local session. Each operation is pinned to its
original instance. F8 requests and displays a preview. Only an F10 edit
session can commit it.
"""
from concurrent.futures import Future
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
from threading import BoundedSemaphore, Event, Thread
from time import monotonic
from typing import NamedTuple
from unicodedata import category
from uuid import UUID, uuid4

from .protocol import new_event, validate_event
from .ime_draft import PREVIEW_SECONDS


_workers = BoundedSemaphore(2)  # Across all TSF clients. No waiting work queue.
_limit = 1_048_576
_deadline_seconds = 35


class Session(NamedTuple):
    port: int
    instance_id: str
    session_id: str
    native_language: str
    model: str


def _object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate key")
    return value


def _invalid(_value):
    raise ValueError("invalid number")


def _decode(raw):
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_object, parse_constant=_invalid)
    if not isinstance(value, dict):
        raise ValueError("expected JSON object")
    return value


def _binding_data(profile):
    if os.name == "nt":
        from hashlib import sha256
        from multiprocessing.shared_memory import SharedMemory
        # Match integration.native_session._session_page using the logical path.
        # MSIX may redirect the launcher's file into a private LocalCache.
        key = os.path.normcase(os.path.normpath(profile)).encode("utf-8")
        name = "Local\\MixTranslationIME.Session.v1." + sha256(key).hexdigest()
        try:
            page = SharedMemory(name=name)
        except FileNotFoundError:
            pass  # An older launcher only publishes the JSON file.
        else:
            try:
                if page.size != 4096:
                    raise ValueError("wrong session mapping size")
                return bytes(page.buf).rstrip(b"\0")
            finally:
                page.close()

    with (profile / "java-session.json").open("rb") as stream:
        raw = stream.read(4097)
    if os.name == "nt":
        # Legacy publishers hold an exclusive byte-range lock until teardown.
        # Reading that byte is non-blocking and cannot acquire their lease.
        try:
            lease = (profile / "java-session.lock").open("rb", buffering=0)
        except FileNotFoundError:
            # Explicit isolated profiles used by the standalone test host
            # predate leases. The installed profile always requires a lease.
            if profile.name.lower() == "mixtranslationime":
                raise
        else:
            with lease:
                try:
                    lease.read(1)
                except PermissionError:
                    return raw
            raise ValueError("launcher no longer owns the session")
    return raw


def binding():
    """server.configure sets LOCALAPPDATA to the isolated Mix profile."""
    try:
        profile = Path(os.environ["LOCALAPPDATA"])
        if not profile.is_absolute():
            return None
        raw = _binding_data(profile)
        if len(raw) > 4096:
            return None
        row = _decode(raw)
        if set(row) != {"url", "instance_id", "session_id", "native_language", "model"}:
            return None
        if any(not isinstance(v, str) or not v.strip() for v in row.values()):
            return None
        match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", row["url"])
        if not match or int(match[1]) > 65535:
            return None
        if (str(UUID(row["instance_id"])) != row["instance_id"]
                or row["model"] not in ("mock", "deepseek")
                or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", row["native_language"])
                or row["native_language"].lower().split("-")[0] == "und"
                or len(row["session_id"]) > 256
                or any(category(ch).startswith("C") for ch in row["session_id"])):
            return None
        return Session(int(match[1]), row["instance_id"], row["session_id"],
                       row["native_language"], row["model"])
    except (KeyError, OSError, ValueError, RecursionError):
        return None


def _http(port, path, timeout, body=None):
    # Direct loopback socket. No environment proxies, redirects or auth.
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET" if body is None else "POST", path, body,
                     {"Content-Type": "application/json", "Accept": "application/json"})
        with conn.getresponse() as response:
            length = response.getheader("Content-Length", "")
            if (response.status != 200 or response.headers.get_content_type() != "application/json"
                    or response.getheader("Transfer-Encoding") or response.getheader("Content-Encoding")
                    or not length.isdecimal() or not 0 < int(length) <= _limit):
                raise ValueError("invalid response")
            raw = response.read()
            if len(raw) != int(length):
                raise ValueError("incomplete response")
            return _decode(raw)
    finally:
        conn.close()


def _translation(request, reply):
    validate_event(reply)
    expected, actual = request["payload"], reply["payload"]
    if (set(reply) != set(request) or not reply["event_id"].strip()
            or reply["type"] != "draft.proposed"
            or any(reply[k] != request[k] for k in ("request_id", "session_id"))
            or any(actual[k] != expected[k] for k in ("draft_id", "draft_version", "original_text_sha256"))
            or type(actual["context_version"]) is not int or actual["context_version"] < 0):
        raise ValueError("unrelated proposal")
    if actual["status"] == "needs_selection":
        return None
    fields = {"draft_id", "draft_version", "original_text_sha256", "status", "translated_text",
              "target", "evidence_message_ids", "context_version", "metadata"}
    target = actual["target"]
    evidence = actual["evidence_message_ids"]
    if (actual["status"] != "ready" or not set(actual) <= fields
            or not isinstance(actual.get("metadata", {}), dict)
            or set(target) != {"message_id", "language", "author_hint"}
            or target["language"].lower().split("-")[0] == "und"
            or (target["message_id"] is not None and not target["message_id"].strip())
            or len(set(evidence)) != len(evidence) or any(not value.strip() for value in evidence)):
        raise ValueError("no usable proposal")
    text = actual["translated_text"]
    if not text.strip() or any(category(ch) in ("Cc", "Cs", "Zl", "Zp") for ch in text):
        raise ValueError("invalid translation")
    return text


def target_label(target):
    languages = {"en": "英语", "ja": "日语", "ko": "韩语", "zh": "中文", "ru": "俄语",
                 "de": "德语", "fr": "法语", "es": "西班牙语", "pt": "葡萄牙语"}
    tag = target["language"]
    language = languages.get(tag.split("-")[0].lower(), tag)
    author = (target["author_hint"] or "").strip()
    # A player name cannot insert controls, line breaks or bidi overrides.
    author = "".join(c for c in author if category(c)[0] != "C" and category(c) not in ("Zl", "Zp"))
    if len(author) > 40:
        author = author[:39] + "…"
    return f"回复 {author or '未知玩家'}  ·  {language}"


class Preview:
    """Only plain immutable data crosses from the IME into the worker."""
    def __init__(self, session, draft, editor=None):
        self.version, self.digest = draft.version, draft.original_text_sha256
        self.session = session
        self.editor = editor
        self.label = ""
        self.shown_until = 0.0
        self.display_failed = False
        self.deadline = monotonic() + _deadline_seconds
        self.stopped = Event()
        self.future = Future()
        request = new_event("draft.requested", session.session_id, str(uuid4()), {
            "draft_id": str(uuid4()), "draft_version": self.version,
            "original_text": draft.text, "original_text_sha256": self.digest,
            "native_language": session.native_language, "context_cutoff": None,
            "explicit_target": None,
        })
        raw = json.dumps(request, ensure_ascii=False).encode("utf-8")
        if len(raw) > _limit or not _workers.acquire(blocking=False):
            raise ValueError("busy")
        try:
            Thread(target=self._run, args=(request, raw), daemon=True, name="MixPreview").start()
        except Exception:
            _workers.release()
            raise

    def _run(self, request, raw):
        try:
            session = self.session
            if self.stopped.is_set() or binding() != session:
                raise ValueError("session changed")
            health = _http(session.port, "/health", 2)
            if (health.get("status") != "ok" or health.get("schema_version") != "1.0"
                    or health.get("instance_id") != session.instance_id
                    or self.stopped.is_set() or binding() != session):
                raise ValueError("wrong instance")
            proposal = _http(session.port, "/events", 30, raw)
            text = _translation(request, proposal)
            if text is not None:
                self.label = target_label(proposal["payload"]["target"])
            self.future.set_result(text)
        except Exception:
            # Do not keep provider exceptions, drafts, HTTP bodies or traceback frames.
            self.future.set_exception(ValueError("preview unavailable"))
        finally:
            _workers.release()
        if self.editor is not None and not self.stopped.is_set():
            self._present()

    def _present(self):
        try:
            from .preview_window import show_preview
            from .focus import current_target

            def active():
                return (not self.stopped.is_set() and current_target() == self.editor
                        and binding() == self.session)

            if not active() or monotonic() >= self.deadline:
                self.cancel()
                return
            if self.future.exception() is not None:
                message = "翻译失败，请检查连接，按 Ctrl+F8 重试"
            elif self.future.result() is None:
                message = "回复对象不明确，请补充上下文，或输入 /u 后按空格选择快译语言"
            else:
                message = self.label + "\n" + self.future.result() + "\nCtrl+F10 确认上屏    ·    Esc 取消    ·    30 秒内有效"

            def shown():
                if self.label and active() and monotonic() < self.deadline:
                    self.shown_until = monotonic() + PREVIEW_SECONDS

            show_preview(message, self.editor, self.stopped, active, shown,
                         PREVIEW_SECONDS if self.label else 6.0)
            self.cancel()
        except Exception:
            # Native popup unavailable. Fall back to an explicit PIME preview
            # in the next edit session, never commit unseen text.
            self.shown_until = 0.0
            self.display_failed = True

    def visible(self):
        return not self.stopped.is_set() and monotonic() < self.shown_until

    def cancel(self):
        self.stopped.set()

    def poll(self):
        if self.stopped.is_set() or monotonic() >= (self.shown_until or self.deadline):
            raise ValueError("expired")
        return self.future.done()

    def result(self):
        if not self.poll():
            raise ValueError("unfinished")
        return self.future.result(timeout=0)
