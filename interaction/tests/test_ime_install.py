"""Never write to the live TSF catalog, Run key or installation directory."""
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock
import sys
import json

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows native IME installer")
HERE = Path(__file__).resolve().parents[1]


@pytest.fixture
def tools(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE / "ime/native"))
    import manage
    for op in ("elevate", "warmup", "start", "launcher_check", "set_startup", "wait_for_pipe"):
        monkeypatch.setattr(manage, op, Mock())
    monkeypatch.setattr(manage, "pipe_ready", lambda: False)
    monkeypatch.setattr(manage, "startup", lambda: login())
    monkeypatch.setattr(manage.tsf, "enable", Mock())
    monkeypatch.setattr(manage.tsf, "disable", Mock())
    monkeypatch.setattr(manage.tsf, "invalidate_cache", Mock())
    monkeypatch.setattr(manage.time, "sleep", Mock())
    return manage


def state(**changes):
    return dict(dict(registered=True, enumerated=True, enabled=True,
                     user_enabled=True, keyboard=True, active=False, foreign_profiles=[]), **changes)


def login(**changes):
    return dict(dict(task=None, enabled=False, legacy_run=False, legacy_blocked=False), **changes)


def test_partial_desktop_refresh_is_reported_explicitly(tools, monkeypatch, capsys):
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    monkeypatch.setattr(tools.subprocess, "run", Mock())
    monkeypatch.setattr(tools, "fresh_status", lambda: state(enabled=False))
    assert tools.check() is False
    assert "has not enabled" in capsys.readouterr().out
    monkeypatch.setattr(tools, "fresh_status", lambda: state())
    assert tools.check() is True
    monkeypatch.setattr(tools, "fresh_status", lambda: state(user_enabled=False))
    with pytest.raises(RuntimeError, match="Not enabled"):
        tools.check()


def test_repair_uses_machine_step_only_for_legacy_install(tools, monkeypatch):
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    monkeypatch.setattr(tools, "check", Mock(return_value=True))
    monkeypatch.setattr(tools, "fresh_status", lambda: state(machine_enabled=False, enabled=False))
    assert tools.repair()
    tools.elevate.assert_called_once_with("repair")
    tools.tsf.invalidate_cache.assert_called_once()
    monkeypatch.setattr(tools, "fresh_status", lambda: state(machine_enabled=True))
    assert tools.repair()
    tools.elevate.assert_called_once()
    tools.tsf.enable.assert_not_called()
    assert [c.args for c in tools.set_startup.call_args_list] == [(True,), (True,)]


def test_install_adds_user_layout_even_if_tsf_inherits_machine_enablement(tools, monkeypatch):
    monkeypatch.setattr(tools.machine, "require_clean", Mock())
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    monkeypatch.setattr(tools.package, "build", lambda: "manifest")
    monkeypatch.setattr(tools, "fresh_status", lambda: state(machine_enabled=True))
    monkeypatch.setattr(tools, "check", Mock(return_value=False))
    assert tools.install() is False
    tools.elevate.assert_called_once_with("install", "manifest")
    tools.tsf.enable.assert_called_once_with()
    tools.set_startup.assert_called_once_with(True)
    tools.tsf.disable.assert_not_called()


@pytest.mark.parametrize("foreign", [False, True])
def test_machine_repair_rechecks_ownership_before_changing_only_mix(tools, monkeypatch, foreign):
    machine, tsf = tools.machine, tools.tsf
    api = Mock(spec=tsf._Tsf)
    verify = Mock()
    monkeypatch.setattr(machine, "check_owner", lambda: {"payload": "digest"})
    monkeypatch.setattr(machine.package, "verify", verify)
    monkeypatch.setattr(machine, "com_path", lambda arch: str(machine.ROOT / arch / "PIMETextService.dll"))
    monkeypatch.setattr(tsf, "_api", lambda: nullcontext(api))
    monkeypatch.setattr(tsf, "_status", lambda _: state(
        categories=tsf.CATEGORIES, machine_enabled=False, foreign_profiles=["other"] if foreign else []))
    monkeypatch.setattr(tsf, "machine_enabled", lambda: True)
    if foreign:
        with pytest.raises(RuntimeError, match="dedicated Mix"):
            machine.repair()
        api.enable_machine_profile.assert_not_called()
    else:
        machine.repair()
        api.enable_machine_profile.assert_called_once_with()
    verify.assert_called_once_with(machine.ROOT / "payload", "digest")
    api.unregister_profile.assert_not_called()
    api.register_profile.assert_not_called()
    api.refresh_user.assert_not_called()


