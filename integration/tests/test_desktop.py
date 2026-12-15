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


@pytest.mark.parametrize("bad", ["Ctrl+A", "Ctrl+V", "Alt+F4", "Ctrl+F4", "Ctrl+Alt+F4", "Ctrl+F12",
                                 "Win+V", "Ctrl+Enter", "Ctrl+Alt+O", "Shift+F7", ""])
def test_unsafe_or_duplicate_keys(bad):
    with pytest.raises(ValueError):
        validated(dict(defaults(), hotkeys=dict(api.KEYS, toggle=bad)))


class Registry:
    def __init__(self):
        self.keys = {}
        self.denied = None

    def RegisterHotKey(self, hwnd, ident, flags, vk):
        assert flags & 0x4000
        if vk == self.denied:
            return False
        assert ident not in self.keys
        self.keys[ident] = (flags, vk)
        return True

    def UnregisterHotKey(self, hwnd, ident):
        del self.keys[ident]


def test_register_rollback_swap_and_disable():
    from integration.hotkeys import Shortcuts
    registry = Registry()
    keys = Shortcuts(print, registry)
    keys.change(api.KEYS)
    initial = dict(registry.keys)
    registry.denied = ord("J")
    with pytest.raises(ValueError):
        keys.change(dict(api.KEYS, hide="Ctrl+Alt+J", session="Ctrl+Alt+V"))
    assert registry.keys == initial
    with pytest.raises(OSError):
        keys.change(dict(api.KEYS, hide="Ctrl+Alt+I"), lambda: (_ for _ in ()).throw(OSError()))
    assert registry.keys == initial
    keys.change(dict(api.KEYS, hide="", session="Ctrl+Alt+R", reselect="Ctrl+Alt+O"))
    assert len(registry.keys) == 2
    keys.close()
    assert not registry.keys


def test_settings_record_and_save_never_starts_service(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from PySide6.QtTest import QTest
    from integration.tray import Desktop
    from unittest.mock import Mock
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("integration.settings_window.ROOT", tmp_path)
    app = QApplication.instance() or QApplication([])
    engine, store = manager.Engine(tmp_path), Settings(tmp_path)
    ui = Desktop(app, Mock(), engine, store, True)
    ui.keys.user = Registry()
    ui.show_settings()
    window = ui.window
    try:
        assert window.isVisible()
        window.set_target("ko")
        field = window.fields["toggle"]
        QTest.keyClick(field, Qt.Key_F6, Qt.ControlModifier | Qt.ShiftModifier)
        assert field.text() == "Ctrl+Shift+F6"
        QTest.keyClick(window.fields["hide"], Qt.Key_Backspace)
        window.save()
        saved = Settings(tmp_path).data
        assert saved["target"] == "ko" and saved["hotkeys"]["toggle"] == "Ctrl+Shift+F6"
        assert saved["hotkeys"]["hide"] == ""
        ui.keys.user.denied = ord("J")
        window.fields["session"].setText("Ctrl+Alt+J")
        window.save()
        assert "占用" in window.feedback.text()
        assert Settings(tmp_path).data == saved
        assert engine.worker is None and ui.smart is None
    finally:
        window.close()
        ui.close()
        engine.close()
