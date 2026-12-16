"""Small elevated half of the E3 installer. No network, shell or user settings."""
import argparse
import ctypes
import json
from pathlib import Path
import shutil
import sys
import winreg

if __package__:
    from . import package, tsf
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import package
    import tsf


def program_files(folder):
    path = ctypes.create_unicode_buffer(32768)
    if ctypes.WinDLL("shell32", winmode=0x800).SHGetFolderPathW(None, folder, None, 0, path):
        raise OSError("Cannot determine the system Program Files directory")
    return Path(path.value)


ROOT = program_files(0x26) / "MixTranslationIME"
OTHER = program_files(0x2A) / "PIME"
VIEWS = {"x64": winreg.KEY_WOW64_64KEY, "x86": winreg.KEY_WOW64_32KEY}
CLSID_KEY = r"SOFTWARE\Classes\CLSID" + "\\" + tsf.CLSID
SERVER = CLSID_KEY + r"\InprocServer32"
MACHINE = winreg.HKEY_LOCAL_MACHINE
OWNER = "mix-manifest.json"


def com_path(arch, hive=MACHINE):
    try:
        with winreg.OpenKey(hive, CLSID_KEY, 0, winreg.KEY_READ | VIEWS[arch]):
            pass
    except FileNotFoundError:
        return None
    try:
        with winreg.OpenKey(hive, SERVER, 0, winreg.KEY_READ | VIEWS[arch]) as key:
            return winreg.QueryValueEx(key, None)[0]
    except FileNotFoundError:
        return "unidentified existing COM registration"


def require_clean():
    state = tsf.status()
    if (ROOT.exists() or ROOT.is_symlink() or OTHER.exists() or state["registered"]
            or state["foreign_profiles"] or state["categories"]
            or any(com_path(arch, hive) for arch in VIEWS for hive in (MACHINE, winreg.HKEY_CURRENT_USER))):
        raise RuntimeError("PIME or Mix Translation already present. No overwrite allowed.")


def check_owner():
    if ROOT.resolve(strict=True) != ROOT or OTHER.exists():
        raise RuntimeError("Unexpected shared or redirected installation")
    for arch in VIEWS:
        path = com_path(arch)
        if path and Path(path) != ROOT / arch / "PIMETextService.dll":
            raise RuntimeError("Foreign COM server. No change made.")
    manifest = json.loads((ROOT / OWNER).read_text("utf-8"))
    for name, expected in package.SIGNED.items():
        if manifest.get(name) != expected:
            raise RuntimeError("Unknown installation owner")
        package.verify(ROOT / name, expected)
    # Never recursively remove user-added files or a substituted subdirectory.
    entries = list(ROOT.rglob("*"))
    if any(p.resolve(strict=True) != p for p in entries):
        raise RuntimeError("Unexpected link in installation")
    actual = {p.relative_to(ROOT).as_posix() for p in entries if p.is_file()}
    if actual != set(manifest) | {OWNER}:
        raise RuntimeError("Unrecognized files found. Refusing to remove them.")
    return manifest


def remove_com(arch):
    path = com_path(arch)
    if path and Path(path) != ROOT / arch / "PIMETextService.dll":
        raise RuntimeError("Unexpected COM owner")
    if path:
        winreg.DeleteKeyEx(MACHINE, SERVER, VIEWS[arch])
        winreg.DeleteKeyEx(MACHINE, CLSID_KEY, VIEWS[arch])


def install(expected):
    require_clean()
    package.deploy(ROOT, expected)
    created = []
    try:
        for arch, view in VIEWS.items():
            if com_path(arch):
                raise RuntimeError("PIME server appeared during setup")
            with winreg.CreateKeyEx(MACHINE, SERVER, 0, winreg.KEY_WRITE | view) as key:
                winreg.SetValueEx(key, None, 0, winreg.REG_SZ, str(ROOT / arch / "PIMETextService.dll"))
                created.append(arch)
                winreg.SetValueEx(key, "ThreadingModel", 0, winreg.REG_SZ, "Apartment")
        tsf.register(str(ROOT / package.BRANDING))
    except Exception:
        for arch in reversed(created):
            remove_com(arch)
        check_owner()
        shutil.rmtree(ROOT)
        raise


def repair():
    """Repair the single machine-side flag without unregistering any profile."""
    manifest = check_owner()
    for name, digest in manifest.items():
        package.verify(ROOT / name, digest)
    if any(not com_path(view) for view in VIEWS):
        raise RuntimeError("Incomplete COM registration")
    with tsf._api() as api:
        state = tsf._status(api)
        if (not state["registered"] or state["foreign_profiles"]
                or set(state["categories"]) != set(tsf.CATEGORIES)
                or state["machine_enabled"] is None):
            raise RuntimeError("Expected the dedicated Mix registration")
        if not state["machine_enabled"]:
            api.enable_machine_profile()
    if not tsf.machine_enabled():
        raise RuntimeError("Machine profile could not be enabled")


