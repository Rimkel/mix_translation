"""Prepare a single-profile, reproducible PIME payload. No system changes."""
from hashlib import file_digest
from pathlib import Path
import json
import os
import shutil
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
BRANDING = "MixBrand.dll"
EDITOR = "MixEditor.exe"


def build_resources():
    """Embed the upstream Rime icon in a DLL without modifying signed binaries."""
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    icon = CACHE / PLUGIN / "icon.ico"
    output = CACHE / BRANDING
    source = CACHE / "brand.cs"
    source.write_text("// Mix Translation. Icon resources only.\n", encoding="ascii")
    subprocess.run([str(compiler), "/nologo", "/target:library", "/out:" + str(output),
                    "/win32icon:" + str(icon), str(source)], check=True,
                   env=dict(os.environ, TMP=str(CACHE), TEMP=str(CACHE)))
    import ctypes
    extract = ctypes.WinDLL("shell32", winmode=0x800).ExtractIconExW
    if extract(str(output), -1, None, None, 0) != 1:
        raise RuntimeError("Expected one branding icon in " + str(output))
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
    for path in ("ime.json", "translation_ime.py", "focus.py", "ime_draft.py", "icon.ico",
                 "java_preview.py", "preview_window.py", "mix_control.py", "ime_commands.py",
                 "mix_theme.py", "gdiplus_hud.py", "candidate_window.py", "protocol.py"):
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
        shutil.copyfile(path, destination / "mix-manifest.json")
        verify(destination / "mix-manifest.json", expected)
    except Exception:
        # Only this invocation can have created the destination.
        shutil.rmtree(destination)
        raise


if __name__ == "__main__":
    print("Mix Translation package manifest SHA-256:", build())
