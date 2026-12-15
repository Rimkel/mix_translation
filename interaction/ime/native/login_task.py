"""Per-user Mix login task. No password, elevation, shell or project path."""
from _ctypes import COMError
import ctypes as ct
from hashlib import sha256
from pathlib import Path
import subprocess
import time
import winreg
import xml.etree.ElementTree as ET


APP = "MixTranslationIME"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
MARKER = "Mix Translation IME / PIME login v1"
INTERACTIVE = 3
LOGON = 9
EXEC = 0


def _account_sid(user):
    # Task Scheduler can return just the local username for Principal.UserId.
    # The registered XML preserves the actual account SID.
    api = ct.WinDLL("advapi32", winmode=0x800, use_last_error=True)
    sid, domain = ct.create_string_buffer(68), ct.create_unicode_buffer(256)
    size, length, kind = ct.c_uint32(len(sid)), ct.c_uint32(len(domain)), ct.c_uint32()
    if not api.LookupAccountNameW(None, user, sid, ct.byref(size), domain, ct.byref(length),
                                  ct.byref(kind)):
        raise ct.WinError(ct.get_last_error())
    result = ct.c_wchar_p()
    if not api.ConvertSidToStringSidW(sid, ct.byref(result)):
        raise ct.WinError(ct.get_last_error())
    try:
        return result.value
    finally:
        ct.windll.kernel32.LocalFree(result)


def _value(path):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, APP)[0]
    except FileNotFoundError:
        return None


class LoginTask:
    def __init__(self, root):
        from comtypes.client import CreateObject

        self.root = root
        self.exe = root / "python/python3/pythonw.exe"
        self.script = root / "python/mix_start.py"
        self.args = subprocess.list2cmdline(["-I", "-B", str(self.script)])
        self.legacy = f'"{root / "PIMELauncher.exe"}"'
        self.service = CreateObject("Schedule.Service", dynamic=True)
        self.service.Connect()
        self.folder = self.service.GetFolder("\\")
        self.user = self.service.ConnectedDomain + "\\" + self.service.ConnectedUser
        self.sid = _account_sid(self.user)
        self.name = APP + "-" + sha256(self.user.casefold().encode()).hexdigest()[:12]

    def _read(self):
        try:
            return self.folder.GetTask(self.name)
        except COMError:
            pass
        # GetTask raises a generic automation error for both access denied
        # and file not found. Never use create-or-replace to resolve a race.
        tasks = self.folder.GetTasks(1)
        for index in range(1, tasks.Count + 1):
            task = tasks.Item(index)
            if task.Name.casefold() == self.name.casefold():
                return task
        return None

    def _owned(self, task):
        d = task.Definition
        if (d.RegistrationInfo.Description != MARKER or d.Actions.Count != 1
                or d.Triggers.Count != 1 or d.Principal.LogonType != INTERACTIVE
                or d.Principal.RunLevel != 0):
            return False
        action = d.Actions.Item(1)
        trigger = d.Triggers.Item(1)
        principal = ET.fromstring(task.Xml).findtext("{*}Principals/{*}Principal/{*}UserId")
        return (action.Type == EXEC and Path(action.Path or "") == self.exe
                and action.Arguments == self.args and Path(action.WorkingDirectory or "") == self.root
                and trigger.Type == LOGON
                and (trigger.UserId or "").casefold() in (self.user.casefold(), self.sid.casefold())
                and principal == self.sid)

    def _record(self):
        task, run = self._read(), _value(RUN)
        if (task is not None and not self._owned(task)) or run not in (None, self.legacy):
            raise RuntimeError("A different startup entry already uses this name")
        return task, run

    def status(self):
        task, run = self._record()
        flag = _value(APPROVED)
        # Never alter StartupApproved or bypass a disabled/unknown legacy entry.
        blocked = bool(run and flag is not None and (
            not isinstance(flag, bytes) or flag[:4] not in (b'\x02\0\0\0', b'\x06\0\0\0')))
        enabled = task is not None and task.Enabled and task.Definition.Triggers.Item(1).Enabled
        return dict(task=self.name if task is not None else None,
                    enabled=bool(enabled), legacy_run=bool(run), legacy_blocked=blocked,
                    last_result=task.LastTaskResult if task is not None else None,
                    last_run=str(task.LastRunTime) if task is not None else None)

    def _create(self, enabled=True):
        d = self.service.NewTask(0)
        d.RegistrationInfo.Description = MARKER
        d.Principal.UserId = self.user
        d.Principal.LogonType = INTERACTIVE
        d.Principal.RunLevel = 0
        trigger = d.Triggers.Create(LOGON)
        trigger.UserId = self.user
        action = d.Actions.Create(EXEC)
        action.Path = str(self.exe)
        action.Arguments = self.args
        action.WorkingDirectory = str(self.root)
        s = d.Settings
        s.Enabled = enabled
        s.DisallowStartIfOnBatteries = False
        s.StopIfGoingOnBatteries = False
        s.MultipleInstances = 2  # ignore additional triggers while warming up
        s.ExecutionTimeLimit = "PT2M"
        s.RestartInterval = "PT1M"
        s.RestartCount = 2
        return self.folder.RegisterTaskDefinition(self.name, d, 2, self.user, None, INTERACTIVE)

    def run(self):
        task, _ = self._record()
        if task is None or not task.Enabled or not task.Definition.Triggers.Item(1).Enabled:
            raise RuntimeError("Mix login task is missing or disabled")
        instance = task.Run(None)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            time.sleep(.25)
            if task.GetInstances(0).Count == 0:
                result = self.folder.GetTask(self.name).LastTaskResult
                if result != 0:
                    raise RuntimeError(f"Mix login task failed ({result})")
                return
        raise TimeoutError(f"Mix login task did not finish: {instance.InstanceGuid}")

    def _legacy(self, present):
        run = _value(RUN)
        if run not in (None, self.legacy):
            raise RuntimeError("Foreign login entry")
        if bool(run) == present:
            return
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as key:
            if present:
                winreg.SetValueEx(key, APP, 0, winreg.REG_SZ, self.legacy)
            else:
                winreg.DeleteValue(key, APP)

    def ensure(self, check):
        old = self.status()
        if old["legacy_blocked"] or (old["task"] and not old["enabled"]):
            raise RuntimeError("Mix login startup disabled. Check your Windows startup settings.")
        if not self.exe.is_file() or not self.script.is_file():
            raise RuntimeError("Run native_ime.ps1 Update to install Mix login support")
        created = old["task"] is None
        if created:
            self._create()
        try:
            self.run()
            check()
            # Migrate only after a successful run and independent handshake.
            self._legacy(False)
        except Exception:
            if created:
                current = self._read()
                if current is not None and self._owned(current):
                    self.folder.DeleteTask(self.name, 0)
            raise

    def remove(self):
        task, run = self._record()
        if task is not None:
            self.folder.DeleteTask(self.name, 0)
        if run:
            self._legacy(False)

    def restore(self, previous):
        task, run = self._record()
        if previous["task"] and task is None:
            self._create(previous["enabled"])
        if previous["legacy_run"] and not run:
            self._legacy(True)
