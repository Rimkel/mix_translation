"""Stage the pinned PIME x86 runtime and Rime schema locally, without installing a TIP."""
from hashlib import file_digest
from pathlib import Path
from shutil import copyfile, copyfileobj
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".ime-runtime"
PYTHON = RUNTIME / "python"
RIME = PYTHON / "input_methods/rime"
PIME = ("EasyIME/PIME", "cb496f0c7ba3d953000d012e3f9f0240cbdf1fcf",
        "b26a136bee3338a77aa5fc96baeb13082ad10d5361ddd2bf424922209b91cd4b")
BRISE = ("rime/brise", "82655de2df90b85b4fe7ea30b2ade238ed181035",
         "b0898a1807658ed9409792ba5f4618399c663c320691a5dcfe391bbddec26fd5")


def archive(name, pin):
    repo, revision, digest = pin
    path = RUNTIME / (name + ".zip")
    if not path.exists():
        temp = path.with_suffix(".part")
        with urlopen(f"https://codeload.github.com/{repo}/zip/{revision}", timeout=100) as src:
            with temp.open("wb") as dest:
                copyfileobj(src, dest)
        temp.replace(path)
    with path.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != digest:
            raise RuntimeError(f"Archive checksum mismatch: {path}")
    return ZipFile(path)


def extract(z, name, target):
    if not target.resolve().is_relative_to(RUNTIME.resolve()):
        raise ValueError("Unsafe output path")
    target.parent.mkdir(parents=True, exist_ok=True)
    # A concurrently running isolated probe may have a Pyd/DLL mapped.
    # Leave identical pinned files intact. Never skip verification of changes.
    if target.is_file() and target.stat().st_size == z.getinfo(name).file_size:
        with z.open(name) as source, target.open("rb") as old:
            if file_digest(source, "sha256").digest() == file_digest(old, "sha256").digest():
                return
    with z.open(name) as source, target.open("wb") as dest:
        copyfileobj(source, dest)


def prepare():
    if not RUNTIME.resolve().is_relative_to(ROOT):
        raise ValueError("Runtime directory must be inside interaction")
    RUNTIME.mkdir(exist_ok=True)
    with archive("pime", PIME) as z:
        for name in z.namelist():
            path = name.partition("/")[2]
            if name.endswith("/"):
                continue
            if path in ("LICENSE.txt", "python/textService.py", "python/keycodes.py",
                        "python/serviceManager.py") or path.startswith(
                            ("python/python3/", "python/opencc/", "python/input_methods/rime/")):
                extract(z, name, RUNTIME / path)
    with archive("brise", BRISE) as z:
        for path in ("default.yaml", "symbols.yaml", "essay.txt", "LICENSE",
                     "supplement/pinyin_simp.schema.yaml", "supplement/pinyin_simp.dict.yaml",
                     "preset/stroke.dict.yaml", "preset/stroke.schema.yaml",
                     "preset/luna_pinyin.dict.yaml", "preset/luna_pinyin.schema.yaml"):
            extract(z, "brise-" + BRISE[1] + "/" + path, RIME / "data" / Path(path).name)
    profile = RUNTIME / "profile/PIME/Rime"
    profile.mkdir(parents=True, exist_ok=True)
    (profile / "default.custom.yaml").write_text(
        "# mix-managed\npatch:\n  schema_list:\n    - schema: pinyin_simp\n  menu/page_size: 7\n",
        encoding="utf-8",
    )
    (profile / "PIME.custom.yaml").write_text(
        '# mix-managed\npatch:\n  style/horizontal: true\n  style/candidate_per_row: 7\n'
        '  style/font_face: "Microsoft YaHei UI"\n  style/font_point: 13\n  style/candidate_use_cursor: true\n',
        encoding="utf-8",
    )
    plugin = PYTHON / "input_methods/mix_translation"
    plugin.mkdir(exist_ok=True)
    for name in ("ime.json", "translation_ime.py", "focus.py", "java_preview.py", "preview_window.py",
                 "mix_control.py", "ime_commands.py", "mix_theme.py", "gdiplus_hud.py", "candidate_window.py"):
        copyfile(ROOT / "ime/pime" / name, plugin / name)
    for name in ("ime_draft.py", "protocol.py"):
        copyfile(ROOT / "src/desktop_interaction" / name, plugin / name)
    custom_icon = ROOT / "ime/pime/icon.ico"
    copyfile(custom_icon if custom_icon.is_file() else (RIME / "icon.ico"), plugin / "icon.ico")
    print("Local PIME + Rime runtime ready:", RUNTIME)


if __name__ == "__main__":
    prepare()