@pytest.mark.parametrize("changes", [dict(user_enabled=False), dict(foreign_profiles=["unknown"]),
                                      dict(registered=False), dict(machine_enabled=None)])
def test_repair_leaves_disabled_and_unowned_profiles_alone(tools, monkeypatch, changes):
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    monkeypatch.setattr(tools, "fresh_status", lambda: state(**dict({"machine_enabled": False}, **changes)))
    with pytest.raises(RuntimeError):
        tools.repair()
    tools.elevate.assert_not_called()
    tools.start.assert_not_called()


def test_desktop_waits_for_fresh_process_not_local_activation(tools, monkeypatch):
    statuses = Mock(side_effect=[state(enabled=False), state(enabled=False), state()])
    monkeypatch.setattr(tools, "fresh_status", statuses)
    assert tools.wait_for_desktop()["enabled"]
    assert statuses.call_count == 3


@pytest.mark.parametrize("language", [0x0409, 0x0804])
def test_switch_only_changes_current_language_if_needed(tools, monkeypatch, language):
    import switch_profile
    tsf = tools.tsf
    api = Mock(clsid="mix", profile="profile", profiles="profiles")
    monkeypatch.setattr(tsf, "_api", lambda: nullcontext(api))
    monkeypatch.setattr(tsf, "_status", lambda _: state(active=True))
    monkeypatch.setattr(tsf, "_system_dll", lambda _: "ole")
    monkeypatch.setattr(tsf, "_create", lambda *args: nullcontext("language"))
    calls = []

    def invoke(obj, slot, *args):
        calls.append((obj, slot))
        if slot == 10:
            args[1].contents.langid = language
        elif slot == 14:
            assert args[0].value == tsf.LANGID
        elif slot == 3:
            assert args[1].value == tsf.LANGID and args[-1].value == 0x20000000
        return 0

    monkeypatch.setattr(tsf, "_call", invoke)
    api.user_enabled.return_value = False
    assert "skipped" in switch_profile.select_profile() and not calls
    api.user_enabled.return_value = True
    assert switch_profile.select_profile()["local_active"]
    expected = [("language", 14)] if language != tsf.LANGID else []
    assert calls == [("profiles", 10), *expected, ("profiles", 3)]
    tsf.enable.assert_not_called()


def test_switch_does_not_start_launcher_as_administrator(tools, monkeypatch):
    import switch_profile
    monkeypatch.setattr(switch_profile.ct.windll.shell32, "IsUserAnAdmin", lambda: True)
    with pytest.raises(RuntimeError, match="normal PowerShell"):
        switch_profile.main()
    tools.start.assert_not_called()


@pytest.mark.parametrize("changes", [dict(active=True), dict(foreign_profiles=["another"])])
def test_active_and_shared_removal_is_refused(tools, monkeypatch, changes):
    monkeypatch.setattr(tools.tsf, "status", lambda: state(**changes))
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    with pytest.raises(RuntimeError):
        tools.uninstall()
    tools.tsf.disable.assert_not_called()
    tools.elevate.assert_not_called()
    tools.set_startup.assert_not_called()


def test_install_refuses_to_reuse_another_launcher(tools, monkeypatch):
    monkeypatch.setattr(tools.machine, "require_clean", Mock())
    monkeypatch.setattr(tools, "pipe_ready", lambda: True)
    with pytest.raises(RuntimeError, match="shared"):
        tools.install()
    tools.elevate.assert_not_called()


def test_foreign_com_is_never_removed(tools, monkeypatch):
    monkeypatch.setattr(tools.machine, "com_path", lambda arch: r"D:\Other\PIMETextService.dll")
    delete = Mock()
    monkeypatch.setattr(tools.machine.winreg, "DeleteKeyEx", delete)
    with pytest.raises(RuntimeError, match="owner"):
        tools.machine.remove_com("x86")
    delete.assert_not_called()


