"""Prepare a single-profile, reproducible PIME payload. No system changes."""
from hashlib import file_digest
from pathlib import Path
import json
import os
import shutil
import struct
import subprocess
import sys
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CACHE = ROOT / ".ime-runtime"
RELEASE = "2.0.0-beta6"
SETUP = f"PIME-{RELEASE}-setup.exe"
URL = f"https://github.com/EasyIME/PIME/releases/download/v{RELEASE}/{SETUP}"
DIGEST = "c740028cace796a4ec02d8da9c5741a9f3dd9604013964d2d41952be0472a224"
SIGNED = {
    "PIMELauncher.exe": "0d8379284e1ae143070a513bee1949b912f0d24f5a909311a6cfa42ef70904bc",
    "x64/PIMETextService.dll": "1265b4f76268eba82e4839fb8e9621f0f6103d9413f19e2c01e68afb2ee394b5",
    "x86/PIMETextService.dll": "0c90edbbe97736523a95d5ba9ba4745e487beb9673a4ada90af8e0cb31a7b1af",
}
BACKENDS = [dict(name="python", command=r"python\python3\python.exe",
                 workingDir="python", params="-B -X utf8 server.py")]
PLUGIN = "python/input_methods/mix_translation"
ICON = PLUGIN + "/icon.ico"
MODE_ICONS = tuple(
    f"mode_{language}_{shape}_caps{caps}.ico"
    for language in ("chi", "eng") for shape in ("half", "full") for caps in ("off", "on")
)
# Shared by prepare, packaging and the protected in-place updater. Keep
# this allowlist explicit rather than shipping arbitrary files from a glob.
PLUGIN_SOURCES = (
    "ime.json", "translation_ime.py", "focus.py", "java_preview.py", "preview_window.py",
    "mix_control.py", "ime_commands.py", "mix_theme.py", "gdiplus_hud.py",
    "candidate_window.py", "caret_geometry.py", *MODE_ICONS,
)
PLUGIN_FILES = (*PLUGIN_SOURCES, "ime_draft.py", "protocol.py", "icon.ico")
BRANDING = "MixBrand.dll"
EDITOR = "MixEditor.exe"


def same_editor_build(installed, expected):
    """Compare the test editor across .NET Framework csc invocations.

    Used only for reporting updates after verifying the installed manifest.
    Never use this comparison to authorize installation or execution.
    """
    left, right = installed.read_bytes(), expected.read_bytes()
    if left == right:
        return True
    if len(left) != len(right) or not right.startswith(b"MZ"):
        return False
    try:
        pe, = struct.unpack_from("<I", right, 0x3c)
        if right[pe:pe + 4] != b"PE\0\0":
            return False
        timestamp = pe + 8
        # This compiler emits a single module identifier in the #GUID stream.
        metadata = right.index(b"BSJB", timestamp + 4)
        stream = right.index(b"#GUID\0", metadata + 20, metadata + 256)
        offset, length = struct.unpack_from("<II", right, stream - 8)
        guid = metadata + offset
        if length != 16 or not stream + 8 <= guid <= len(right) - length:
            return False
    except (ValueError, struct.error):
        return False
    return (left[:timestamp] == right[:timestamp]
            and left[timestamp + 4:guid] == right[timestamp + 4:guid]
            and left[guid + length:] == right[guid + length:])


def branding_matches(root):
    """Compare every /win32icon frame in the TSF resource DLL with Mix's ICO.

    The compiler assigns a new assembly ID each time. Comparing DLL hashes would
    rewrite a potentially in-use DLL even when the artwork is unchanged.
    """
    import ctypes as ct
    icon = (root / ICON).read_bytes()
    if len(icon) < 6:
        return False
    reserved, kind, count = struct.unpack_from("<HHH", icon)
    if reserved or kind != 1 or not count or 6 + count * 16 > len(icon):
        return False
    kernel = ct.WinDLL("kernel32", winmode=0x800)
    for fn in (kernel.LoadLibraryExW, kernel.FindResourceW, kernel.LoadResource, kernel.LockResource):
        fn.restype = ct.c_void_p
    kernel.SizeofResource.restype = ct.c_uint32
    # LOAD_LIBRARY_AS_DATAFILE_EXCLUSIVE | LOAD_LIBRARY_AS_IMAGE_RESOURCE.
    # No imports or executable code from the branding assembly are run.
    module = ct.c_void_p(kernel.LoadLibraryExW(str((root / BRANDING).absolute()), None, 0x60))
    if not module:
        return False

    def resource(kind, number, size):
        key = ct.c_void_p(kernel.FindResourceW(module, ct.c_void_p(number), ct.c_void_p(kind)))
        if not key or kernel.SizeofResource(module, key) != size:
            return None
        data = ct.c_void_p(kernel.LoadResource(module, key))
        address = kernel.LockResource(data) if data else None
        return ct.string_at(address, size) if address else None

    try:
        # .NET Framework csc emits one RT_GROUP_ICON under IDI_APPLICATION.
        # Its entries refer to RT_ICON ids instead of offsets into the .ico.
        group = resource(14, 32512, 6 + count * 14)
        if not group or group[:6] != icon[:6]:
            return False
        for i in range(count):
            src, dst = 6 + i * 16, 6 + i * 14
            if icon[src:src + 12] != group[dst:dst + 12]:
                return False
            size, offset = struct.unpack_from("<II", icon, src + 8)
            index, = struct.unpack_from("<H", group, dst + 12)
            if not size or offset + size > len(icon) or resource(3, index, size) != icon[offset:offset + size]:
                return False
        return True
    finally:
        kernel.FreeLibrary(module)


