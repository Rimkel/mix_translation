"""Build a relocatable x64 desktop payload from the pinned local build tools."""
from __future__ import annotations

import argparse
from hashlib import sha256
from importlib.metadata import distribution
import json
import os
from pathlib import Path
import shutil
import subprocess

from .desktop_install import MANIFEST, inventory
from .runtime_files import copy_modules, copy_runtime, copy_wheel
from .service import SOURCE_JAR

BASE = Path(__file__).resolve().parents[1]
WIDGET_PACKAGES = {"PySide6_Essentials": "6.10.2", "shiboken6": "6.10.2", "comtypes": "1.4.15"}
COMMANDS = {"MixSetup": "install", "MixRemove": "uninstall", "MixRollback": "rollback", "MixCheck": "check"}
JAVA_MODULES = "java.se,jdk.httpserver,jdk.crypto.ec,jdk.unsupported,jdk.management,jdk.zipfs"


def copy_widgets(dest: Path) -> None:
    site = dest / "Lib/site-packages"
    for name, version in WIDGET_PACKAGES.items():
        package = distribution(name)
        if package.version != version:
            raise RuntimeError(f"请安装 {name}=={version}")
        copy_wheel(package, site)

    # Prevent comtypes from creating a new package inside the verified kit.
    gen = site / "comtypes/gen"
    gen.mkdir(exist_ok=True)
    (gen / "__init__.py").touch()


def copy_native(release: Path) -> None:
    from interaction.ime.native import package

    package.build()
    files = {package.CACHE / "mix-manifest.json", package.CACHE / "pime.zip",
             package.HERE.parent / "prepare.py", *package.files().values()}
    for source in sorted(files):
        target = release / source.relative_to(BASE)
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(source, target)
    copy_modules(BASE, release, "interaction/ime/native", (
        "check", "login_task", "machine", "manage", "package", "tsf",
    ))


def copy_service(root: Path) -> None:
    jlink = shutil.which("jlink")
    if not jlink:
        raise RuntimeError("需要 JDK 21 的 jlink")
    if not SOURCE_JAR.is_file():
        raise RuntimeError("缺少翻译服务，请先执行 .\\agent-java\\mvnw.ps1 -q verify")
    subprocess.run([jlink, "--add-modules", JAVA_MODULES, "--no-header-files", "--no-man-pages",
                    "--strip-debug", "--output", root / "jre"], check=True)
    shutil.copy2(SOURCE_JAR, root / "agent.jar")


def copy_desktop(root: Path) -> None:
    copy_modules(BASE, root, "integration", (
        "__init__", "branding", "capture_bridge", "desktop_ipc", "desktop_settings", "hotkeys",
        "manager", "native_session", "service", "settings_window", "smart", "startup", "tray",
    ))
    copy_modules(BASE, root, "interaction/src/desktop_interaction", (
        "__init__", "capture_exclusion", "display_mapping", "feed_window",
        "http_backend", "overlay", "protocol", "translation_feed",
    ))
    copy_modules(BASE, root, "interaction/ime/pime", ("mix_control", "mix_theme"))
    shutil.copy2(BASE / "interaction/ime/pime/icon.ico", root / "interaction/ime/pime")


def write_launchers(release: Path) -> None:
    shutil.copy2(BASE / "integration/desktop_install.py", release / "setup.py")
    for name, action in COMMANDS.items():
        pause = "pause" if action == "check" else "if errorlevel 1 pause"
        (release / f"{name}.cmd").write_text(
            '@echo off\nsetlocal\nset "DEEPSEEK_API_KEY="\n'
            f'"%~dp0desktop\\runtime\\python.exe" -I -B -X utf8 "%~dp0setup.py" {action}\n'
            f"{pause}\n", encoding="ascii", newline="\r\n",
        )


def build(release: Path, ocr: bool = False) -> None:
    os.environ.pop("DEEPSEEK_API_KEY", None)
    release = release.resolve()
    if release.exists():
        raise FileExistsError("请指定新的输出目录，避免覆盖已有安装包")
    root = release / "desktop"
    root.mkdir(parents=True)
    copy_service(root)
    copy_runtime(root / "runtime")
    copy_widgets(root / "runtime")
    copy_desktop(root)
    if ocr:
        from .ocr_bundle import build_ocr
        build_ocr(root)
    manifest = root / MANIFEST
    manifest.write_text(json.dumps(inventory(root), ensure_ascii=False, indent=2, sort_keys=True), "utf-8")
    copy_native(release)
    write_launchers(release)
    subprocess.run([root / "runtime/python.exe", "-I", "-B", "-X", "utf8", release / "setup.py", "verify"],
                   cwd=release, check=True)
    print("已构建", release, "桌面清单 SHA256", sha256(manifest.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ocr", action="store_true")
    parser.add_argument("--output", type=Path, default=BASE / "release/MixDesktop")
    args = parser.parse_args()
    build(args.output, args.ocr)
