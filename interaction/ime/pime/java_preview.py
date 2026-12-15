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
_warming = BoundedSemaphore(1)
_limit = 1_048_576
_deadline_seconds = 35


class Session(NamedTuple):
    port: int
    instance_id: str
    session_id: str
    native_language: str
    model: str


class Candidate(NamedTuple):
    message_id: str
    language: str
    author_hint: str

    def label(self):
        return target_label(self._asdict())


def smart_id(state, editor):
    """A visible feed alone grants no authority to use its context."""
    smart = state.get("smart")
    if (not isinstance(smart, dict) or state.get("state") != "ready"
            or smart.get("active") is not True or smart.get("paused") is not False
            or smart.get("selecting") is not False or not state.get("instance_id")
            or smart.get("instance_id") != state["instance_id"]
            or smart.get("hwnd") != editor.hwnd or smart.get("pid") != editor.pid):
        return None
    session_id = smart.get("session_id")
    if isinstance(session_id, str) and re.fullmatch(r"smart-[A-Za-z0-9-]{1,128}", session_id):
        return session_id
    return None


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


def _binding_data(profile, *, memory_only=False):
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

    if memory_only:
        raise FileNotFoundError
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


def binding(*, memory_only=False):
    """server.configure sets LOCALAPPDATA to the isolated Mix profile."""
    try:
        profile = Path(os.environ["LOCALAPPDATA"])
        if not profile.is_absolute():
            return None
        raw = _binding_data(profile, memory_only=memory_only)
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


def current_binding():
    """The installed TIP only uses the per-logon page in an edit callback.

    Standalone test profiles can still exercise the pre-mapping JSON publisher.
    """
    production = Path(os.environ.get("LOCALAPPDATA", "")).name.lower() == "mixtranslationime"
    return binding(memory_only=production)


def managed(session):
    return session is None or session.session_id == "quick-" + session.instance_id


def prewarm():
    """F7 has no document access and never waits for Java or starts OCR."""
    if not _warming.acquire(blocking=False):
        return

    def warm():
        try:
            from .mix_control import prepare
            prepare()
        except Exception:
            pass  # The explicit preview operation will report a localized error.
        finally:
            _warming.release()

    try:
        Thread(target=warm, daemon=True, name="MixWarmup").start()
    except (OSError, RuntimeError):
        _warming.release()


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
    explicit = expected.get("explicit_target")
    if actual["status"] == "needs_selection":
        if (actual["translated_text"] is not None or actual["target"] is not None
                or (explicit and explicit["message_id"] is None)):
            raise ValueError("unexpected selection")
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
    if explicit:
        if (target["message_id"] != explicit["message_id"]
                or (explicit["language"] and target["language"] != explicit["language"])):
            raise ValueError("target changed")
        if explicit["message_id"] is None and (
                target["author_hint"] is not None or evidence or actual["context_version"] != 0):
            raise ValueError("non-empty quick context")
    if request["session_id"].startswith("smart-") and (
            not target["message_id"] or target["message_id"] not in evidence
            or not actual["context_version"]):
        raise ValueError("unverified smart target")
    text = actual["translated_text"]
    if not text.strip() or any(category(ch) in ("Cc", "Cs", "Zl", "Zp") for ch in text):
        raise ValueError("invalid translation")
    return text


def target_label(target, *, quick=False):
    languages = {"en": "英语", "ja": "日语", "ko": "韩语", "zh": "中文", "ru": "俄语",
                 "de": "德语", "fr": "法语", "es": "西班牙语", "pt": "葡萄牙语"}
    tag = target["language"]
    language = languages.get(tag.split("-")[0].lower(), "其他语言（" + tag + "）")
    if quick:
        return f"快捷翻译 · {language}"
    author = (target["author_hint"] or "").strip()
    # A player name cannot insert controls, line breaks or bidi overrides.
    author = "".join(c for c in author if category(c)[0] != "C" and category(c) not in ("Zl", "Zp"))
    if len(author) > 40:
        author = author[:39] + "…"
    return f"回复 {author}  ·  {language}" if author else f"智能回复 · {language}"


