"""Offline Mix setup entry point. Only the existing native installer elevates."""
from __future__ import annotations

import ctypes as ct
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

KIT = Path(__file__).resolve().parent
SOURCE = KIT / "desktop"
MANIFEST = "desktop-manifest.json"
if __name__ == "__main__":
    sys.path[:0] = [str(SOURCE), str(KIT / "interaction/ime/native")]

from integration.desktop_settings import Settings
from integration.startup import command, set_login
from interaction.ime.pime.mix_control import request


def inventory(root):
    result = {}
    if not root.is_absolute() or root.resolve(strict=True) != root:
        raise RuntimeError("安装目录不能通过链接重定向")
    for directory, folders, names in os.walk(root, onerror=_raise):
        for name in folders + names:
            path = Path(directory) / name
            if path.is_symlink() or path.is_junction():
                raise RuntimeError("安装目录含链接")
        for name in names:
            path = Path(directory) / name
            if path != root / MANIFEST:
                with path.open("rb") as stream:
                    result[path.relative_to(root).as_posix()] = file_digest(stream, "sha256").hexdigest()
    return result


def _raise(error):
    raise error


def verify(root):
    actual = inventory(root)
    expected = json.loads((root / MANIFEST).read_text("utf-8"))
    if actual != expected or not {"runtime/pythonw.exe", "integration/manager.py", "agent.jar",
                                  "jre/bin/java.exe"}.issubset(actual):
        raise RuntimeError("安装文件与清单不符，请检查新增或受损文件")


def check_destination(profile):
    """Detect redirects before switching the installed native runtime."""
    from tempfile import TemporaryDirectory
    profile.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="setup-check-", dir=profile) as test:
        if Path(test).resolve() != Path(test):
            raise RuntimeError("此程序的用户目录已重定向，请从文件资源管理器打开 MixSetup.cmd")


def stop(profile):
    try:
        request(profile, "exit")
    except FileNotFoundError:
        return
    deadline = monotonic() + 12
    while monotonic() < deadline:
        sleep(.25)
        try:
            request(profile, "status")
        except FileNotFoundError:
            sleep(.5)
            return
        except (EOFError, OSError):
            continue
    raise RuntimeError("请先从托盘退出管理器")


def replace_desktop(profile, source, rollback=False):
    """Keep one verified previous slot. Never merge or erase an unknown tree."""
    root, previous = profile / "desktop", profile / "desktop.previous"
    profile.mkdir(exist_ok=True, parents=True)
    if profile.resolve(strict=True) != profile:
        raise RuntimeError("用户目录存在重定向")
    if root.exists():
        verify(root)
    if previous.exists() or rollback:
        verify(previous)
    stage = profile / ("desktop-stage-" + uuid4().hex)
    if rollback:
        if not root.is_dir():
            raise RuntimeError("缺少可回退的版本")
        previous.rename(stage)
    else:
        verify(source)
        shutil.copytree(source, stage)
        verify(stage)
        if previous.exists():
            shutil.rmtree(previous)
    try:
        if root.exists():
            root.rename(previous)
        stage.rename(root)
    except Exception:
        if previous.exists() and not root.exists():
            previous.rename(root)
        if rollback and stage.exists() and not previous.exists():
            stage.rename(previous)
        raise
    return root


def shortcut(root, remove=False):
    from comtypes.client import CreateObject
    shell = CreateObject("WScript.Shell", dynamic=True)
    path = Path(shell.SpecialFolders("Programs")) / "Mix 翻译输入法设置.lnk"
    link = shell.CreateShortcut(str(path))
    exe, *args = command(root, "--settings")
    if path.exists() and (Path(link.TargetPath) != Path(exe) or link.Arguments != subprocess.list2cmdline(args)):
        raise RuntimeError("开始菜单已有同名的其他程序")
    if remove:
        path.unlink(missing_ok=True)
    else:
        link.TargetPath, link.Arguments = exe, subprocess.list2cmdline(args)
        link.WorkingDirectory = str(root)
        link.Description = "打开 Mix 翻译输入法设置"
        ico = root / "interaction/ime/pime/icon.ico"
        if ico.is_file():
            link.IconLocation = f"{ico},0"
        link.Save()


