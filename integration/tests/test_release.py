"""Exercise release contents without using an installer, user profile or network."""
from hashlib import sha256
from importlib.metadata import FileHash, PackagePath
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from integration import bundle, release
from integration.runtime_files import copy_modules, copy_wheel, runtime_file


@pytest.mark.parametrize("path,include", [
    ("PySide6/QtWidgets.pyd", True),
    ("PySide6/QtWebEngineCore.pyd", False),
    ("PySide6/plugins/platforms/qwindows.dll", True),
    ("PySide6/plugins/imageformats/qjpeg.dll", False),
    ("PySide6/plugins", False),
    ("rapidocr/models/unverified.onnx", False),
    ("rapidocr.dist-info/licenses/MODEL_LICENSES.md", True),
    ("comtypes/gen/local_typelib.py", False),
    ("lib/__pycache__/example.pyc", False),
    ("package.dist-info/direct_url.json", False),
    ("../outside.py", False),
    ("/outside.py", False),
])
def test_runtime_file_selection(path, include):
    assert runtime_file(Path(path)) is include


def test_wheel_files_cannot_escape_package_site(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    outside = tmp_path / "local.py"
    outside.touch()
    package = SimpleNamespace(
        name="example", files=["module.py"],
        locate_file=lambda item: outside if item else site,
    )
    with pytest.raises(ValueError, match="超出安装目录"):
        copy_wheel(package, tmp_path / "dest")
    assert not (tmp_path / "dest").exists()


def test_modified_wheel_payload_is_detected(tmp_path):
    record = PackagePath("module.py")
    record.hash = FileHash("sha256=wrong")
    (tmp_path / record).write_text("changed")
    package = SimpleNamespace(name="example", files=[record], locate_file=tmp_path.joinpath)
    with pytest.raises(RuntimeError, match="安装记录不符"):
        copy_wheel(package, tmp_path / "dest")


def test_only_named_project_modules_are_copied(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "manager.py").write_text("ok")
    (src / "scratch.py").touch()
    copy_modules(tmp_path, tmp_path / "kit", "src", ("manager",))
    assert [p.name for p in (tmp_path / "kit/src").iterdir()] == ["manager.py"]


def fake_build(kit, ocr):
    assert ocr is True
    for name in ("desktop/desktop-manifest.json", "desktop/ocr/python.exe",
                 "interaction/.ime-runtime/mix-manifest.json"):
        file = kit / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()
    bundle.write_launchers(kit)


def test_release_includes_maintenance_tools_docs_and_verifiable_digest(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "build", fake_build)
    out = tmp_path / "安装 目录"
    package = release.build_release(out)
    digest = sha256(package.read_bytes()).hexdigest()
    assert package.with_suffix(".zip.sha256").read_text("ascii") == f"{digest}  {package.name}\n"
    with ZipFile(package) as archive:
        prefix = f"MixDesktop-{release.product_version()}/"
        assert all(name.startswith(prefix) for name in archive.namelist())
        for name, action in bundle.COMMANDS.items():
            command = archive.read(f"{prefix}{name}.cmd").decode("ascii")
            assert f'setup.py" {action}\r\n' in command
        assert archive.read(prefix + "VERSION").decode().strip() == release.product_version()
        assert archive.testzip() is None
    with pytest.raises(FileExistsError):
        release.build_release(out)
    assert sha256(package.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("extra", ["settings.json", "Profile/a", "native/trace.log", ".env.local"])
def test_release_rejects_private_files_without_publishing_partial_output(tmp_path, monkeypatch, extra):
    def contaminated(kit, ocr):
        fake_build(kit, ocr)
        file = kit / extra
        file.parent.mkdir(parents=True, exist_ok=True)
        file.touch()

    monkeypatch.setattr(bundle, "build", contaminated)
    with pytest.raises(RuntimeError, match="本地数据"):
        release.build_release(tmp_path)
    assert not list(tmp_path.iterdir())


def test_release_rejects_missing_payload(tmp_path, monkeypatch):
    def incomplete(kit, ocr):
        fake_build(kit, ocr)
        (kit / "desktop/ocr/python.exe").unlink()

    monkeypatch.setattr(bundle, "build", incomplete)
    with pytest.raises(RuntimeError, match="缺少文件"):
        release.build_release(tmp_path)
    assert not list(tmp_path.iterdir())
