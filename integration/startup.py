"""Current-user startup for the manager, separate from PIME's one-shot task."""
import os
from pathlib import Path
import subprocess

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "MixTranslationDesktop"


def command(root, *options):
    return [str(root / "runtime/pythonw.exe"), "-I", "-B", str(root / "integration/manager.py"), *options]


def set_login(root: Path, wanted):
    import winreg
    if not (root / "runtime/pythonw.exe").is_file():
        return  # Source-tree launches never register developer paths.
    expected = subprocess.list2cmdline(command(root, "--login"))
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, access=winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            previous, kind = winreg.QueryValueEx(key, NAME)
        except FileNotFoundError:
            previous = None
        if previous is not None and (previous != expected or kind != winreg.REG_SZ):
            raise ValueError("已有同名登录项，请检查启动应用")
        if wanted and not previous:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, expected)
        elif previous and not wanted:
            winreg.DeleteValue(key, NAME)
        return previous is not None


def save_preferences(root, settings, data):
    before = set_login(root, data["login"])
    try:
        settings.save(data)
    except Exception:
        if before is not None:
            set_login(root, before)
        raise
