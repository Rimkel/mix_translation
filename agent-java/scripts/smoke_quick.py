"""Exercise the packaged mock JAR over loopback without desktop capture or API calls."""
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "interaction/src")]
from desktop_interaction.protocol import new_event, text_sha256, validate_event
from integration.service import JavaService


def call(port, path, event=None):
    client = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        data = json.dumps(event).encode("utf-8") if event else None
        client.request("POST" if event else "GET", path, data, {"Content-Type": "application/json"})
        with client.getresponse() as reply:
            assert reply.status in (200, 204), reply.status
            return json.load(reply) if reply.status == 200 else None
    finally:
        client.close()


def propose(port, session, text, language=None):
    choice = dict(message_id=None, language=language) if language else None
    request = new_event("draft.requested", session, str(uuid4()), dict(
        draft_id=str(uuid4()), draft_version=1, original_text=text, original_text_sha256=text_sha256(text),
        native_language="zh-CN", context_cutoff=None, explicit_target=choice))
    result = validate_event(call(port, "/events", request))
    assert result["type"] == "draft.proposed" and result["session_id"] == session
    assert result["request_id"] == request["request_id"]
    proposal = result["payload"]
    for field in ("draft_id", "draft_version", "original_text_sha256"):
        assert proposal[field] == request["payload"][field]
    if language:
        assert proposal["status"] == "ready"
        assert proposal["target"] == dict(message_id=None, author_hint=None, language=language)
        assert proposal["context_version"] == 0 and not proposal["evidence_message_ids"]
    return proposal


def exercise(port, quick):
    live = "test-live"
    empty = propose(port, live, "好")
    assert empty["status"] == "needs_selection" and empty["candidates"] == []
    fixture = json.loads((ROOT / "integration/fixtures/mix-ime.json").read_text(encoding="utf-8"))
    for row in fixture["messages"]:
        now = datetime.now(timezone.utc).isoformat()
        observed = dict(schema_version="1.0", type="chat.observed", event_id=str(uuid4()), request_id=None,
                        session_id=live, created_at=now, payload=dict(message_id=row["id"], revision=1,
                        raw_text=row["text"], source="ocr", author_hint=None, channel_hint=None,
                        captured_at=now, ocr_confidence=1.0))
        result = call(port, "/events", observed)
        if row["id"] == "self":
            assert result is None
        else:
            assert validate_event(result)["payload"]["status"] == "ready"
    assert propose(port, live, "吃完饭再一起玩")["target"] == dict(message_id="mia", author_hint="Mia", language="en")
    assert propose(port, live, "晚安")["target"] == dict(message_id="yuki", author_hint="ユキ", language="ja")
    ambiguous = propose(port, live, "好")
    assert ambiguous["status"] == "needs_selection" and ambiguous["translated_text"] is None
    assert [row["message_id"] for row in ambiguous["candidates"]] == ["mia", "yuki"]
    warm = []
    for _ in range(10):
        for language, expected in [("en", "Good night!"), ("ja", "おやすみなさい"), ("ko", "잘 자요!")]:
            start = perf_counter()
            assert propose(port, quick, "晚安", language)["translated_text"] == expected
            warm.append((perf_counter() - start) * 1000)
    assert not call(port, "/translations?session_id=" + quick)["events"]
    assert len(call(port, "/translations?session_id=" + live)["events"]) == 2
    return warm


def main():
    os.environ.pop("DEEPSEEK_API_KEY", None)
    os.environ["MIX_SELF_AUTHORS"] = "我"
    with TemporaryDirectory() as folder:
        started = perf_counter()
        with JavaService(Path(folder), model="mock", managed=True) as java:
            port = java.ready["port"]
            health = call(port, "/health")
            assert health["status"] == "ok" and health["instance_id"] == java.ready["instance_id"]
            ready = perf_counter()
            quick = "quick-" + health["instance_id"]
            assert propose(port, quick, "晚安", "en")["translated_text"] == "Good night!"
            first = perf_counter()
            warm = exercise(port, quick)
            print(json.dumps(dict(model="mock", cold_to_health_ms=round((ready - started) * 1000, 3),
                                  first_preview_ms=round((first - ready) * 1000, 3), warm_samples=len(warm),
                                  warm_median_ms=round(median(warm), 3), warm_max_ms=round(max(warm), 3))))


if __name__ == "__main__":
    main()