def _notify_branding():
    """Refresh only the registered icon file. The caller also refreshes TSF."""
    notify = ctypes.WinDLL("shell32", winmode=0x800).SHChangeNotify
    notify.argtypes = [ctypes.c_long, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_void_p]
    notify.restype = None
    # SHCNE_UPDATEITEM, SHCNF_PATHW | SHCNF_FLUSHNOWAIT
    notify(0x2000, 0x3005, str(ROOT / package.BRANDING), None)


def update(expected):
    """Update the local service, test host and icon. Keep signed binaries intact."""
    old = check_owner()
    state = tsf.status()
    if (not state["registered"] or state["active"] or state["foreign_profiles"]
            or set(state["categories"]) != set(tsf.CATEGORIES)):
        raise RuntimeError("Expected an inactive Mix registration")
    for name, digest in old.items():
        package.verify(ROOT / name, digest)
    manifest = package.CACHE / OWNER
    package.verify(manifest, expected)
    new = json.loads(manifest.read_text("utf-8"))
    allowed = {package.EDITOR, package.BRANDING, "python/server.py", "python/mix_start.py",
               *(package.PLUGIN + "/" + n for n in ("focus.py", "translation_ime.py", "ime_draft.py",
                                                    "java_preview.py", "preview_window.py", "mix_control.py",
                                                    "ime_commands.py", "mix_theme.py", "gdiplus_hud.py",
                                                    "candidate_window.py", "icon.ico", "protocol.py"))}
    if not isinstance(new, dict) or (set(old) - set(new)) or any(
        k not in allowed and (k not in old or old[k] != v) for k, v in new.items()
    ):
        raise RuntimeError("Runtime change requires a fresh installation")
    if package.BRANDING not in old:
        raise RuntimeError("Missing embedded icon. Reinstall with this version.")
    # Some upgrades installed the new plugin ICO but kept the old Rime DLL.
    # Windows uses the actual DLL resources at the registered IconFile path.
    if package.ICON not in new:
        raise RuntimeError("Missing Mix icon")
    if old.get(package.ICON) == new[package.ICON] and package.branding_matches(ROOT):
        new[package.BRANDING] = old[package.BRANDING]
    changed = [k for k in new if old.get(k) != new[k]]
    # Store rollback copies in memory. Only the files above are eligible.
    backups = {}
    temp = ROOT / (OWNER + ".new")
    try:
        for name in changed:
            source = (package.HERE / Path(name).name
                      if name in ("python/server.py", "python/mix_start.py") else package.CACHE / name)
            package.verify(source, new[name])
            path = ROOT / name
            backup = path.read_bytes() if name in old else None
            data = source.read_bytes()
            with path.open("wb" if name in old else "xb") as dest:
                backups[path] = backup
                dest.write(data)
            package.verify(path, new[name])
        if not package.branding_matches(ROOT):
            raise RuntimeError("Updated branding does not match the Mix icon")
        with temp.open("x", encoding="utf-8") as output:
            json.dump(new, output, indent=2)
        temp.replace(ROOT / OWNER)
    except Exception:
        temp.unlink(missing_ok=True)
        for path, data in reversed(backups.items()):
            if data is None:
                path.unlink(missing_ok=True)
            elif path.read_bytes() != data:
                path.write_bytes(data)
        raise
    if package.BRANDING in changed:
        _notify_branding()


def uninstall():
    manifest = check_owner()
    for name, expected in manifest.items():
        package.verify(ROOT / name, expected)
    # A locked in-process DLL may still be mapped after switching keyboards.
    # Check for sharing violations before removing any registration or files.
    for name in manifest:
        if Path(name).suffix.lower() in (".dll", ".pyd", ".exe"):
            with (ROOT / name).open("r+b"):
                pass
    tsf.unregister()
    for arch in VIEWS:
        remove_com(arch)
    shutil.rmtree(ROOT)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["install", "uninstall", "update", "repair"])
    parser.add_argument("--digest")
    args = parser.parse_args()
    if not ctypes.windll.shell32.IsUserAnAdmin() or ctypes.sizeof(ctypes.c_void_p) != 8:
        raise RuntimeError("Run through the 64-bit installer and accept the Windows UAC prompt")
    if args.action == "install":
        install(args.digest)
    elif args.action == "update":
        update(args.digest)
    elif args.action == "repair":
        repair()
    else:
        uninstall()
