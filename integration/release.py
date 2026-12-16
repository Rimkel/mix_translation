"""Create a versioned Windows release locally. Publishing is a separate step."""
from __future__ import annotations

import argparse
from hashlib import file_digest
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from . import bundle
from .desktop_install import inventory

DOCS = (
    "INSTALL.txt", "THIRD_PARTY_NOTICES.md",
    "licenses/LGPL-2.0.txt", "licenses/LGPL-2.1.txt", "licenses/LGPL-3.0.txt",
)
PRIVATE_FILES = {"settings.json", "java-session.json", "java-ready.json", "run.json", ".env"}
PRIVATE_DIRS = {".git", ".venv", "__pycache__", "runs", "profile"}


def product_version() -> str:
    version = (bundle.BASE / "VERSION").read_text("ascii").strip()
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version):
        raise ValueError("VERSION 应为三段数字，例如 0.1.0")
    return version


def archive(kit: Path, output: Path) -> str:
    """Use a single top-level folder. Recheck the bytes read back from the ZIP."""
    files = inventory(kit)
    # inventory omits a desktop manifest only at its own root. Here it is one
    # level lower, so the ZIP covers it together with setup, docs and the TIP.
    required = {
        "VERSION", "setup.py", *DOCS, *(f"{name}.cmd" for name in bundle.COMMANDS),
        "desktop/desktop-manifest.json", "desktop/ocr/python.exe",
        "interaction/.ime-runtime/mix-manifest.json",
    }
    missing = required.difference(files)
    if missing:
        raise RuntimeError(f"发布目录缺少文件：{sorted(missing)}")
    for relative in files:
        path = Path(relative.lower())
        if (path.name in PRIVATE_FILES or path.name.startswith(".env.") or
                path.suffix in {".log", ".pyc", ".pfx", ".key"} or PRIVATE_DIRS.intersection(path.parts)):
            raise RuntimeError(f"发布目录包含本地数据：{relative}")

    with ZipFile(output, "x", ZIP_DEFLATED, compresslevel=6) as package:
        for relative in sorted(files):
            package.write(kit / relative, f"{kit.name}/{relative}")
    with ZipFile(output) as package:
        for relative, expected in files.items():
            with package.open(f"{kit.name}/{relative}") as stream:
                if file_digest(stream, "sha256").hexdigest() != expected:
                    raise RuntimeError(f"压缩包文件校验失败：{relative}")
    with output.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def build_release(output_dir: Path) -> Path:
    """Build in an empty staging area. Expose only verified release assets."""
    version = product_version()
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    name = f"MixDesktop-{version}"
    target = output_dir / f"{name}-win-x64.zip"
    checksum = target.with_suffix(".zip.sha256")
    if target.exists() or checksum.exists():
        raise FileExistsError("已有同版本发布文件，请更换输出目录或更新 VERSION")
    with TemporaryDirectory(prefix="mix-", dir=output_dir) as stage:
        kit = Path(stage) / name
        bundle.build(kit, ocr=True)
        shutil.copy2(bundle.BASE / "VERSION", kit)
        for doc in DOCS:
            (kit / doc).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(bundle.BASE / "docs" / doc, kit / doc)
        staged = Path(stage) / target.name
        digest = archive(kit, staged)
        sidecar = Path(stage) / checksum.name
        sidecar.write_text(f"{digest}  {target.name}\n", encoding="ascii", newline="\n")
        staged.rename(target)
        sidecar.rename(checksum)
    print(f"{digest}  {target}")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=bundle.BASE / "release")
    args = parser.parse_args()
    build_release(args.output_dir)
