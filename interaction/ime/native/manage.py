"""User half of an isolated PIME installation. Launch from a normal user shell."""
import argparse
import ctypes as ct
from _ctypes import COMError
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if __package__:
    from . import login_task, machine, mix_start, package, tsf
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import machine
    import login_task
    import mix_start
    import package
    import tsf


HERE = Path(__file__).resolve().parent
ROOT = machine.ROOT
LAUNCHER = ROOT / "PIMELauncher.exe"
PIPE = mix_start.pipe_name()


def startup():
    return login_task.LoginTask(ROOT).status()


def set_startup(wanted, previous=None):
    task = login_task.LoginTask(ROOT)
    if not wanted:
        task.remove()
    elif previous is not None:
        task.restore(previous)
    else:
        files = machine.check_owner()
        for name in ("python/mix_start.py", "python/python3/pythonw.exe"):
            if name not in files:
                raise RuntimeError("Run native_ime.ps1 Update to install Mix login support")
            package.verify(ROOT / name, files[name])
        task.ensure(launcher_check)


def pipe_ready():
    return mix_start.pipe_ready()


def launcher_check():
    if not pipe_ready():
        raise RuntimeError("PIMELauncher unavailable. Run native_ime.ps1 Start.")
    mix_start.check(ROOT)


def status():
    result = tsf.status()
    result["com"] = {key: machine.com_path(key) for key in machine.VIEWS}
    try:
        info = startup()
        result["login"] = info
        result["startup"] = info["enabled"] or (info["legacy_run"] and not info["legacy_blocked"])
    except (OSError, ImportError, RuntimeError, COMError) as error:
        result["login"] = {"error": str(error)}
        result["startup"] = None
    result["pipe"] = pipe_ready()
    result["owned"] = (ROOT / machine.OWNER).is_file()
    return result


def fresh_status():
    return json.loads(subprocess.check_output([sys.executable, "-B", str(HERE / "tsf.py")],
                                              timeout=15))


def elevate(action, manifest=None):
    # Administrator privileges are confined to the machine-side installer.
    # The launcher and input service run with the original desktop token.
    args = [sys._base_executable, "-I", "-B", "-X", "utf8", str(HERE / "machine.py"), action]
    if manifest:
        args.extend(["--digest", manifest])
    cmd = ("$ErrorActionPreference='Stop'; "
           "$p = Start-Process -FilePath $env:MIX_SETUP_PYTHON -ArgumentList $env:MIX_SETUP_ARGS "
           "-Wait -Verb RunAs -PassThru -WindowStyle Hidden; exit $p.ExitCode")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, MIX_SETUP_PYTHON=args[0], MIX_SETUP_ARGS=subprocess.list2cmdline(args[1:]))
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", cmd], env=env)
    if result.returncode:
        raise RuntimeError(f"Windows administrator step failed ({result.returncode}). Check Status.")


def wait_for_pipe(started):
    for _ in range(80):
        if pipe_ready() == started:
            return
        time.sleep(.1)
    raise RuntimeError("PIME launcher did not reach the requested state")


def start():
    machine.check_owner()
    mix_start.start(ROOT)


def warmup(root):
    res = subprocess.check_output([str(root / "python/python3/python.exe"), "-B", "-X", "utf8",
                                   str(root / "python/server.py"), "--warmup"],
                                  cwd=root / "python", timeout=90)
    info = json.loads(res)
    if info["schema"] != "pinyin_simp" or info["bits"] != 32:
        raise RuntimeError("Wrong dictionary or architecture")
    print(json.dumps(info), flush=True)


def wait_for_desktop():
    # An interface from the installing process can reflect only its own
    # activation. Observe from a fresh, non-activating process each time.
    for attempt in range(9):
        result = fresh_status()
        if result["enabled"] or not result["user_enabled"] or attempt == 8:
            return result
        time.sleep(.5)


def repair():
    machine.check_owner()
    state = fresh_status()
    if (not state["registered"] or state["foreign_profiles"]
            or state["machine_enabled"] is None or not state["user_enabled"]):
        raise RuntimeError("Verify the registration and user enablement first.")
    if not state["machine_enabled"]:
        print("Enabling Mix at machine level. No default keyboard selection.", flush=True)
        elevate("repair")
        tsf.invalidate_cache()
    start()
    set_startup(True)
    return check()


