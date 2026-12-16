"""Build a relocatable x64 desktop payload from the pinned local build tools."""
from __future__ import annotations
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import os
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]


def copy_runtime(dest):
    """Copy CPython itself, never a venv with a developer-specific pyvenv.cfg."""
    base = Path(sys.base_prefix)
    dest.mkdir(parents=True)
    for pattern in ("python.exe", "pythonw.exe", "python*.dll", "vcruntime*.dll", "LICENSE.txt"):
        for file in base.glob(pattern):
            shutil.copy2(file, dest / file.name)
    for folder in ("DLLs", "Lib"):
        shutil.copytree(base / folder, dest / folder, ignore=shutil.ignore_patterns(
            "site-packages", "__pycache__", "*.pyc", "test", "tests", "idlelib", "ensurepip"))
    (dest / "Lib/site-packages").mkdir(exist_ok=True)


def copy_widgets(dest):
    from importlib.metadata import distribution
    from integration.ocr_bundle import _runtime_file
    site = dest / "Lib/site-packages"
    for name, version in (("PySide6_Essentials", "6.10.2"), ("shiboken6", "6.10.2"), ("comtypes", "1.4.15")):
        package = distribution(name)
        if package.version != version:
            raise RuntimeError(f"请安装 {name}=={version}")
        for entry in package.files:
            path = Path(entry)
            if not _runtime_file(path) or "gen" in path.parts and path.name != "__init__.py":
                continue
            source = Path(package.locate_file(entry))
            if source.is_file():
                (site / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, site / path)


    # comtypes otherwise creates this package inside the kit on first import.
    gen = site / "comtypes/gen"
    gen.mkdir(exist_ok=True)
    (gen / "__init__.py").touch()


def copy_native(release):
    # Keep the signed binary allowlist and archive-based file enumeration.
    from interaction.ime.native import package
    package.build()
    files = [package.CACHE / name for name in ("mix-manifest.json", "pime.zip")]
    files += list(package.files().values())
    files += [package.HERE.parent / "prepare.py", *package.HERE.glob("*.py")]
    for source in set(files):
        target = release / source.relative_to(BASE)
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(source, target)


def build(release, ocr=False):
    os.environ.pop("DEEPSEEK_API_KEY", None)
    from integration.desktop_install import inventory, MANIFEST
    if release.exists():
        raise FileExistsError("请指定新的输出目录，避免覆盖已有安装包")
    root = release / "desktop"
    root.mkdir(parents=True)
    copy_runtime(root / "runtime")
    copy_widgets(root / "runtime")
    jlink = shutil.which("jlink")
    if not jlink:
        raise RuntimeError("需要 JDK 21 的 jlink")
    subprocess.run([jlink, "--add-modules", "java.se,jdk.httpserver,jdk.crypto.ec,jdk.unsupported,jdk.management,jdk.zipfs",
                    "--no-header-files", "--no-man-pages", "--strip-debug", "--output", root / "jre"], check=True)
    shutil.copy2(BASE / "agent-java/target/agent-java-0.1.0.jar", root / "agent.jar")
    for module in ("__init__", "branding", "capture_bridge", "desktop_ipc", "desktop_settings", "manager",
                   "native_session", "service", "settings_window", "smart", "hotkeys", "startup", "tray"):
        (root / "integration").mkdir(exist_ok=True)
        shutil.copy2(BASE / f"integration/{module}.py", root / "integration")
    for folder in ("interaction/src/desktop_interaction", "interaction/ime/pime"):
        (root / folder).mkdir(exist_ok=True, parents=True)
        for source in (BASE / folder).glob("*.py"):
            if folder.endswith("pime") and source.name not in ("mix_control.py", "mix_theme.py"):
                continue
            shutil.copy2(source, root / folder)
    brand_ico = BASE / "interaction/ime/pime/icon.ico"
    if brand_ico.is_file():
        shutil.copy2(brand_ico, root / "interaction/ime/pime/icon.ico")
    if ocr:
        from integration.ocr_bundle import build_ocr
        build_ocr(root, copy_runtime)
    (root / MANIFEST).write_text(json.dumps(inventory(root), ensure_ascii=False, indent=2), "utf-8")
    copy_native(release)
    shutil.copy2(BASE / "integration/desktop_install.py", release / "setup.py")
    for name, action in (("MixSetup", "install"), ("MixRemove", "uninstall"),
                         ("MixRollback", "rollback"), ("MixCheck", "check")):
        (release / (name + ".cmd")).write_text(
            '@echo off\nsetlocal\nset "DEEPSEEK_API_KEY="\n'
            f'"%~dp0desktop\\runtime\\python.exe" -I -B -X utf8 "%~dp0setup.py" {action}\n'
            + ('pause\n' if action == "check" else 'if errorlevel 1 pause\n'), encoding="ascii")
    subprocess.run([root / "runtime/python.exe", "-I", "-B", "-X", "utf8", release / "setup.py", "verify"],
                   cwd=release, check=True)
    print("已构建", release, "SHA256", sha256((root / MANIFEST).read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ocr", action="store_true")
    parser.add_argument("--output", type=Path, default=BASE / "release/MixDesktop")
    args = parser.parse_args()
    build(args.output.resolve(), args.ocr)
