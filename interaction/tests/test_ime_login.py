"""All scheduler, Run, process, and pipe operations are replaced with doubles."""
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows native IME")


@pytest.fixture
def task(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "ime/native"))
    import login_task as module
    item = object.__new__(module.LoginTask)
    item.name, item.user, item.sid = "test", r"PC\user", "S-1-0-0"
    item.root = Path(r"C:\Program Files\MixTranslationIME")
    item.exe = item.root / "python/python3/pythonw.exe"
    item.script = item.root / "python/mix_start.py"
    item.args = subprocess.list2cmdline(["-I", "-B", str(item.script)])
    item.service, item.folder = Mock(), Mock()
    item.legacy = "legacy command"
    monkeypatch.setattr(module, "_value", lambda path: item.legacy if path == module.RUN else None)
    monkeypatch.setattr(module.winreg, "CreateKeyEx", Mock(side_effect=AssertionError))
    return item


def registered(task):
    action = SimpleNamespace(Type=0, Path=str(task.exe), Arguments=task.args,
                             WorkingDirectory=str(task.root))
    trigger = SimpleNamespace(Type=9, UserId=task.user, Enabled=True)
    data = Mock()
    data.RegistrationInfo.Description = "Mix Translation IME / PIME login v1"
    data.Principal = SimpleNamespace(UserId="user", LogonType=3, RunLevel=0)
    data.Actions.Count = data.Triggers.Count = 1
    data.Actions.Item.return_value = action
    data.Triggers.Item.return_value = trigger
    xml = ('<Task xmlns="urn:test"><Principals><Principal><UserId>' + task.sid
           + '</UserId></Principal></Principals></Task>')
    return SimpleNamespace(Definition=data, Xml=xml, Enabled=True, LastRunTime="", LastTaskResult=0)


def test_user_task_uses_interactive_logon_low_privileges_and_finite_retries(task):
    task._create()
    d = task.service.NewTask.return_value
    d.Triggers.Create.assert_called_once_with(9)
    assert d.Triggers.Create.return_value.UserId == task.user
    assert d.Principal.UserId == task.user and d.Principal.LogonType == 3 and d.Principal.RunLevel == 0
    a = d.Actions.Create.return_value
    assert Path(a.Path) == task.exe and a.Arguments == task.args and Path(a.WorkingDirectory) == task.root
    assert not d.Settings.DisallowStartIfOnBatteries and not d.Settings.StopIfGoingOnBatteries
    assert d.Settings.RestartCount == 2 and d.Settings.ExecutionTimeLimit == "PT2M"
    task.folder.RegisterTaskDefinition.assert_called_once_with(task.name, d, 2, task.user, None, 3)


@pytest.mark.parametrize("changed", ["account", "arguments", "extra", "elevated", "trigger", "path"])
def test_task_identity_allows_local_short_name_but_not_foreign_registration(task, changed):
    saved = registered(task)
    task.folder.GetTask.return_value = saved
    assert task.status()["enabled"]
    d = saved.Definition
    if changed == "account":
        saved.Xml = saved.Xml.replace(task.sid, "S-1-0-1")
    elif changed == "arguments":
        d.Actions.Item(1).Arguments = "other"
    elif changed == "extra":
        d.Actions.Count = 2
    elif changed == "elevated":
        d.Principal.RunLevel = 1
    elif changed == "trigger":
        d.Triggers.Item(1).UserId = ""
    else:
        d.Actions.Item(1).Path = "other"
    with pytest.raises(RuntimeError, match="different startup"):
        task.remove()
    task.folder.DeleteTask.assert_not_called()


@pytest.mark.parametrize("flag", [b"\x03\0\0\0", b"\x07\0\0\0", b"?", "unknown"])
def test_never_migrate_a_disabled_or_unknown_legacy_entry(task, monkeypatch, flag):
    import login_task as module
    monkeypatch.setattr(module, "_value", lambda path: task.legacy if path == module.RUN else flag)
    task._read = Mock(return_value=None)
    with pytest.raises(RuntimeError, match="disabled"):
        task.ensure(Mock())
    task.folder.RegisterTaskDefinition.assert_not_called()


def test_manual_disable_survives_repair_and_rollback(task):
    saved = registered(task)
    saved.Enabled = False
    task._read = Mock(return_value=saved)
    with pytest.raises(RuntimeError, match="disabled"):
        task.ensure(Mock())
    previous = task.status()
    task._read.return_value = None
    task.restore(previous)
    assert not task.service.NewTask.return_value.Settings.Enabled


@pytest.mark.parametrize("failure", [None, "run", "handshake"])
def test_migration_requires_real_task_and_independent_handshake(task, failure):
    task.exe = task.script = Mock()
    task.exe.is_file.return_value = True
    task._read = Mock(side_effect=[None, registered(task)])
    task._owned = Mock(return_value=True)
    flow = Mock()
    task._create, task.run, task._legacy = flow.create, flow.run, flow.legacy
    if failure:
        getattr(flow, failure).side_effect = RuntimeError("test")
        with pytest.raises(RuntimeError, match="test"):
            task.ensure(flow.handshake)
        flow.legacy.assert_not_called()
        task.folder.DeleteTask.assert_called_once_with(task.name, 0)
    else:
        task.ensure(flow.handshake)
        assert flow.mock_calls == [call.create(), call.run(), call.handshake(), call.legacy(False)]


@pytest.fixture
def boot(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "ime/native"))
    import mix_start
    monkeypatch.setattr(mix_start.ct.windll.shell32, "IsUserAnAdmin", lambda: False)
    for name in ("pipe_ready", "launch", "check"):
        monkeypatch.setattr(mix_start, name, Mock())
    monkeypatch.setattr(mix_start.time, "sleep", Mock())
    return mix_start


def test_login_starts_once_then_rechecks_existing_pipe_after_a_stalled_handshake(boot):
    boot.pipe_ready.side_effect = [False, False, True, True]
    boot.check.side_effect = [subprocess.TimeoutExpired("probe", 15), None]
    boot.start("root")
    boot.launch.assert_called_once_with("root")
    assert boot.check.call_count == 2


def test_broken_backend_has_bounded_login_retries(boot):
    boot.pipe_ready.return_value = True
    boot.check.side_effect = subprocess.CalledProcessError(1, "check")
    with pytest.raises(subprocess.CalledProcessError):
        boot.start("root")
    boot.launch.assert_not_called()
    assert boot.check.call_count == 3


def test_login_never_runs_as_admin(boot, monkeypatch):
    monkeypatch.setattr(boot.ct.windll.shell32, "IsUserAnAdmin", lambda: True)
    with pytest.raises(RuntimeError, match="desktop user"):
        boot.start("root")
    boot.launch.assert_not_called()
    boot.check.assert_not_called()
