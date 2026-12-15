"""UTF-8 JSONL v1 envelope. Public contracts are deliberately not modified."""
import json
import uuid
from datetime import datetime


def timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def validate_timestamp(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"timestamp must include a timezone: {value!r}")
    return value


def event(payload: dict, session_id: str) -> dict:
    validate_timestamp(payload["captured_at"])
    return {
        "schema_version": "1.0", "type": "chat.observed",
        "event_id": str(uuid.uuid4()), "session_id": session_id,
        "created_at": timestamp(), "request_id": None, "payload": payload,
    }


def write_jsonl(stream, value: dict) -> None:
    stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
    stream.flush()
