"""Manager lifecycle against the real mock JAR. Never touch the installed profile."""
from http.client import HTTPConnection
import json
import shutil
import threading
import time
from uuid import uuid4

import pytest

from desktop_interaction.protocol import new_event, text_sha256, validate_event
from integration import manager
from integration.native_session import native_session
from integration.service import JavaService


def wait_for(engine, expected, timeout=35):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        status = engine.status()
        if status["state"] == expected:
            return status
        if expected == "ready" and status["state"] == "failed":
            pytest.fail(status["message"])
        time.sleep(.02)
    pytest.fail(f"Expected {expected}, got {engine.status()}")


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    profile = tmp_path / "MixTranslationIME"
    profile.mkdir()
    return profile


@pytest.fixture
def managed(isolated, monkeypatch):
    if not shutil.which("java") or not (manager.BASE / "agent-java/target/agent-java-0.1.0.jar").is_file():
        pytest.skip("Build agent-java with Java 21 first")
    children = []

    def track_service(*args, **kwargs):
        service = JavaService(*args, **kwargs)
        children.append(service)
        return service

    monkeypatch.setattr(manager, "JavaService", track_service)
    engine = manager.Engine(isolated, model="mock")
    marker = isolated / "java-session.json"
    try:
        yield engine, children, marker
    finally:
        engine.close()
        assert all(child.process is None or child.process.poll() is not None for child in children)
        assert not marker.exists()
        assert not list(isolated.glob("service-*"))


def draft(instance):
    event = new_event("draft.requested", "quick-" + instance, str(uuid4()), dict(
        draft_id=str(uuid4()), draft_version=1, original_text="晚安", original_text_sha256=text_sha256("晚安"),
        native_language="zh-CN", context_cutoff=None, explicit_target=dict(message_id=None, language="en")))
    return json.dumps(event).encode("utf-8")


def test_pending_preview_and_active_session_extend_idle_deadline(managed, monkeypatch):
    engine, children, marker = managed
    engine.prepare()
    instance = wait_for(engine, "ready")["instance_id"]
    java, = children
    assert json.loads(marker.read_bytes())["instance_id"] == instance

    # Advance only the manager's clock. Wait for its actual worker to check
    # the lease at each point instead of sleeping for the full preview lifetime.
    start = time.monotonic()

    def advance(seconds):
        checked = threading.Event()

        def now():
            if threading.current_thread() is engine.worker:
                checked.set()
            return start + seconds

        monkeypatch.setattr(manager, "monotonic", now)
        assert checked.wait(3)
        assert engine.status()["state"] == "ready"
        assert java.process.poll() is None

    monkeypatch.setattr(engine, "idle", 5)
    monkeypatch.setattr(engine, "deadline", start + 5)
    engine.prepare()
    assert engine.deadline >= start + 65
    connection = HTTPConnection("127.0.0.1", java.ready["port"], timeout=5)
    body = draft(instance)
    try:
        connection.putrequest("POST", "/events")
        connection.putheader("Content-Type", "application/json")
        connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body[:-1])
        advance(34)  # The loopback request is still waiting for its last byte.
        connection.send(body[-1:])
        with connection.getresponse() as response:
            assert response.status == 200
            assert validate_event(json.load(response))["payload"]["translated_text"] == "Good night!"
    finally:
        connection.close()
    advance(63)  # 29 seconds into the simulated confirmation window.
    monkeypatch.setattr(engine, "deadline", start + 64)
    engine.keep_alive()
    advance(67)
    assert engine.ensure_service()["instance_id"] == instance
    advance(71)
    monkeypatch.setattr(engine, "deadline", start + 70)
    assert wait_for(engine, "idle", timeout=8)["instance_id"] is None
    assert java.process.poll() is not None
    assert not marker.exists()
    assert len(children) == 1


def test_live_legacy_lease_is_untouched_then_stale_marker_can_be_replaced(managed, tmp_path, monkeypatch):
    engine, children, marker = managed
    with JavaService(tmp_path / "legacy", model="mock", managed=True) as legacy:
        with native_session(legacy, "manual-live", "zh-CN", "mock", enabled=True):
            original = marker.read_bytes()
            engine.prepare()
            failure = wait_for(engine, "failed")
            assert "其他启动器" in failure["message"] and failure["instance_id"] is None
            assert marker.read_bytes() == original
            assert all(child.process.poll() is not None for child in children)
            manager.check_health(legacy)
            # Both entry points respect the backoff after losing the lease.
            monkeypatch.setattr(engine, "retry", time.monotonic() + 60)
            attempts = len(children)
            engine.prepare()
            with pytest.raises(RuntimeError):
                engine.ensure_service()
            assert len(children) == attempts and engine.status()["state"] == "failed"
        marker.write_bytes(original)  # Simulate an old unleased JSON file after a crash.
        monkeypatch.setattr(engine, "retry", 0)
        assert engine.ensure_service() is None
        instance = wait_for(engine, "ready")["instance_id"]
        assert instance != legacy.ready["instance_id"]
        assert json.loads(marker.read_bytes())["session_id"] == "quick-" + instance
        engine.close()
        assert not marker.exists()
        manager.check_health(legacy)


def test_java_crash_revokes_lease_and_retry_rejects_old_instance(managed, monkeypatch):
    engine, children, marker = managed
    engine.prepare()
    old = wait_for(engine, "ready")["instance_id"]
    crashed, = children
    crashed.process.kill()  # Only the exact child created by this test.
    crashed.process.wait(timeout=5)
    assert wait_for(engine, "failed", timeout=8)["instance_id"] is None
    assert not marker.exists()
    monkeypatch.setattr(engine, "retry", 0)
    engine.prepare()
    fresh = wait_for(engine, "ready")["instance_id"]
    assert fresh != old and json.loads(marker.read_bytes())["instance_id"] == fresh
    connection = HTTPConnection("127.0.0.1", children[-1].ready["port"], timeout=5)
    try:
        connection.request("POST", "/events", draft(old), {"Content-Type": "application/json"})
        with connection.getresponse() as response:
            assert response.status == 409
            assert json.load(response)["error"]["code"] == "instance_changed"
    finally:
        connection.close()
    engine.close()
    engine.prepare()
    assert engine.status()["state"] == "stopped"
    assert len(children) == 2


def test_shutdown_before_first_request_is_terminal(isolated):
    engine = manager.Engine(isolated, model="mock")
    engine.close()
    engine.prepare()
    assert engine.worker is None and engine.status()["state"] == "stopped"
    with pytest.raises(RuntimeError):
        engine.ensure_service()
    assert not list(isolated.iterdir())