def test_cancelled_removal_reenables_only_our_previous_user_state(tools, monkeypatch):
    monkeypatch.setattr(tools.tsf, "status", lambda: state())
    monkeypatch.setattr(tools, "fresh_status", lambda: state())
    monkeypatch.setattr(tools, "startup", lambda: login(legacy_run=True))
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    monkeypatch.setattr(tools, "ROOT", HERE)
    tools.elevate.side_effect = RuntimeError("cancelled")
    with pytest.raises(RuntimeError, match="cancelled"):
        tools.uninstall()
    tools.tsf.disable.assert_called_once()
    tools.tsf.enable.assert_called_once()
    assert [call.args for call in tools.set_startup.call_args_list] == [
        (False,), (True, login(legacy_run=True))]
    tools.start.assert_not_called()


def test_another_startup_entry_blocks_removal_before_disabling_ime(tools, monkeypatch):
    monkeypatch.setattr(tools.tsf, "status", lambda: state())
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    monkeypatch.setattr(tools, "startup", Mock(side_effect=RuntimeError("Foreign startup")))
    with pytest.raises(RuntimeError, match="startup"):
        tools.uninstall()
    tools.tsf.disable.assert_not_called()
    tools.elevate.assert_not_called()


def test_cached_package_has_one_profile_and_no_portable_bridge(tools):
    pkg = tools.package
    file = pkg.CACHE / "mix-manifest.json"
    if not file.is_file():
        pytest.skip("Run native_ime.ps1 Build for the native payload checks")
    items = json.loads(file.read_text("utf-8"))
    assert all(items[k] == expected for k, expected in pkg.SIGNED.items())
    assert items[pkg.BRANDING] == pkg.digest(pkg.CACHE / pkg.BRANDING)
    assert items[pkg.EDITOR] == pkg.digest(pkg.CACHE / pkg.EDITOR)
    assert [k for k in items if k.endswith("/ime.json")] == [pkg.PLUGIN + "/ime.json"]
    assert all(not any(part in k for part in ("ime_pilot.py", "uia_adapter.py", "worker.py",
                                              ".userdb", "profile/")) for k in items)
    assert {"focus.py", "caret_geometry.py", "candidate_window.py", "gdiplus_hud.py",
            *pkg.MODE_ICONS} <= set(pkg.PLUGIN_SOURCES)
    for name in pkg.PLUGIN_SOURCES:
        assert items[pkg.PLUGIN + "/" + name] == pkg.digest(HERE / "ime/pime" / name)
    assert items["python/server.py"] == pkg.digest(HERE / "ime/native/server.py")
    assert items["python/mix_start.py"] == pkg.digest(HERE / "ime/native/mix_start.py")
    assert "python/python3/pythonw.exe" in items
    assert tools.mix_start.LAUNCHER_HASH == pkg.SIGNED["PIMELauncher.exe"]
    assert tools.mix_start.PROFILE == tools.tsf.PROFILE
    assert items[pkg.PLUGIN + "/ime_draft.py"] == pkg.digest(HERE / "src/desktop_interaction/ime_draft.py")
    assert items[pkg.PLUGIN + "/protocol.py"] == pkg.digest(HERE / "src/desktop_interaction/protocol.py")


def test_update_restarts_own_launcher_when_uac_is_cancelled(tools, monkeypatch):
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    monkeypatch.setattr(tools.tsf, "status", lambda: state())
    monkeypatch.setattr(tools, "pipe_ready", lambda: True)
    monkeypatch.setattr(tools, "stop_launcher", Mock())
    monkeypatch.setattr(tools.package, "build", lambda: "new-digest")
    tools.elevate.side_effect = RuntimeError("cancelled")
    with pytest.raises(RuntimeError, match="cancelled"):
        tools.update()
    tools.stop_launcher.assert_called_once()
    tools.start.assert_called_once()
    tools.elevate.assert_called_once_with("update", "new-digest")
    tools.set_startup.assert_not_called()


