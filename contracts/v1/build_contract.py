"""Rebuild v1 schema and fixed examples based on user requirements.

Additional examples are agent-authored provisional expectations awaiting human
review. The model under test neither authors these cases nor grades them.
"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ID = {"type": "string", "minLength": 1, "pattern": r"\S"}
TEXT = {"type": "string"}
NONBLANK = dict(ID)
NULLABLE_TEXT = {"type": ["string", "null"]}
TIME = {"type": "string", "format": "date-time", "pattern": r"(?:Z|[+-][0-9]{2}:[0-9]{2})$"}
LANG = {"type": "string", "pattern": r"^(?:[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*|[ix](?:-[A-Za-z0-9]{1,8})+)$"}
KNOWN_LANG = {"allOf": [LANG, {"not": {"pattern": "^[uU][nN][dD](?:-|$)"}}]}
REVISION = {"type": "integer", "minimum": 1}
HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}


def nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def obj(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required,
            "additionalProperties": False}


def payload(properties, extra=None):
    value = obj({**properties, "metadata": {"type": "object"}}, list(properties))
    if extra:
        value.update(extra)
    return value


def status_case(status, props, required=(), forbidden=()):
    then = {"properties": props}
    if required:
        then["required"] = list(required)
    if forbidden:
        then["not"] = {"anyOf": [{"required": [k]} for k in forbidden]}
    return {"if": {"properties": {"status": {"const": status}}, "required": ["status"]}, "then": then}


error = obj({"code": ID, "message": NONBLANK})
target = obj({"message_id": nullable(ID), "author_hint": NULLABLE_TEXT, "language": LANG})
ready_target = obj({"message_id": nullable(ID), "author_hint": NULLABLE_TEXT, "language": KNOWN_LANG})
observed = payload({"message_id": ID, "revision": REVISION, "raw_text": TEXT,
                    "author_hint": NULLABLE_TEXT, "channel_hint": NULLABLE_TEXT,
                    "source": {"enum": ["ocr", "fixture"]}, "captured_at": TIME,
                    "ocr_confidence": {"type": ["number", "null"], "minimum": 0, "maximum": 1}})
translated = payload({"source_message_id": ID, "source_revision": REVISION,
                      "translated_text": NULLABLE_TEXT, "target_language": KNOWN_LANG,
                      "detected_source_language": LANG, "status": {"enum": ["ready", "failed"]}})
translated["properties"]["error"] = {"$ref": "#/$defs/error"}
translated["allOf"] = [
    status_case("ready", {"translated_text": NONBLANK}, forbidden=["error"]),
    status_case("failed", {"translated_text": {"type": "null"}}, required=["error"]),
]
requested = payload({"draft_id": ID, "draft_version": REVISION, "original_text": TEXT,
                     "original_text_sha256": HASH, "native_language": LANG,
                     "context_cutoff": nullable(ID),
                     "explicit_target": nullable(obj({"message_id": nullable(ID), "language": nullable(LANG)}))})
proposed = payload({"draft_id": ID, "draft_version": REVISION, "original_text_sha256": HASH,
                    "status": {"enum": ["ready", "needs_selection", "failed"]},
                    "translated_text": NULLABLE_TEXT, "target": nullable({"$ref": "#/$defs/target"}),
                    "evidence_message_ids": {"type": "array", "items": ID, "uniqueItems": True},
                    "context_version": {"type": "integer", "minimum": 0}})
proposed["properties"]["error"] = {"$ref": "#/$defs/error"}
proposed["properties"]["candidates"] = {"type": "array", "items": {"$ref": "#/$defs/target"}, "uniqueItems": True}
proposed["allOf"] = [
    status_case("ready", {"translated_text": NONBLANK, "target": ready_target}, forbidden=["error", "candidates"]),
    status_case("needs_selection", {"translated_text": {"type": "null"}, "target": {"type": "null"}}, required=["candidates"], forbidden=["error"]),
    status_case("failed", {"translated_text": {"type": "null"}, "target": {"type": "null"}}, required=["error"], forbidden=["candidates"]),
]
result = payload({"draft_id": ID, "draft_version": REVISION,
                  "outcome": {"enum": ["applied", "copied", "cancelled", "failed", "manual_required"]},
                  "reason": NULLABLE_TEXT})
types = {"chat.observed": observed, "chat.translated": translated,
         "draft.requested": requested, "draft.proposed": proposed, "draft.result": result}
schema = obj({"schema_version": {"const": "1.0"}, "type": {"enum": list(types)},
              "event_id": ID, "session_id": ID, "created_at": TIME,
              "request_id": nullable(ID), "payload": {"type": "object"}})
schema.update({"$schema": "https://json-schema.org/draft/2020-12/schema",
               "$id": "urn:mix-translation:contracts:v1:event",
               "title": "Mix Translation Event v1.0", "$defs": {"error": error, "target": target},
               "oneOf": [{"properties": {"type": {"const": name},
                                          "request_id": {"type": "null"} if name.startswith("chat.") else ID,
                                          "payload": value}} for name, value in types.items()]})
(ROOT / "event.schema.json").write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def event(kind, eid, body, request=None):
    return {"schema_version": "1.0", "type": kind, "event_id": eid, "session_id": "demo-001",
            "created_at": "2026-10-31T10:00:00+08:00", "request_id": request, "payload": body}


def chat(eid, mid, text, author, revision=1):
    return event("chat.observed", eid, {"message_id": mid, "revision": revision, "raw_text": text,
        "author_hint": author, "channel_hint": "party", "source": "fixture",
        "captured_at": "2026-10-31T10:00:00+08:00", "ocr_confidence": None})


def draft(eid, did, text, target=None, version=1, cutoff=None):
    return event("draft.requested", eid, {"draft_id": did, "draft_version": version,
        "original_text": text, "original_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "native_language": "zh-CN", "context_cutoff": cutoff, "explicit_target": target}, "request-" + did)


def proposal(eid, request, status, text, target=None, evidence=None, **extra):
    body = request["payload"]
    return event("draft.proposed", eid, {"draft_id": body["draft_id"], "draft_version": body["draft_version"],
        "original_text_sha256": body["original_text_sha256"], "status": status, "translated_text": text,
        "target": target, "evidence_message_ids": evidence or [], "context_version": 2, **extra}, request["request_id"])


a = chat("observed-a-1", "message-a", "I'm going to eat dinner.", "A")
b = chat("observed-b-1", "message-b", "お風呂に入ってきます。", "B")
meal = draft("requested-meal-1", "draft-meal", "吃完饭再一起玩。", cutoff="observed-b-1")
short = draft("requested-short-1", "draft-short", "好")
explicit = draft("requested-explicit-2", "draft-explicit", "好", {"message_id": "message-b", "language": "ja"}, version=2)
failed = draft("requested-failure-1", "draft-failure", "再见", {"message_id": None, "language": "en"})
revision = chat("observed-a-2", "message-a", "I'm going to eat lunch.", "A", revision=2)
revision["payload"]["source"] = "ocr"
revision["payload"]["ocr_confidence"] = 0.92
applied = event("draft.result", "result-meal-1", {"draft_id": "draft-meal", "draft_version": 1, "outcome": "applied", "reason": None}, meal["request_id"])
ta = {"message_id": "message-a", "author_hint": "A", "language": "en"}
tb = {"message_id": "message-b", "author_hint": "B", "language": "ja"}
inputs = [a, b, meal, short, explicit, applied, revision, revision]
outputs = [
    event("chat.translated", "translated-a-1", {"source_message_id": "message-a", "source_revision": 1, "translated_text": "我要去吃晚饭。", "target_language": "zh-CN", "detected_source_language": "en", "status": "ready"}),
    event("chat.translated", "translated-b-1", {"source_message_id": "message-b", "source_revision": 1, "translated_text": "我要去洗澡。", "target_language": "zh-CN", "detected_source_language": "ja", "status": "ready"}),
    proposal("proposed-meal-1", meal, "ready", "Let's play together after dinner.", ta, ["message-a"]),
    proposal("proposed-short-1", short, "needs_selection", None, candidates=[ta, tb]),
    proposal("proposed-explicit-2", explicit, "ready", "はい。", tb, ["message-b"]),
    proposal("proposed-failure-1", failed, "failed", None, error={"code": "MODEL_TIMEOUT", "message": "模型响应超时。"}),
    event("chat.translated", "translated-failure-1", {"source_message_id": "message-a", "source_revision": 2, "translated_text": None, "target_language": "zh-CN", "detected_source_language": "und", "status": "failed", "error": {"code": "MODEL_INVALID_JSON", "message": "模型没有返回合法 JSON。"}}),
]
(ROOT / "examples").mkdir(exist_ok=True)
for filename, rows in [("replay-input.jsonl", inputs), ("output-events.jsonl", outputs)]:
    (ROOT / "examples" / filename).write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows), encoding="utf-8")