class Preview:
    """Only the worker contacts the manager and Java. No TSF or draft reference."""
    def __init__(self, session, draft, editor=None, *, language=None, smart=None, choice=None,
                 retry_key="Ctrl+F8", confirm_key="Ctrl+F10"):
        self.version, self.digest = draft.version, draft.original_text_sha256
        self.session = session
        self.editor = editor
        self.language = language
        self.smart = smart
        self.choice = choice
        self.candidates = ()
        self.choices_until = 0.0
        self.retry_key, self.confirm_key = retry_key, confirm_key
        self.label = ""
        self.error = "翻译失败，请检查连接"
        self.shown_until = 0.0
        self.display_failed = False
        self.deadline = monotonic() + _deadline_seconds + (30 if session is None else 0)
        self.stopped = Event()
        self.future = Future()
        if (len(draft.text.encode("utf-8")) > _limit or (smart and language) or (choice and language) or
                (language is not None and language not in ("en", "ja", "ko"))):
            raise ValueError("invalid draft")
        if not _workers.acquire(blocking=False):
            raise ValueError("busy")
        try:
            Thread(target=self._run, args=(draft.text,), daemon=True, name="MixPreview").start()
        except Exception:
            _workers.release()
            raise

    def _focused(self):
        if self.stopped.is_set():
            return False
        if self.editor is None:
            return True
        from .focus import current_target
        return current_target() == self.editor

    def valid_session(self):
        session = self.session
        if not session or current_binding() != session:
            return False
        if managed(session):
            from .mix_control import snapshot
            state = snapshot()
            if state.get("instance_id") != session.instance_id or state.get("state") != "ready":
                return False
            if self.smart and smart_id(state, self.editor) != self.smart:
                return False
        return True

    def _prepare(self):
        if not managed(self.session):
            return  # A legacy --native-ime publisher keeps its original session.
        from .mix_control import prepare
        try:
            state = prepare()
        except RuntimeError as exc:
            self.error = str(exc)
            raise
        session = binding()
        if (not session or not managed(session) or session.instance_id != state.get("instance_id")
                or session.native_language != "zh-CN" or state.get("state") != "ready"
                or (self.session and self.session != session)):
            self.error = "翻译服务已改变，请重新预览"
            raise ValueError("wrong manager instance")
        self.session = session

    def _check(self):
        if not self._focused() or monotonic() >= self.deadline or not self.valid_session():
            raise ValueError("cancelled or changed")

    def _translate(self, text):
        if not self._focused():
            raise ValueError("focus changed")
        self._prepare()
        self._check()
        session = self.session
        if self.language:
            target = {"message_id": None, "language": self.language}
            session_id = "quick-" + session.instance_id
        else:
            if managed(session) != bool(self.smart):
                raise ValueError("invalid smart session")
            session_id = self.smart or session.session_id
            # The Java snapshot determines the language anew. Never override
            # it with an obsolete language from a previous OCR revision.
            target = {"message_id": self.choice.message_id, "language": None} if self.choice else None
        request = new_event("draft.requested", session_id, str(uuid4()), {
            "draft_id": str(uuid4()), "draft_version": self.version,
            "original_text": text, "original_text_sha256": self.digest,
            "native_language": session.native_language, "context_cutoff": None,
            "explicit_target": target,
        })
        raw = json.dumps(request, ensure_ascii=False).encode("utf-8")
        if len(raw) > _limit:
            raise ValueError("draft too large")
        health = _http(session.port, "/health", 2)
        if (health.get("status") != "ok" or health.get("schema_version") != "1.0"
                or health.get("instance_id") != session.instance_id):
            raise ValueError("wrong instance")
        self._check()  # Last cancellation/focus gate before disclosing any text.
        proposal = _http(session.port, "/events", 30, raw)
        result = _translation(request, proposal)
        payload = proposal["payload"]
        if result is not None:
            target = payload["target"]
            if self.choice and self.choice._asdict() != target:
                raise ValueError("candidate changed")
            self.label = target_label(target, quick=bool(self.language))
        else:
            self.candidates = tuple(
                Candidate(c["message_id"], c["language"], c["author_hint"])
                for c in payload["candidates"]
                if c["message_id"] and c["message_id"].strip()
                and c["language"].split("-")[0].lower() != "und")
        return result

    def _run(self, text):
        try:
            self.future.set_result(self._translate(text))
        except Exception:
            # Do not retain provider exceptions, drafts, HTTP bodies or tracebacks.
            self.future.set_exception(ValueError("preview unavailable"))
        finally:
            _workers.release()
        if self.editor is not None and not self.stopped.is_set():
            self._present()

    def _present(self):
        try:
            from .preview_window import show_preview
            failed = self.future.exception() is not None

            def active():
                return self._focused() and (failed or self.valid_session())

            if not active() or monotonic() >= self.deadline:
                self.cancel()
                return
            if failed:
                message = self.error + "，按 " + self.retry_key + " 重试"
            elif self.candidates:
                options = "   ".join(f"{i}. {c.label()}" for i, c in enumerate(self.candidates[:9], 1))
                message = ("回复对象不明确 · Tab 切换或按数字选人\n" + options
                           + "\n选好后按 " + self.retry_key + " 重新预览，或用 /u quick 快译")
            elif self.future.result() is None:
                message = "回复对象不明确，请补充上下文，或输入 /u 后按空格选择快译语言"
            else:
                message = (self.label + "\n" + self.future.result() + "\n" + self.confirm_key
                           + " 确认上屏    ·    Esc 取消    ·    30 秒内有效")

            def shown():
                if active() and monotonic() < self.deadline:
                    if self.label:
                        self.shown_until = monotonic() + PREVIEW_SECONDS
                    elif self.candidates:
                        self.choices_until = monotonic() + PREVIEW_SECONDS

            show_preview(message, self.editor, self.stopped, active, shown,
                         PREVIEW_SECONDS if self.label or self.candidates else 6.0)
            self.cancel()
        except Exception:
            # An unseen proposal cannot become eligible by pressing F8 again.
            self.shown_until = 0.0
            self.choices_until = 0.0
            self.display_failed = True

    def choices_visible(self):
        return (not self.stopped.is_set() and monotonic() < self.choices_until
                and self.valid_session())

    def visible(self):
        return (not self.stopped.is_set() and monotonic() < self.shown_until
                and self.valid_session())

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
