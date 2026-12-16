"""Native icon upgrades in isolated directories. No live registry or shell changes."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PE icon resources")


def test_editor_check_tolerates_rebuild_but_not_changed_content(tmp_path):
    from interaction.ime.native import package
    packed = package.CACHE / package.EDITOR
    if not packed.is_file():
        pytest.skip("Run the Windows native build first")
    other = tmp_path / "editor.exe"
    copy = bytearray(packed.read_bytes())
    pe, = struct.unpack_from("<I", copy, 0x3c)
    meta = copy.index(b"BSJB", pe)
    guid, = struct.unpack_from("<I", copy, copy.index(b"#GUID\0", meta) - 8)
    copy[pe + 8] ^= 1
    copy[meta + guid + 15] ^= 1
    other.write_bytes(copy)
    assert package.same_editor_build(other, packed)
    copy[-64] ^= 1
    other.write_bytes(copy)
    assert not package.same_editor_build(other, packed)
    other.write_bytes(b"MZ")
    assert not package.same_editor_build(other, packed)


@pytest.fixture(scope="module")
def artwork(tmp_path_factory):
    from interaction.ime.native import package

    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not compiler.is_file():
        pytest.skip("The .NET Framework resource compiler is required")
    work = tmp_path_factory.mktemp("mix-brand")
    cs = work / "brand.cs"
    cs.write_text("// Tests only", "ascii")
    icon = (package.ROOT / "ime/pime/icon.ico").read_bytes()
    # An earlier valid icon with one fewer resolution. Keep all file offsets.
    previous = bytearray(icon)
    struct.pack_into("<H", previous, 4, struct.unpack_from("<H", previous, 4)[0] - 1)

    def compile_dll(data):
        ico = work / "test.ico"
        ico.write_bytes(data)
        dll = work / package.BRANDING
        subprocess.run([str(compiler), "/nologo", "/target:library", "/out:" + str(dll),
                        "/win32icon:" + str(ico), str(cs)], check=True, cwd=work,
                       env=dict(os.environ, TMP=str(work), TEMP=str(work)))
        return dll.read_bytes()

    return SimpleNamespace(ico=icon, old=compile_dll(previous), new=compile_dll(icon))


@pytest.fixture
def upgrade(tmp_path, monkeypatch, artwork):
    from interaction.ime.native import machine, package

    root, cache = tmp_path / "installed", tmp_path / "package"
    monkeypatch.setattr(machine, "ROOT", root)
    monkeypatch.setattr(package, "CACHE", cache)
    monkeypatch.setattr(machine, "check_owner", lambda: json.loads((root / machine.OWNER).read_text("utf-8")))
    monkeypatch.setattr(machine.tsf, "status", lambda: dict(
        registered=True, active=False, foreign_profiles=[], categories=machine.tsf.CATEGORIES))
    notify = Mock()
    monkeypatch.setattr(machine, "_notify_branding", notify)

    def stage(directory, dll):
        (directory / package.ICON).parent.mkdir(parents=True, exist_ok=True)
        (directory / package.ICON).write_bytes(artwork.ico)
        (directory / package.BRANDING).write_bytes(dll)
        manifest = {key: package.digest(directory / key) for key in (package.ICON, package.BRANDING)}
        (directory / machine.OWNER).write_text(json.dumps(manifest), encoding="utf-8")
        return package.digest(directory / machine.OWNER)

    stage(root, artwork.old)
    expected = stage(cache, artwork.new)
    return SimpleNamespace(machine=machine, package=package, notify=notify, root=root,
                           cache=cache, stage=stage, expected=expected)


def test_existing_new_plugin_icon_does_not_mask_old_registered_dll(upgrade, artwork):
    u = upgrade
    assert not u.package.branding_matches(u.root)
    assert u.package.branding_matches(u.cache)
    u.machine.update(u.expected)
    assert u.package.branding_matches(u.root)
    assert (u.root / u.package.BRANDING).read_bytes() == artwork.new
    assert u.machine.check_owner()[u.package.BRANDING] == u.package.digest(u.root / u.package.BRANDING)
    u.notify.assert_called_once_with()


def test_updated_dll_is_preserved_despite_different_pe_metadata(upgrade, artwork):
    u = upgrade
    # A trailing overlay changes the assembly digest without changing its resources.
    overlay = artwork.new + b"compiler metadata"
    u.stage(u.root, overlay)
    u.machine.update(u.expected)
    assert (u.root / u.package.BRANDING).read_bytes() == overlay
    assert u.machine.check_owner()[u.package.BRANDING] == u.package.digest(u.root / u.package.BRANDING)
    u.notify.assert_not_called()


def test_failed_icon_upgrade_restores_files_and_manifest(upgrade, artwork):
    u = upgrade
    original = u.machine.check_owner()
    invalid = u.stage(u.cache, b"not a PE resource DLL")
    with pytest.raises(RuntimeError, match="branding"):
        u.machine.update(invalid)
    assert u.machine.check_owner() == original
    assert (u.root / u.package.BRANDING).read_bytes() == artwork.old
    u.notify.assert_not_called()


def test_frame_bytes_are_checked_even_if_ico_dimensions_match(upgrade, artwork):
    u = upgrade
    changed = bytearray(artwork.ico)
    first = struct.unpack_from("<I", changed, 6 + 12)[0]
    changed[first + 32] ^= 1
    (u.cache / u.package.ICON).write_bytes(changed)
    assert not u.package.branding_matches(u.cache)


def test_mode_artwork_loads_with_the_native_pime_flags():
    import ctypes as ct
    from ctypes import wintypes as wt

    from interaction.ime.native import package

    class IconInfo(ct.Structure):
        _fields_ = [("icon", wt.BOOL), ("x", wt.DWORD), ("y", wt.DWORD),
                    ("mask", wt.HBITMAP), ("color", wt.HBITMAP)]

    user = ct.WinDLL("user32", winmode=0x800)
    user.LoadImageW.restype = wt.HICON
    gdi = ct.WinDLL("gdi32", winmode=0x800)
    frames = set()
    for name in package.MODE_ICONS:
        path = package.ROOT / "ime/pime" / name
        data = path.read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", data)
        assert (reserved, kind) == (0, 1)
        sizes = tuple(data[6 + 16 * i] or 256 for i in range(count))
        assert sizes == (64, 16, 20, 24, 28, 32, 40, 48, 96, 128, 256)
        size, offset = struct.unpack_from("<II", data, 14)
        frames.add(data[offset:offset + size])
        # As in PIME IconCache.cpp, no explicit size, LR_LOADFROMFILE only.
        icon = wt.HICON(user.LoadImageW(None, str(path), 1, 0, 0, 0x10))
        assert icon
        info = IconInfo()
        try:
            assert user.GetIconInfo(icon, ct.byref(info))
            assert (info.x * 2, info.y * 2) == (64, 64)
        finally:
            user.DestroyIcon(icon)
            for bitmap in (info.mask, info.color):
                if bitmap:
                    gdi.DeleteObject(wt.HBITMAP(bitmap))
    assert len(frames) == 8


def test_installed_profile_can_add_the_new_mode_icons(upgrade):
    u = upgrade
    manifest = json.loads((u.cache / u.machine.OWNER).read_text("utf-8"))
    for name in u.package.MODE_ICONS:
        key = u.package.PLUGIN + "/" + name
        (u.cache / key).write_bytes((u.package.ROOT / "ime/pime" / name).read_bytes())
        manifest[key] = u.package.digest(u.cache / key)
    (u.cache / u.machine.OWNER).write_text(json.dumps(manifest), "utf-8")
    u.machine.update(u.package.digest(u.cache / u.machine.OWNER))
    assert u.machine.check_owner() == manifest
    for key, digest in manifest.items():
        u.package.verify(u.root / key, digest)