@pytest.mark.parametrize("options,expected", [
    (login(legacy_run=True), True),
    (login(task="Mix", enabled=True), True),
    (login(task="Mix", enabled=False), False),
    (login(legacy_run=True, legacy_blocked=True), False),
    (login(), False),
])
def test_update_with_missing_backend_migrates_only_enabled_entries(tools, monkeypatch, options, expected):
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    monkeypatch.setattr(tools.tsf, "status", lambda: state())
    monkeypatch.setattr(tools, "startup", lambda: options)
    monkeypatch.setattr(tools.package, "build", lambda: "manifest")
    monkeypatch.setattr(tools, "check", Mock())
    tools.update()
    tools.elevate.assert_called_once_with("update", "manifest")
    assert tools.set_startup.called == tools.check.called == expected
    tools.start.assert_not_called()
    tools.tsf.enable.assert_not_called()


def test_new_login_failure_restores_current_session_after_update(tools, monkeypatch):
    monkeypatch.setattr(tools.machine, "check_owner", Mock())
    monkeypatch.setattr(tools.tsf, "status", lambda: state())
    monkeypatch.setattr(tools, "startup", lambda: login(legacy_run=True))
    monkeypatch.setattr(tools.package, "build", lambda: "manifest")
    tools.set_startup.side_effect = RuntimeError("login failed")
    with pytest.raises(RuntimeError, match="login failed"):
        tools.update()
    tools.start.assert_called_once()


def test_verification_host_has_no_input_injection_or_send_action(tools):
    code = (HERE / "verification/e/MixEditor.cs").read_text("utf-8")
    assert '0x10000001' in code and '0x20000001' not in code
    assert tools.tsf.CLSID.strip("{}") in code and tools.tsf.PROFILE.strip("{}") in code
    assert "RICHEDIT50W" in code and "GetWindowTextLengthW" in code
    assert all(term not in code for term in (
        "SendInput", "SendKeys", "PostMessage", "SetWindowText", "WM_SETTEXT",
        "Let's play", "Clipboard.", "SetDefault", "SetWindowsHookEx"))


def test_focus_history_rejects_transition_during_lookup(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE / "ime/pime"))
    import focus
    monitor = object.__new__(focus.FocusHistory)
    monitor.started, monitor.thread, monitor.epoch = Mock(), Mock(), 7
    monitor.started.is_set.return_value = monitor.thread.is_alive.return_value = True
    monkeypatch.setattr(focus, "focused_editor", lambda: focus.InputTarget(1, 2, 3, False))
    assert monitor.snapshot() == focus.InputTarget(1, 2, 3, False, 7)

    def changed():
        monitor.epoch += 1
        return focus.InputTarget(1, 2, 3, True)

    monkeypatch.setattr(focus, "focused_editor", changed)
    assert monitor.snapshot() is None
    monitor.thread.is_alive.return_value = False
    monkeypatch.setattr(focus, "focused_editor", lambda: pytest.fail("monitor not running"))
    assert monitor.snapshot() is None


@pytest.mark.parametrize("control,child", [
    ("Chrome_RenderWidgetHostHWND", True),
    ("Chrome_WidgetWin_1", False),
    ("Qt51514QWindowIcon", False),
    ("WebViewHost", True),
    ("Unknown", False),
])
def test_custom_controls_need_no_app_registration_or_image_access(monkeypatch, control, child):
    monkeypatch.syspath_prepend(str(HERE / "ime/pime"))
    import focus
    result = focus.input_target(1, 2, 3 if child else 1, control, 0x820, 2)
    assert result == focus.InputTarget(1, 2, 3 if child else 1, True)


@pytest.mark.parametrize("control", ["Edit", "RichEdit20W", "RichEditD2DPT", "RICHEDIT50W"])
@pytest.mark.parametrize("style", [0x20, 0x800])
def test_sensitive_or_readonly_native_edit_never_enters_rime(monkeypatch, control, style):
    monkeypatch.syspath_prepend(str(HERE / "ime/pime"))
    import focus
    assert focus.input_target(1, 2, 3, control, style, 2) is None


@pytest.mark.parametrize("control", ["Edit", "RICHEDIT50W", "RichEditD2DPT", "Custom"])
def test_translation_requires_same_process_and_complete_focus(monkeypatch, control):
    monkeypatch.syspath_prepend(str(HERE / "ime/pime"))
    import focus
    assert focus.input_target(1, 2, 3, control, 0, 2).allow_translation
    assert not focus.input_target(1, 2, 3, control, 0, 42).allow_translation
    assert focus.input_target(1, 2, 0, control, 0, 2) is None
    assert focus.input_target(1, 2, 3, control, 0, 0) is None
