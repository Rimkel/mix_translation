"""Transport-independent local authority. All calls run on the adapter's UI thread."""
from dataclasses import dataclass
from enum import Enum
import time
from typing import Callable, Protocol
from uuid import uuid4

from .protocol import ProtocolError, new_event, text_sha256, validate_event
from .ime_draft import DraftBuffer, PREVIEW_SECONDS


class UnsafeInput(RuntimeError):
    pass


@dataclass(frozen=True)
class Snapshot:
    text: str
    window: str
    control: str
    activity: int


class InputAdapter(Protocol):
    """Only adapters explicitly configured and verified for their target may implement this.

    read must return fresh full text, never cached clipboard content. replace must
    recheck the complete snapshot atomically with writing, and never synthesize Enter.
    """
    def read(self) -> Snapshot: ...
    def replace(self, expected: Snapshot, text: str) -> Snapshot: ...
    def copy(self, text: str) -> None: ...


class State(str, Enum):
    IDLE = "idle"
    RELEASE = "waiting_release"
    READING = "reading"
    WAITING = "waiting_proposal"
    SELECTION = "needs_selection"
    REVIEW = "reviewing"
    REPLACING = "replacing"
    VERIFYING = "verifying"
    FINISHED = "finished"


@dataclass
class Pending:
    request: dict
    snapshot: Snapshot
    deadline: float
    proposal: dict | None = None
    terminal: bool = False
    selection_required: bool = False
    preview_buffer: DraftBuffer | None = None
    preview_version: int | None = None


@dataclass
class Recovery:
    pending: Pending
    original: str
    translated: str
    applied_snapshot: Snapshot | None = None


def single_line(text: str) -> bool:
    # Some chat apps treat any of these as submit/separate messages when pasted.
    return not any(c in text for c in ("\r", "\n", "\x85", "\u2028", "\u2029", "\x00"))


def validate_proposal(event: dict, request: dict) -> dict:
    validate_event(event)
    if event["type"] != "draft.proposed":
        raise ProtocolError("not a draft proposal")
    if event["session_id"] != request["session_id"] or event["request_id"] != request["request_id"]:
        raise ProtocolError("request/session mismatch")
    p, r = event["payload"], request["payload"]
    for field in ("draft_id", "draft_version", "original_text_sha256"):
        if p[field] != r[field]:
            raise ProtocolError(f"{field} mismatch")
    target = r["explicit_target"]
    if p["status"] == "ready" and target:
        for key in ("message_id", "language"):
            if target.get(key) is not None and p["target"].get(key) != target[key]:
                raise ProtocolError(f"explicit target {key} mismatch")
    return p


