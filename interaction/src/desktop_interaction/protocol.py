"""Wire-only v1 messages. No desktop authority is accepted from the backend."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


class ProtocolError(ValueError):
    """A message does not satisfy the interaction v1 contract."""


_LANGUAGE = re.compile(r"^(?:[A-Za-z]{2,8}|x)(?:-[A-Za-z0-9]{1,8})*$")
_HASH = re.compile(r"^[0-9a-f]{64}$")


def text_sha256(text: str) -> str:
    """Hash the exact input, including whitespace and original line endings."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ProtocolError(message)


def _fields(obj: dict, fields: tuple[str, ...]) -> None:
    missing = [key for key in fields if key not in obj]
    _require(not missing, "Missing fields: " + ", ".join(missing))


def _string(value: Any, field: str, *, nullable: bool = False, empty: bool = True) -> None:
    _require((nullable and value is None) or (isinstance(value, str) and (empty or bool(value))),
             f"{field} must be {'nullable ' if nullable else ''}text")


def _version(value: Any, field: str) -> None:
    _require(type(value) is int and value >= 0, f"{field} must be a nonnegative integer")


def _language(value: Any, field: str, *, nullable: bool = False) -> None:
    _require((nullable and value is None) or
             (isinstance(value, str) and bool(_LANGUAGE.fullmatch(value))),
             f"{field} must be a BCP 47 language tag")


def _target(value: Any, field: str, *, explicit: bool = False) -> None:
    if explicit and value is None:
        return
    _require(isinstance(value, dict), f"{field} must be an object")
    _fields(value, ("message_id", "language") if explicit else ("message_id", "author_hint", "language"))
    _string(value["message_id"], f"{field}.message_id", nullable=True)
    _language(value["language"], f"{field}.language", nullable=explicit)
    if not explicit:
        _string(value["author_hint"], f"{field}.author_hint", nullable=True)


def _error(value: Any) -> None:
    _require(isinstance(value, dict), "error must be an object")
    _fields(value, ("code", "message"))
    _string(value["code"], "error.code", empty=False)
    _string(value["message"], "error.message")


def validate_event(event: Any) -> dict:
    """Validate without modifying the message; local checks remain mandatory."""
    _require(isinstance(event, dict), "Event must be an object")
    _fields(event, ("schema_version", "type", "event_id", "session_id", "created_at", "request_id", "payload"))
    _require(event["schema_version"] == "1.0", "Unsupported schema_version")
    for key in ("event_id", "session_id", "created_at"):
        _string(event[key], key, empty=False)
    try:
        created = datetime.fromisoformat(event["created_at"])
    except ValueError as exc:
        raise ProtocolError("created_at must be ISO 8601") from exc
    _require(created.tzinfo is not None and created.utcoffset() is not None,
             "created_at must include a timezone")
    kind = event["type"]
    _require(kind in ("chat.translated", "draft.requested", "draft.proposed", "draft.result"),
             "Unsupported event type")
    if kind == "chat.translated":
        _require(event["request_id"] is None, "chat.translated request_id must be null")
    else:
        _string(event["request_id"], "request_id", empty=False)
    p = event["payload"]
    _require(isinstance(p, dict), "payload must be an object")
    if kind == "chat.translated":
        _fields(p, ("source_message_id", "source_revision", "translated_text", "target_language",
                    "detected_source_language", "status"))
        _string(p["source_message_id"], "source_message_id", empty=False)
        _version(p["source_revision"], "source_revision")
        _require(p["status"] in ("ready", "failed"), "Invalid chat status")
        _string(p["translated_text"], "translated_text", nullable=p["status"] == "failed")
        _language(p["target_language"], "target_language")
        _language(p["detected_source_language"], "detected_source_language", nullable=True)
        if p["status"] == "failed":
            _require("error" in p, "failed chat requires error")
            _error(p["error"])
    else:
        _fields(p, ("draft_id", "draft_version"))
        _string(p["draft_id"], "draft_id", empty=False)
        _version(p["draft_version"], "draft_version")
        if kind in ("draft.requested", "draft.proposed"):
            _fields(p, ("original_text_sha256",))
            _require(isinstance(p["original_text_sha256"], str) and
                     bool(_HASH.fullmatch(p["original_text_sha256"])), "Invalid original_text_sha256")
        if kind == "draft.requested":
            _fields(p, ("original_text", "native_language", "context_cutoff", "explicit_target"))
            _string(p["original_text"], "original_text")
            _require(text_sha256(p["original_text"]) == p["original_text_sha256"],
                     "original_text_sha256 does not match original_text")
            _language(p["native_language"], "native_language")
            _string(p["context_cutoff"], "context_cutoff", nullable=True)
            _target(p["explicit_target"], "explicit_target", explicit=True)
        elif kind == "draft.proposed":
            _fields(p, ("status", "translated_text", "target", "evidence_message_ids", "context_version"))
            _require(p["status"] in ("ready", "needs_selection", "failed"), "Invalid proposal status")
            _string(p["translated_text"], "translated_text", nullable=p["status"] != "ready")
            _require(isinstance(p["evidence_message_ids"], list) and
                     all(isinstance(v, str) and bool(v) for v in p["evidence_message_ids"]),
                     "evidence_message_ids must be a list of IDs")
            _require(p["context_version"] is None or isinstance(p["context_version"], (str, int))
                     and not isinstance(p["context_version"], bool), "Invalid context_version")
            if p["status"] == "ready":
                _target(p["target"], "target")
            elif p["status"] == "needs_selection":
                # An empty array means no usable context. It is not a ready draft.
                _require(isinstance(p.get("candidates"), list),
                         "needs_selection requires candidates")
                for candidate in p["candidates"]:
                    _target(candidate, "candidate")
            if "error" in p:
                _error(p["error"])
        else:
            _fields(p, ("outcome", "reason"))
            _require(p["outcome"] in ("applied", "copied", "cancelled", "failed", "manual_required"),
                     "Invalid result outcome")
            _string(p["reason"], "reason", nullable=True)
    return event


def new_event(type: str, session_id: str, request_id: str | None, payload: dict) -> dict:
    return validate_event({
        "schema_version": "1.0", "type": type, "event_id": str(uuid4()),
        "session_id": session_id, "created_at": datetime.now(timezone.utc).isoformat(),
        "request_id": request_id, "payload": payload,
    })