def verify_kit():
    import package
    verify(SOURCE)
    package.build()
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    probe = """import sys
from pathlib import Path
root = Path.cwd()
sys.path[:0]=[str(root),str(root/'interaction/src')]
from integration import manager, tray, smart, settings_window
from desktop_interaction.feed_window import FeedWindow
from PySide6.QtWidgets import QApplication
app = QApplication([])
from tempfile import TemporaryDirectory
from integration.service import JavaService
with TemporaryDirectory() as tmp, JavaService(Path(tmp), managed=True) as service:
    manager.check_health(service)
assert Path(sys.prefix).resolve() == root/'runtime'
"""
    subprocess.run([SOURCE / "runtime/python.exe", "-I", "-B", "-c", probe],
                   check=True, cwd=SOURCE, env=env, timeout=25)
    print("已验证安装包和独立运行环境", flush=True)


def main(action):
    import manage
    import comtypes.client
    comtypes.client.gen_dir = None
    os.environ.pop("DEEPSEEK_API_KEY", None)
    if ct.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("请以普通用户运行安装包，需要时由 Windows 提示管理员确认")
    profile = Path(os.environ["LOCALAPPDATA"]) / "MixTranslationIME"
    root = profile / "desktop"
    if action == "probe":
        print(manage.mix_start.probe(manage.ROOT, session=True))
        return
    if action in ("verify", "install", "desktop"):
        verify_kit()
    if action == "verify":
        return
    if action == "check":
        verify(root)
        if not manage.check():
            raise RuntimeError("请检查输入法启用状态")
        import package
        installed = manage.machine.check_owner()
        for name, digest in installed.items():
            package.verify(manage.ROOT / name, digest)
        for name, file in package.files().items():
            if name != package.BRANDING and installed.get(name) != package.digest(file):
                if name == package.EDITOR and package.same_editor_build(manage.ROOT / name, file):
                    continue
                raise RuntimeError("系统输入法需要更新")
        # Rebuilding the resource DLL changes the assembly ID. Match the
        # actual registered artwork, not the build-specific container hash.
        if not package.branding_matches(manage.ROOT):
            raise RuntimeError("Windows 输入法图标与 Mix 图标不一致，请重新运行 MixSetup.cmd 更新")
        # A generated binding with no draft checks the installed x86 client's
        # view of the same instance. Avoid disturbing another publisher.
        from integration.native_session import native_session
        from integration.service import JavaService
        from tempfile import TemporaryDirectory
        from hashlib import sha256
        if (profile / "java-session.json").is_file():
            print("已有翻译会话，请退出后再运行检查以验证新实例摘要")
            return
        with TemporaryDirectory() as folder, JavaService(Path(folder), managed=True) as service:
            instance = service.ready["instance_id"]
            session = "quick-" + instance
            ident = [service.ready["port"], instance, session, "zh-CN", "mock"]
            expected = sha256(json.dumps(ident, separators=(",", ":")).encode("ascii")).hexdigest()
            with native_session(service, session, "zh-CN", "mock", enabled=True):
                actual = subprocess.check_output([sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                                                  "probe"], timeout=10)
                if actual.strip() != expected.encode():
                    raise RuntimeError("安装版输入法实例摘要不一致")
        print("已验证安装版输入法、桌面管理器和 Java 实例摘要")
        return
    if action not in ("install", "desktop", "rollback", "uninstall"):
        raise ValueError("未知操作")
    check_destination(profile)
    if root.exists():
        verify(root)
    stop(profile)
    if action == "uninstall":
        previous = profile / "desktop.previous"
        if previous.exists():
            verify(previous)
        if manage.ROOT.exists():
            manage.uninstall()
        if root.exists():
            shortcut(root, remove=True)
            set_login(root, False)
            shutil.rmtree(root)
        if previous.exists():
            shutil.rmtree(previous)
        print("已卸载，保留用户设置和拼音词库")
        return
    prefs = Settings(profile)
    if action == "install":
        print("请先切换到其他输入法，接下来需要 Windows 管理员确认。", flush=True)
        if manage.ROOT.exists():
            login = manage.startup()
            if not prefs.path.exists() and (login["legacy_blocked"] or login["task"] and not login["enabled"]):
                prefs.save(dict(prefs.data, login=False))
            manage.update()
        elif not manage.install():
            raise RuntimeError("需重新登录或检查输入法状态")
    root = replace_desktop(profile, SOURCE, rollback=action == "rollback")
    shortcut(root)
    set_login(root, prefs.data["login"])
    subprocess.Popen(command(root, "--settings"), cwd=root, creationflags=subprocess.CREATE_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("Mix 桌面组件已就绪，偏好设置已保留")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as exc:
        print("Mix 安装或检查未完成。请关闭占用程序，检查安装目录和系统权限。", exc)
        raise SystemExit(1)