def check():
    machine.check_owner()
    for python in [sys.executable, str(ROOT / "python/python3/python.exe")]:
        subprocess.run([python, "-B", "-X", "utf8", str(HERE / "check.py")], check=True)
    launcher_check()
    result = wait_for_desktop()
    if not all(result[k] for k in ("registered", "enumerated", "user_enabled", "keyboard")):
        raise RuntimeError(f"Not enabled in desktop TSF catalog: {result}")
    print("Both COM servers, launcher and current user TSF profile verified.")
    if not result["enabled"]:
        if result.get("machine_enabled") is False:
            print("Mix machine profile disabled. Run native_ime.ps1 Repair.")
        else:
            print("Desktop TSF has not enabled Mix. Run native_ime.ps1 Status for diagnostics.")
        return False
    print("A fresh TSF process reports Mix enabled. Verify in the keyboard switcher.")
    return True


def stop_launcher():
    launcher_check()
    subprocess.run([str(LAUNCHER), "/quit"], cwd=ROOT, check=True, timeout=10,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    wait_for_pipe(False)


def update():
    machine.check_owner()
    state = tsf.status()
    if state["active"] or state["foreign_profiles"]:
        raise RuntimeError("Switch to another input method and check for shared profiles first")
    auto = startup()
    manifest = package.build()
    running = pipe_ready()
    if running:
        stop_launcher()
    try:
        elevate("update", manifest)
    except Exception:
        if running:
            start()
        raise
    tsf.invalidate_cache()
    migrate = (state["user_enabled"] and not auto["legacy_blocked"]
               and (auto["enabled"] or (not auto["task"] and auto["legacy_run"])))
    if migrate:
        try:
            set_startup(True)
        except Exception:
            start()
            raise
    elif running:
        start()
    if running or migrate:
        check()


def editor():
    manifest = machine.check_owner()
    path = ROOT / package.EDITOR
    package.verify(path, manifest[package.EDITOR])
    if not fresh_status()["user_enabled"]:
        raise RuntimeError("Enable Mix before starting the TSF editor")
    start()
    subprocess.Popen([str(path)], cwd=ROOT, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def enable():
    machine.check_owner()
    if not pipe_ready():
        warmup(ROOT)
    start()
    # A newly registered profile can already be enabled by machine policy
    # before InstallLayoutOrTip has added it to the caller's keyboard list.
    tsf.invalidate_cache()
    tsf.enable()
    set_startup(True)
    return check()


def install():
    machine.require_clean()
    auto = startup()
    if auto["task"] or auto["legacy_run"] or pipe_ready():
        raise RuntimeError("Existing startup entry or shared PIME service found")
    manifest = package.build()
    print("Ready for the Windows administrator prompt.", flush=True)
    elevate("install", manifest)
    return enable()


def uninstall():
    machine.check_owner()
    state = tsf.status()
    if state["active"] or state["foreign_profiles"]:
        raise RuntimeError("Switch to another input method and check for shared profiles first")
    enabled = state["user_enabled"] or state["enabled"]
    auto, running = startup(), pipe_ready()
    try:
        if enabled:
            tsf.disable()
        set_startup(False)
        if running:
            stop_launcher()
        elevate("uninstall")
    except Exception:
        # UAC cancellation or a locked DLL must not strand the existing user.
        if ROOT.exists() and fresh_status()["registered"]:
            machine.check_owner()
            if enabled:
                tsf.enable()
            if auto["task"] or auto["legacy_run"]:
                set_startup(True, auto)
            if running:
                start()
        raise
    tsf.invalidate_cache()
    if fresh_status()["registered"] or ROOT.exists() or any(machine.com_path(k) for k in machine.VIEWS):
        raise RuntimeError("Incomplete uninstall, check Status and retry after closing applications")


if __name__ == "__main__":
    os.environ.pop("DEEPSEEK_API_KEY", None)
    actions = {"build": package.build, "install": install, "enable": enable, "start": start,
               "update": update, "editor": editor, "repair": repair,
               "uninstall": uninstall, "check": check, "status": status}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=actions)
    op = parser.parse_args().action
    if op in ("install", "enable", "start", "uninstall", "update", "editor", "repair") and ct.windll.shell32.IsUserAnAdmin():
        parser.error("Use a normal PowerShell window. Windows will prompt when necessary.")
    result = actions[op]()
    if op in ("check", "repair", "enable", "install"):
        # Installation health and current desktop availability are different.
        raise SystemExit(0 if result else 2)
    if result is not None:
        print(json.dumps(result, indent=2))
