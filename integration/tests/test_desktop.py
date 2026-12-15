import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from integration import manager
from integration.desktop_ipc import api, validate
from integration.desktop_settings import Settings, defaults, validated
from integration.service import stop_process

WINDOWS = pytest.mark.skipif(os.name != "nt", reason="native Windows transport")


def wait_until(fn, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := fn():
            return result
        time.sleep(.04)
    raise AssertionError("timeout")


@WINDOWS
def test_instanceless_prepare_does_not_use_missing_credentials(tmp_path):
    engine = manager.Engine(tmp_path, key=lambda: None)
    engine.prepare()
    wait_until(lambda: engine.status()["state"] == "failed")
    assert "密钥" in engine.status()["message"]
    engine.close()
    assert not list(tmp_path.iterdir())


@WINDOWS
def test_manager_cold_concurrent_and_shutdown(tmp_path, monkeypatch):
    if not shutil.which("java") or not (manager.BASE / "agent-java/target/agent-java-0.1.0.jar").exists():
        pytest.skip("build Java first")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    profile = tmp_path / "MixTranslationIME"
    cmd = [sys.executable, "-I", "-B", str(manager.BASE / "integration/manager.py"), "--test-mock"]
    env = dict(os.environ)
    monkeypatch.setenv("LOCALAPPDATA", str(profile))
    with subprocess.Popen(cmd, env=env) as proc:
        try:
            wait_until(lambda: api.snapshot()["state"] == "idle" or proc.poll() is not None)
            assert proc.poll() is None
            assert not (profile / "java-session.json").exists()
            assert subprocess.run(cmd, timeout=8, env=env).returncode == 0
            with ThreadPoolExecutor(max_workers=6) as pool:
                states = list(pool.map(lambda _: api.prepare(), range(6)))
            active = json.loads((profile / "java-session.json").read_text("utf-8"))
            assert {v["instance_id"] for v in states} == {active["instance_id"]}
            assert active["session_id"] == "quick-" + active["instance_id"]
            assert active["model"] == "mock" and not api.snapshot()["smart"]
            assert len(list(profile.glob("service-*/java-ready.json"))) == 1
            assert not list(profile.rglob("*.log"))
            print("Managed cold Java startup (ms)", states[0]["started_ms"])
            api.request(profile, "exit")
            assert proc.wait(timeout=12) == 0
            assert not (profile / "java-session.json").exists()
            assert api.snapshot()["state"] == "stopped"
        finally:
            stop_process(proc)


@pytest.mark.parametrize("row", [
    {"action": "prepare", "version": 2},
    {"action": "prepare", "version": True},
    {"action": "prepare", "version": 1, "text": "晚安"},
    {"action": "execute", "version": 1},
    {"action": "language", "version": 1, "target": "es"},
    {"action": "settings", "version": 1, "path": "unsafe"},
])
def test_strict_control_envelope(row):
    with pytest.raises(ValueError):
        validate(row)


def test_language_restarts_and_atomic_failure(tmp_path, monkeypatch):
    store = Settings(tmp_path)
    assert store.data == defaults()
    for target in ("ja", "ko"):
        store.save(dict(store.data, target=target))
        assert Settings(tmp_path).data["target"] == target
    with pytest.raises(ValueError):
        store.save(dict(store.data, target="ru"))
    monkeypatch.setattr(os, "replace", lambda *_: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError):
        store.save(dict(store.data, target="en"))
    assert store.data["target"] == Settings(tmp_path).data["target"] == "ko"
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("raw", ["!", "null", "[]", '{"version":0}', "x" * 8193])
def test_corrupt_preferences_safe(tmp_path, raw):
    (tmp_path / "settings.json").write_text(raw)
    store = Settings(tmp_path)
    assert store.warning and store.data["target"] == "en"
    assert not store.data["login"] and store.data["hotkeys"] == api.KEYS
