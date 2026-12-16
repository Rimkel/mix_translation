"""Shared staging rules for the two independent Windows Python runtimes."""
from __future__ import annotations

from base64 import urlsafe_b64encode
from hashlib import file_digest
from importlib.metadata import Distribution
from pathlib import Path
import shutil
import sys

QT_WIDGETS = {
    "QtCore.pyd", "QtGui.pyd", "QtWidgets.pyd",
    "Qt6Core.dll", "Qt6Gui.dll", "Qt6Widgets.dll", "pyside6.abi3.dll",
}


def copy_runtime(dest: Path) -> None:
    """Stage CPython itself, never a venv with a developer-specific pyvenv.cfg."""
    base = Path(sys.base_prefix)
    dest.mkdir(parents=True)
    for pattern in ("python.exe", "pythonw.exe", "python*.dll", "vcruntime*.dll", "LICENSE.txt"):
        for file in base.glob(pattern):
            shutil.copy2(file, dest / file.name)
    for folder in ("DLLs", "Lib"):
        shutil.copytree(base / folder, dest / folder, ignore=shutil.ignore_patterns(
            "site-packages", "__pycache__", "*.pyc", "test", "tests", "idlelib", "ensurepip"))
    (dest / "Lib/site-packages").mkdir(exist_ok=True)


def runtime_file(path: Path) -> bool:
    """Filter wheel RECORD entries. Models are staged separately after hash checks."""
    parts = path.parts
    if (not parts or path.anchor or ".." in parts or path.suffix.lower() in {".pyc", ".pyo", ".pth"}
            or {"__pycache__", "tests", "test"}.intersection(parts)
            or path.name == "direct_url.json"):
        return False
    if parts[0] == "PySide6":
        if len(parts) == 2:
            return (path.suffix == ".py" or path.name in QT_WIDGETS
                    or path.name.startswith(("msvcp", "vcruntime", "concrt", "vcomp")))
        return len(parts) >= 3 and (
            parts[1] == "plugins" and parts[2] in ("platforms", "styles")
            or parts[1].lower().startswith("license")
        )
    if parts[:2] == ("comtypes", "gen"):
        return path.name == "__init__.py"
    return parts[:2] != ("rapidocr", "models")


def copy_wheel(package: Distribution, dest: Path) -> None:
    """Copy only declared files, rejecting a symlink out of the distribution tree."""
    files = package.files
    if not files:
        raise RuntimeError(f"缺少依赖的文件清单：{package.name}")
    site = Path(package.locate_file("")).resolve(strict=True)
    for entry in files:
        path = Path(entry)
        if not runtime_file(path):
            continue
        source = Path(package.locate_file(entry)).resolve(strict=True)
        if not source.is_relative_to(site):
            raise ValueError(f"依赖文件超出安装目录：{package.name}/{path}")
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        # Wheel RECORD includes a URL-safe base64 digest for payload files.
        # The RECORD itself and locally generated metadata may have no hash.
        if entry.hash is not None:
            with target.open("rb") as stream:
                digest = file_digest(stream, entry.hash.mode).digest()
            actual = urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
            if actual != entry.hash.value:
                raise RuntimeError(f"依赖文件与安装记录不符：{package.name}/{path}")


def copy_modules(base: Path, dest: Path, folder: str, modules: tuple[str, ...]) -> None:
    """A local scratch script must never become a release file via '*.py'."""
    target = dest / folder
    target.mkdir(exist_ok=True, parents=True)
    for name in modules:
        shutil.copy2(base / folder / f"{name}.py", target)
