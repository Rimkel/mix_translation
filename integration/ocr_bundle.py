"""Build the optional x64 OCR payload, without moving a development venv."""
from __future__ import annotations

from hashlib import sha256
from importlib.metadata import distributions
import os
from pathlib import Path
import re
import shutil
import subprocess

from .runtime_files import copy_modules, copy_runtime, copy_wheel

CAPTURE = Path(__file__).resolve().parents[1] / "capture"

# SHA256 values published by the pinned RapidOCR 3.10.0 model catalogue.
# The first three are in the wheel. Korean is a separately prepared file.
MODELS = {
    "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx": "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    "PP-OCRv6_rec_small.onnx": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    "korean_PP-OCRv5_rec_mobile.onnx": "cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b",
}


def _name(value):
    return re.sub("[-_.]+", "-", value).lower()


def _locked_distributions(site):
    installed = {_name(item.name): item for item in distributions(path=[str(site)])}
    for lock in ("requirements-lock.txt", "requirements-live-lock.txt"):
        for line in (CAPTURE / lock).read_text(encoding="utf-8").splitlines():
            line = line.partition("#")[0].strip()
            if not line or line == "-r requirements-lock.txt":
                continue
            name, version = line.split("==")
            package = installed.get(_name(name))
            if package is None or package.version != version or not package.files:
                raise RuntimeError(f"识别环境缺少锁定的 {line}，请按 capture/requirements-live-lock.txt 安装")
            yield package


def _copy_models(site, dest):
    models = Path("rapidocr/models")
    (dest / models).mkdir(parents=True, exist_ok=True)
    for name, digest in MODELS.items():
        source = site / models / name
        if not source.is_file() or sha256(source.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"识别模型缺失或校验失败：{name}，请执行 prepare-models --ocr-languages base,ko")
        shutil.copy2(source, dest / models / name)


_PROBE = """
from importlib.util import find_spec
from pathlib import Path
import sys
root = Path.cwd()
if Path(sys.prefix).resolve() != (root / 'ocr').resolve():
    raise RuntimeError('OCR interpreter escaped the bundle')
sys.path.insert(0, str(root / 'capture/src'))
from chat_capture import cli, managed, selector
from chat_capture.ocr import RapidCPU
import comtypes, cv2, onnxruntime, rapidocr
from PySide6 import QtWidgets
for item in (cli, managed, selector, comtypes, cv2, onnxruntime, rapidocr, QtWidgets):
    if not Path(item.__file__).resolve().is_relative_to(root):
        raise RuntimeError('Dependency escaped the OCR payload: ' + item.__name__)
# DXcam 0.3 constructs a Direct3D device for every adapter at import time.
# Check the staged wheel without requiring a live display on the build host.
# The separate 'capture/run.py outputs' probe exercises device enumeration.
spec = find_spec('dxcam')
if not spec or not spec.origin or not Path(spec.origin).resolve().is_relative_to(root / 'ocr'):
    raise RuntimeError('Missing bundled DXcam')
if spec.loader.get_code('dxcam') is None:
    raise RuntimeError('Cannot load DXcam code')
app = QtWidgets.QApplication([])
RapidCPU(languages=('base', 'ko'), balanced=True)
"""


def build_ocr(root: Path) -> None:
    """Add only the optional recognition component to a fresh desktop payload."""
    root = Path(root).resolve()
    site = (CAPTURE / ".venv/Lib/site-packages").resolve()
    packages = list(_locked_distributions(site))
    copy_runtime(root / "ocr")
    dest = root / "ocr/Lib/site-packages"
    _copy_models(site, dest)
    for package in packages:
        copy_wheel(package, dest)
    copy_modules(CAPTURE.parent, root, "capture/src/chat_capture", (
        "__init__", "adaptive", "api", "change", "cli", "cli_delivery", "delivery",
        "evaluation", "layout", "live", "managed", "models", "ocr", "ocr_models",
        "ocr_selection", "protocol", "region", "sampling", "screen", "selector",
        "stability", "stdio", "tracking", "visibility",
    ))
    shutil.copy2(CAPTURE / "run.py", root / "capture/run.py")
    # A real model initialization and offscreen Qt plugin check. No OCR frame,
    # selector window, screen capture, user configuration or API calls.
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    for key in ("DEEPSEEK_API_KEY", "MIX_SELF_AUTHORS", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
        env.pop(key, None)
    subprocess.run([root / "ocr/python.exe", "-I", "-B", "-c", _PROBE], cwd=root, env=env,
                   check=True, timeout=90, stdin=subprocess.DEVNULL)
