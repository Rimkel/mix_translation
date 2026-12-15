"""Read-only PIME DLL smoke check. No registration, activation or keyboard events.

Run in a fresh x64 or x86 Python process. Without --dll, require the machine
COM registration and effective registration to name the installed DLL.
"""
import argparse
import ctypes as ct
from hashlib import file_digest
import json
import os
from pathlib import Path
import sys

if __package__:
    from . import tsf
else:
    # PIME's isolated embedded Python does not add the script directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import tsf
    finally:
        sys.path.pop(0)


ARCH = "x64" if ct.sizeof(ct.c_void_p) == 8 else "x86"
HASHES = {
    "x64": "1265B4F76268EBA82E4839FB8E9621F0F6103D9413F19E2C01E68AFB2EE394B5",
    "x86": "0C90EDBBE97736523A95D5BA9BA4745E487BEB9673A4ADA90AF8E0CB31A7B1AF",
}
RELATIVE = Path(ARCH, "PIMETextService.dll")
STAGED = Path(__file__).resolve().parents[2] / ".ime-runtime/tip" / RELATIVE
_PTR, _DWORD, _WSTR = ct.c_void_p, ct.c_uint32, ct.c_wchar_p
_FACTORY = tsf._Guid.parse("00000001-0000-0000-C000-000000000046")
_PROCESSOR = tsf._Guid.parse("AA80E7F7-2021-11D2-93E0-0060B067B86E")


def _system_dll(name):
    return ct.WinDLL(name, winmode=0x800, use_last_error=True)


def _installed_path():
    root = os.environ.get("ProgramW6432") or os.environ["ProgramFiles"]
    return Path(root) / "MixTranslationIME" / RELATIVE


def _registered_path_matches(installed):
    import winreg
    key = fr"CLSID\{tsf.CLSID}\InprocServer32"
    # Default registry view follows the Python process architecture.
    for hive, path in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\Classes\\" + key),
                       (winreg.HKEY_CLASSES_ROOT, key)):
        try:
            with winreg.OpenKey(hive, path) as server:
                value, kind = winreg.QueryValueEx(server, None)
                if kind != winreg.REG_SZ or Path(value) != installed:
                    return False
        except FileNotFoundError:
            return False
    return True


def _choose(dll, installed, registered):
    if dll is None and not registered:
        raise RuntimeError("COM registration missing or mismatched")
    path = Path(dll).absolute() if dll is not None else installed
    if path not in (installed, STAGED) or path.resolve(strict=True) != path:
        raise ValueError("Only the original staged or installed PIME DLL can be checked")
    return path


def _locked_file(path):
    """Deny writes and deletes between verification and LoadLibraryEx."""
    import msvcrt
    kernel = _system_dll("kernel32.dll")
    create = kernel.CreateFileW
    create.argtypes = [_WSTR, _DWORD, _DWORD, _PTR, _DWORD, _DWORD, _PTR]
    create.restype = _PTR
    handle = create(str(path), 0x80000000, 1, None, 3, 0, None)  # READ, SHARE_READ, OPEN_EXISTING
    if handle == _PTR(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(_PTR(handle))
        raise
    return os.fdopen(fd, "rb")


class _TrustFile(ct.Structure):
    _fields_ = [("size", _DWORD), ("file", _WSTR), ("handle", _PTR), ("subject", _PTR)]


class _TrustData(ct.Structure):
    _fields_ = [
        ("size", _DWORD), ("policy", _PTR), ("client", _PTR), ("ui", _DWORD),
        ("revocation", _DWORD), ("choice", _DWORD), ("file", ct.POINTER(_TrustFile)),
        ("action", _DWORD), ("state", _PTR), ("url", _WSTR), ("flags", _DWORD),
        ("context", _DWORD), ("signature", _PTR),
    ]


def _authenticode(path, file):
    import msvcrt
    verify = _system_dll("wintrust.dll").WinVerifyTrust
    verify.argtypes = [_PTR, _PTR, _PTR]
    verify.restype = ct.c_int32
    policy = tsf._Guid.parse("00AAC56B-CD44-11D0-8CC2-00C04FC295EE")
    item = _TrustFile(ct.sizeof(_TrustFile), str(path), msvcrt.get_osfhandle(file.fileno()), None)
    data = _TrustData(size=ct.sizeof(_TrustData), ui=2, choice=1, file=ct.pointer(item),
                      action=1, flags=0x1000)  # UI_NONE, CHOICE_FILE, VERIFY, CACHE_ONLY
    try:
        result = verify(-1, ct.byref(policy), ct.byref(data))
        if result != 0:
            raise OSError(f"Authenticode verification failed (0x{result & 0xFFFFFFFF:08X})")
    finally:
        data.action = 2  # WTD_STATEACTION_CLOSE
        verify(-1, ct.byref(policy), ct.byref(data))


def _instantiate(path):
    ole = _system_dll("ole32.dll")
    ole.CoInitializeEx.argtypes = [_PTR, _DWORD]
    ole.CoUninitialize.restype = None
    init = ole.CoInitializeEx(None, 2)
    if init not in (0, 1):
        tsf._check(init, "CoInitializeEx")
    try:
        # Load this verified file by absolute path with only System32 dependencies.
        module = ct.WinDLL(str(path), winmode=0x800)
        factory, processor = _PTR(), _PTR()
        get = module.DllGetClassObject
        get.argtypes = [_PTR, _PTR, _PTR]
        tsf._check(get(ct.byref(tsf._Guid.parse(tsf.CLSID)), ct.byref(_FACTORY),
                       ct.byref(factory)), "DllGetClassObject")
        if not factory:
            raise RuntimeError("Null IClassFactory")
        try:
            tsf._check(tsf._call(factory, 3, _PTR(), ct.pointer(_PROCESSOR),
                                 ct.pointer(processor)), "IClassFactory::CreateInstance")
            if not processor:
                raise RuntimeError("Null ITfTextInputProcessor")
            tsf._call(processor, 2)  # Release without Activate
        finally:
            tsf._call(factory, 2)
    finally:
        ole.CoUninitialize()


def check(dll=None):
    if sys.platform != "win32":
        raise RuntimeError("Windows required")
    installed = _installed_path()
    registered = _registered_path_matches(installed)
    path = _choose(dll, installed, registered)
    with _locked_file(path) as file:
        digest = file_digest(file, "sha256").hexdigest().upper()
        if digest != HASHES[ARCH]:
            raise ValueError("PIME DLL SHA-256 mismatch")
        file.seek(0)
        _authenticode(path, file)
        _instantiate(path)
    return dict(arch=ARCH, dll=str(path), sha256=digest, authenticode=True,
                com_registered=registered, factory=True, text_input_processor=True,
                activated=False, tsf=tsf.status() if ARCH == "x64" else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dll", type=Path, help="Pinned extracted or installed PIME DLL")
    try:
        print(json.dumps(check(parser.parse_args().dll)))
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