class Controller:
    def __init__(self, adapter: InputAdapter, backend, *, session_id="demo-001",
                 native_language="zh-CN", timeout=8.0, clock=time.monotonic,
                 emit: Callable[[dict], None] = lambda event: None,
                 notify: Callable[[str], None] = lambda message: None,
                 display_chat: Callable[[dict], None] = lambda event: None,
                 audit: Callable[[str, dict], None] = lambda kind, data: None):
        self.adapter, self.backend = adapter, backend
        self.session_id, self.native_language = session_id, native_language
        self.timeout, self.clock = timeout, clock
        self.emit, self.notify, self.display_chat = emit, notify, display_chat
        self.audit = audit
        self.state = State.IDLE
        self.pending: Pending | None = None
        self.recovery: Recovery | None = None
        self.draft_id, self.version = str(uuid4()), 0
        self.context_cutoff = None  # Only a known chat.observed.event_id may set this.

    def _audit(self, kind, **data):
        try:
            self.audit(kind, data)
        except Exception as exc:
            # Diagnostics may not grant authority or change an actual outcome.
            self.notify(f"本地诊断记录失败：{exc}")

    def waiting_release(self):
        self.cancel("superseded_by_hotkey")
        self.state = State.RELEASE
        self.notify("等待热键释放")

    def request(self, explicit_target=None, *, preview=False):
        self.cancel("superseded")
        self.state = State.READING
        try:
            snapshot = self.adapter.read()
            if not snapshot.text.strip():
                raise UnsafeInput("empty_draft")
            buffer = None
            if preview:
                buffer = DraftBuffer(clock=self.clock)
                buffer.append(snapshot.text)
        except Exception as exc:
            self.state = State.IDLE
            self.notify(f"未读取草稿：{exc}；原文未改动")
            return None
        self.version += 1
        request = new_event("draft.requested", self.session_id, str(uuid4()), {
            "draft_id": self.draft_id, "draft_version": self.version,
            "original_text": snapshot.text, "original_text_sha256": text_sha256(snapshot.text),
            "native_language": self.native_language, "context_cutoff": self.context_cutoff,
            "explicit_target": explicit_target,
        })
        self.pending = Pending(request, snapshot, self.clock() + self.timeout,
                               preview_buffer=buffer, preview_version=buffer.version if buffer else None)
        self.recovery = Recovery(self.pending, snapshot.text, "")
        self.state = State.WAITING
        try:
            self.emit(request)
            self.backend.submit(request, self.receive)
        except Exception as exc:
            self._finish("failed", f"transport_or_export_error:{exc}")
        else:
            self.notify(f"等待提案 · 草稿版本 {self.version}")
        return request

    def _finish(self, outcome, reason):
        p = self.pending
        if p is None or p.terminal:
            return
        p.terminal = True
        if p.preview_buffer is not None:
            p.preview_buffer.invalidate()
        self.state = State.FINISHED
        try:
            self.backend.cancel(p.request["request_id"])
        except Exception as exc:
            self.notify(f"传输取消失败；本地请求已失效：{exc}")
        result = new_event("draft.result", self.session_id, p.request["request_id"], {
            "draft_id": p.request["payload"]["draft_id"],
            "draft_version": p.request["payload"]["draft_version"],
            "outcome": outcome, "reason": reason,
        })
        try:
            self.emit(result)
        except Exception as exc:
            self.notify(f"操作已结束，但结果导出失败：{exc}")
        self.notify(f"{outcome}: {reason}")
        self._audit("result", event=result)

    def cancel(self, reason="user_cancelled"):
        self._finish("cancelled", reason)

    def _local_check(self, p):
        if p is not self.pending or p.terminal:
            raise UnsafeInput("obsolete_request")
        if self.clock() >= p.deadline:
            raise UnsafeInput("timeout")
        current = self.adapter.read()
        if current != p.snapshot:
            raise UnsafeInput("draft_focus_or_activity_changed")
        if text_sha256(current.text) != p.request["payload"]["original_text_sha256"]:
            raise UnsafeInput("local_hash_mismatch")

    def tick(self):
        p = self.pending
        if p is not None and not p.terminal:
            try:
                self._local_check(p)
            except Exception as exc:
                self._finish("cancelled", str(exc))
        # May intentionally deliver obsolete events; receive remains the authority.
        try:
            self.backend.poll()
        except Exception as exc:
            self._finish("failed", f"transport_poll_failed:{exc}")

    def receive(self, event):
        self._audit("inbound", event=event)
        try:
            validate_event(event)
        except (ProtocolError, TypeError, KeyError) as exc:
            self.notify(f"拒绝无效事件：{exc}")
            return
        if event["session_id"] != self.session_id:
            self.notify("忽略其他会话事件")
            return
        if event["type"] == "chat.translated":
            self.display_chat(event)
            return  # Absolutely no input or replacement branch for inbound chat.
        p = self.pending
        if event["type"] != "draft.proposed" or p is None or p.terminal:
            self.notify("忽略无当前请求的响应")
            self._audit("ignored", request_id=event["request_id"], reason="no_active_request")
            return
        if event["request_id"] != p.request["request_id"]:
            self.notify("忽略旧请求响应")
            self._audit("ignored", request_id=event["request_id"], reason="request_id_mismatch")
            return
        if p.proposal is not None and not p.selection_required:
            # Never replace an offered preview with a second response.
            return
        if p.selection_required:
            # A transport cannot turn an ambiguous proposal into write authority
            # for the same request. User selection is only an explicit target
            # on a newly captured, newly versioned request.
            self.notify("忽略候选请求的后续响应；选择目标后必须重新请求")
            self._audit("ignored", request_id=event["request_id"], reason="selection_requires_new_request")
            return
        try:
            payload = validate_proposal(event, p.request)
            self._local_check(p)
        except Exception as exc:
            self._finish("cancelled", f"proposal_rejected:{exc}")
            return
        p.proposal = event
        self.recovery = Recovery(p, p.snapshot.text, payload.get("translated_text", ""))
        if payload["status"] == "failed":
            self._finish("failed", "backend_failed")
        elif payload["status"] == "needs_selection":
            # Selection creates a new request; never grants a needs_selection event write authority.
            p.selection_required = True
            self.state = State.SELECTION
            self.notify("请选择候选对象，然后回到输入框按热键发起新请求")
        elif p.preview_buffer is not None:
            try:
                p.preview_buffer.accept_preview(payload["translated_text"], version=p.preview_version,
                    digest=p.request["payload"]["original_text_sha256"])
            except ValueError:
                self._finish("manual_required", "invalid_preview")
                return
            self.state = State.REVIEW
            p.deadline = self.clock() + PREVIEW_SECONDS
            self.notify("译文已就绪，30 秒内按 Ctrl+F10 上屏")
        else:
            self._apply(p, payload["translated_text"])

    def confirm_preview(self):
        p = self.pending
        if not p or p.terminal or self.state != State.REVIEW or p.preview_buffer is None:
            self.notify("请先预览译文")
            return False
        try:
            self._local_check(p)
            text = p.preview_buffer.confirm()
        except Exception as exc:
            self._finish("cancelled", str(exc))
            return False
        self._apply(p, text)
        return self.recovery.applied_snapshot is not None

    def _apply(self, p, text):
        if p.selection_required:
            self._audit("ignored", request_id=p.request["request_id"], reason="selection_requires_new_request")
            return
        self.state = State.REVIEW
        if not text:
            self._finish("manual_required", "empty_translation_blocked")
            return
        if not single_line(text) or not single_line(p.snapshot.text):
            self._finish("manual_required", "multiline_or_control_character_blocked")
            return
        try:
            self._local_check(p)
            self.state = State.REPLACING
            written = self.adapter.replace(p.snapshot, text)
            self.state = State.VERIFYING
            verified = self.adapter.read()
            if verified != written or verified.text != text:
                raise UnsafeInput("write_verification_failed")
            self.recovery.applied_snapshot = written
        except Exception as exc:
            # Do not roll back an unknown new input; retain both texts for manual recovery.
            self._finish("manual_required", str(exc))
            return
        self._finish("applied", "replacement_verified_not_sent")

    def copy_translation(self):
        r = self.recovery
        if r is None or not r.translated:
            return False
        try:
            self.adapter.copy(r.translated)
        except Exception as exc:
            self.notify(f"手动复制失败：{exc}")
            return False
        # A later explicit copy is a separate completed operation, not a claim
        # that replacement or sending occurred.
        if r.pending is self.pending and not r.pending.terminal:
            self._finish("copied", "explicit_manual_copy")
        else:
            request = r.pending.request
            try:
                self.emit(new_event("draft.result", request["session_id"], request["request_id"], {
                    "draft_id": request["payload"]["draft_id"],
                    "draft_version": request["payload"]["draft_version"],
                    "outcome": "copied", "reason": "explicit_manual_copy_after_completion",
                }))
            except Exception as exc:
                self.notify(f"已复制，但操作记录导出失败：{exc}")
        self.notify("已复制译文；没有发送")
        return True

    def restore(self):
        r = self.recovery
        if r is None or r.applied_snapshot is None:
            self.notify("没有可安全恢复的已替换草稿；可手动复制原文")
            return False
        try:
            restored = self.adapter.replace(r.applied_snapshot, r.original)
            if self.adapter.read() != restored:
                raise UnsafeInput("restore_verification_failed")
        except Exception as exc:
            self.notify(f"恢复被阻止：{exc}；请手动复制原文")
            return False
        r.applied_snapshot = None
        self.notify("已显式恢复原文；没有发送")
        return True
