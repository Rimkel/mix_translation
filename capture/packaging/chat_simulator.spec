# -*- mode: python ; coding: utf-8 -*-
"""Standalone local-video chat simulator; intentionally excludes OCR/capture."""
from pathlib import Path
import os

from PyInstaller.utils.hooks import collect_dynamic_libs

capture_root = Path(SPECPATH).resolve().parent
resources = capture_root / "samples" / "simulator"
entry = capture_root / "tools" / "chat_simulator.py"
if not entry.is_file():
    raise RuntimeError(f"Simulator entry point not found: {entry}")
if not (resources / "chat_zh_ja_ko.json").is_file():
    raise RuntimeError("Generate simulator dialogue samples before building")
if not (resources / "background.mp4").is_file():
    raise RuntimeError("Generate the simulator background.mp4 before building")

a = Analysis(
    [str(entry)],
    pathex=[str(capture_root / "src")],
    # The OpenCV FFmpeg DLL decodes local files; no external ffmpeg executable.
    binaries=collect_dynamic_libs("cv2"),
    datas=[(str(resources), "samples/simulator")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "desktop_interaction", "rapidocr", "onnxruntime", "dxcam", "comtypes", "torch",
        "PyQt5", "PyQt6", "PySide2",
        "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
        "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick", "PySide6.QtTest",
    ],
    noarchive=False,
    optimize=0,
)
# Do not silently ship a tool runtime's incompatible ICU DLL under the same name
# as the Windows ICU API used by this Qt build. The supported build script
# isolates PATH; this also catches accidental direct builds in a polluted PATH.
for destination, source, kind in a.binaries:
    if Path(source).name.lower().startswith("icu") and "poppler" in str(source).lower():
        raise RuntimeError("Unrelated Poppler ICU found; build with tools/build_chat_simulator.ps1")
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ChatSimulator",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=os.environ.get("CAPTURE_SIMULATOR_CONSOLE") == "1",
    disable_windowed_traceback=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ChatSimulator")