def build_resources():
    """Embed Mix artwork in a separate DLL without modifying signed binaries."""
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    icon = CACHE / ICON
    output = CACHE / BRANDING
    source = CACHE / "brand.cs"
    source.write_text("// Mix Translation. Icon resources only.\n", encoding="ascii")
    subprocess.run([str(compiler), "/nologo", "/target:library", "/out:" + str(output),
                    "/win32icon:" + str(icon), str(source)], check=True,
                   env=dict(os.environ, TMP=str(CACHE), TEMP=str(CACHE)))
    import ctypes
    extract = ctypes.WinDLL("shell32", winmode=0x800).ExtractIconExW
    if extract(str(output), -1, None, None, 0) != 1 or not branding_matches(CACHE):
        raise RuntimeError("Expected the Mix icon in " + str(output))
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64",
                    "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
                    "/out:" + str(CACHE / EDITOR), "/win32icon:" + str(icon),
                    str(ROOT / "verification/e/MixEditor.cs")], check=True,
                   env=dict(os.environ, TMP=str(CACHE), TEMP=str(CACHE)))


def digest(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def verify(path, expected):
    if digest(path) != expected:
        raise RuntimeError(f"SHA-256 mismatch: {path}")


def extract():
    setup = CACHE / SETUP
    if not setup.exists():
        part = setup.with_suffix(".part")
        with urlopen(URL, timeout=160) as response, part.open("wb") as output:
            shutil.copyfileobj(response, output)
        verify(part, DIGEST)
        part.replace(setup)
    verify(setup, DIGEST)
    tip = CACHE / "tip"
    if not all((tip / name).is_file() for name in SIGNED):
        paths = [shutil.which("7z.exe"), os.environ.get("MIX_7ZIP"),
                 r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files\AMD\CIM\Bin64\7z.exe"]
        seven = next((p for p in paths if p and Path(p).is_file()), None)
        if not seven:
            raise RuntimeError("Set MIX_7ZIP to the absolute path of 7z.exe")
        subprocess.run([seven, "x", str(setup), "-y", "-o" + str(tip),
                        *(str(Path(p)) for p in SIGNED)], check=True, stdout=subprocess.DEVNULL)
    for name, expected in SIGNED.items():
        verify(tip / name, expected)


def files():
    """Derive the copy list from pinned archives, not arbitrary cache contents."""
    sys.path.insert(0, str(HERE.parent))
    import prepare
    items = {name: CACHE / "tip" / name for name in SIGNED}
    with prepare.archive("pime", prepare.PIME) as z:
        for entry in z.infolist():
            path = entry.filename.partition("/")[2]
            if entry.is_dir() or path == "python/input_methods/rime/ime.json":
                continue
            if path in {"LICENSE.txt", "python/serviceManager.py", "python/textService.py",
                        "python/keycodes.py"} or path.startswith((
                            "python/opencc/", "python/python3/", "python/input_methods/rime/")):
                items[path] = CACHE / path
    for path in ("default.yaml", "symbols.yaml", "essay.txt", "LICENSE",
                 "pinyin_simp.schema.yaml", "pinyin_simp.dict.yaml", "stroke.dict.yaml",
                 "stroke.schema.yaml", "luna_pinyin.dict.yaml", "luna_pinyin.schema.yaml"):
        name = "python/input_methods/rime/data/" + path
        items[name] = CACHE / name
    for path in PLUGIN_FILES:
        items[PLUGIN + "/" + path] = CACHE / PLUGIN / path
    items["python/server.py"] = HERE / "server.py"
    items["python/mix_start.py"] = HERE / "mix_start.py"
    items["backends.json"] = CACHE / "mix-backends.json"
    items[BRANDING] = CACHE / BRANDING
    items[EDITOR] = CACHE / EDITOR
    return items


def build():
    if (ROOT.parent / "desktop/runtime/python.exe").is_file():
        # Offline setup contains the archive-derived payload, no compiler required.
        manifest = CACHE / "mix-manifest.json"
        values = json.loads(manifest.read_text("utf-8"))
        sources = files()
        if values.keys() != sources.keys() or any(values[k] != v for k, v in SIGNED.items()):
            raise RuntimeError("安装包清单不匹配")
        for name, source in sources.items():
            verify(source, values[name])
        if not branding_matches(CACHE):
            raise RuntimeError("安装包的输入法图标与 Mix 图标不一致")
        return digest(manifest)
    subprocess.run([sys.executable, "-B", str(HERE.parent / "prepare.py")], check=True)
    extract()
    build_resources()
    (CACHE / "mix-backends.json").write_text(json.dumps(BACKENDS), "utf-8")
    manifest = {name: digest(src) for name, src in files().items()}
    (CACHE / "mix-manifest.json").write_text(json.dumps(manifest, indent=2), "utf-8")
    return digest(CACHE / "mix-manifest.json")


def deploy(destination, expected):
    """Create a fresh protected directory, never merge with an existing install."""
    path = CACHE / "mix-manifest.json"
    verify(path, expected)
    manifest = json.loads(path.read_text("utf-8"))
    sources = files()
    if sources.keys() != manifest.keys() or any(manifest[k] != v for k, v in SIGNED.items()):
        raise RuntimeError("Unexpected installation manifest")
    if any(Path(k).is_absolute() or ".." in Path(k).parts or ":" in k for k in sources):
        raise RuntimeError("Invalid package path")
    destination.mkdir()
    try:
        for name, source in sources.items():
            target = destination / name
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source, target)
            verify(target, manifest[name])
        if not branding_matches(destination):
            raise RuntimeError("Installed branding does not match the Mix icon")
        shutil.copyfile(path, destination / "mix-manifest.json")
        verify(destination / "mix-manifest.json", expected)
    except Exception:
        # Only this invocation can have created the destination.
        shutil.rmtree(destination)
        raise


if __name__ == "__main__":
    print("Mix Translation package manifest SHA-256:", build())
