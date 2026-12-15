"""Manage the single Mix Translation PIME profile on Windows x64.

Machine installation owns the COM server and files separately. Register the
profile before enabling it as the desktop user. Disable it as that user before
unregistering. Use a fresh process for status after changes (TSF caches data).
Running this module directly only reads the TSF catalog.
"""
from contextlib import contextmanager
import ctypes as ct
import json
from pathlib import Path
import sys
from uuid import UUID


CLSID = "{35F67E9D-A54D-4177-9697-8B0AB71A9E04}"  # PIMETextService
PROFILE = "{7DE9EAF7-E317-4D6D-933E-54485B7441D4}"
LANGID = 0x0804
TIP = f"{LANGID:04X}:{CLSID}{PROFILE}"
NAME = "Mix Translation · 翻译拼音"

# Capabilities of PIME's native text service (EasyIME/libIME2 ImeModule.cpp).
# No secure-mode, password, default-user or default-keyboard registration.
KEYBOARD = "{34745C63-B2F0-4784-8B67-5E12C8701A31}"
CATEGORIES = (
    KEYBOARD,
    "{046B8C80-1647-40F7-9B21-B93B81AABC1B}",  # DISPLAYATTRIBUTEPROVIDER
    "{CCF05DD7-4A87-11D7-A6E2-00065B84435C}",  # INPUTMODECOMPARTMENT
    "{49D2F9CF-1F5E-11D7-A6D3-00065B84435C}",  # UIELEMENTENABLED
    "{13A016DF-560B-46CD-947A-4C3AF1E0E35D}",  # IMMERSIVESUPPORT
    "{25504FB4-7BAB-4BC1-9C69-CF81890F0EF5}",  # SYSTRAYSUPPORT
)
_PROFILES = ("33C53A50-F456-4884-B049-85FD643ECFED", "71C6E74C-0F28-11D8-A82A-00065B84435C")
_LANGUAGE = (_PROFILES[0], "1F02B6C5-7842-4EE6-8A0B-9A24183A95CA")
_CATEGORIES = ("A4B544A1-438D-4B41-9325-869523E2D6C7", "C3ACEFB5-F69D-4905-938F-FCADCF4BE830")
_DWORD, _WORD, _PTR, _WSTR = ct.c_uint32, ct.c_uint16, ct.c_void_p, ct.c_wchar_p


class _Guid(ct.Structure):
    _fields_ = [("data", _DWORD * 4)]

    @classmethod
    def parse(cls, text):
        return cls.from_buffer_copy(UUID(text).bytes_le)

    def __str__(self):
        return "{" + str(UUID(bytes_le=bytes(self))).upper() + "}"


class _Profile(ct.Structure):
    # TF_INPUTPROCESSORPROFILE in msctf.h. HKL fields use native pointer alignment.
    _fields_ = [
        ("kind", _DWORD), ("langid", _WORD), ("clsid", _Guid), ("guid", _Guid),
        ("category", _Guid), ("substitute", _PTR), ("caps", _DWORD),
        ("layout", _PTR), ("flags", _DWORD),
    ]


def _system_dll(name):
    if sys.platform != "win32" or ct.sizeof(_PTR) != 8:
        raise RuntimeError("64-bit Windows Python required")
    return ct.WinDLL(name, winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32


def _check(result, name):
    if result != 0:
        raise OSError(f"{name} failed (HRESULT 0x{result & 0xFFFFFFFF:08X})")


def _call(obj, slot, *args):
    """Call one COM vtable slot with typed ctypes values, including 'this'."""
    vtable = ct.cast(obj, ct.POINTER(ct.POINTER(_PTR))).contents
    proto = ct.WINFUNCTYPE(ct.c_int32, _PTR, *(type(arg) for arg in args))
    return proto(vtable[slot])(obj, *args)


@contextmanager
def _create(ole, clsid, iid):
    obj = _PTR()
    _check(ole.CoCreateInstance(ct.byref(_Guid.parse(clsid)), None, 1,
                                ct.byref(_Guid.parse(iid)), ct.byref(obj)), "CoCreateInstance")
    try:
        yield obj
    finally:
        _call(obj, 2)  # IUnknown::Release


def _items(enum, item_type, slot):
    try:
        while True:
            item, fetched = item_type(), _DWORD()
            hr = _call(enum, slot, _DWORD(1), ct.pointer(item), ct.pointer(fetched))
            if hr == 1 and not fetched.value:  # S_FALSE
                break
            _check(hr, "Next")
            if fetched.value != 1:
                raise RuntimeError("Incomplete TSF enumeration")
            yield item
    finally:
        _call(enum, 2)


class _Tsf:
    def __init__(self, profiles, categories):
        self.profiles = profiles
        self.categories = categories
        self.clsid = ct.pointer(_Guid.parse(CLSID))
        self.profile = ct.pointer(_Guid.parse(PROFILE))

    def list_profiles(self):
        enum = _PTR()
        # Language 0 includes other PIME profiles in all languages.
        _check(_call(self.profiles, 6, _WORD(0), ct.pointer(enum)), "EnumProfiles")
        # IEnumTfInputProcessorProfiles puts Clone *before* Next.
        return [p for p in _items(enum, _Profile, 4) if p.kind == 1 and str(p.clsid) == CLSID]

    def list_categories(self):
        enum = _PTR()
        _check(_call(self.categories, 5, self.clsid, ct.pointer(enum)), "EnumCategoriesInItem")
        return [str(category) for category in _items(enum, _Guid, 3)]  # IEnumGUID

    def user_enabled(self):
        with _create(_system_dll("ole32.dll"), *_LANGUAGE) as interface:
            value = _DWORD()
            _check(_call(interface, 18, self.clsid, _WORD(LANGID), self.profile,
                         ct.pointer(value)), "IsEnabledLanguageProfile")
            return bool(value.value)

    def refresh_user(self):
        with _create(_system_dll("ole32.dll"), *_LANGUAGE) as interface:
            _check(_call(interface, 17, self.clsid, _WORD(LANGID), self.profile,
                         _DWORD(1)), "EnableLanguageProfile")

    def register_profile(self, icon):
        # bEnabledByDefault controls availability, not which keyboard is
        # selected. No substitute HKL, preferred layout or default selection.
        _check(_call(self.profiles, 8, self.clsid, _WORD(LANGID), self.profile,
                     _WSTR(NAME), _DWORD(len(NAME)), _WSTR(icon),
                     _DWORD(len(icon.encode("utf-16-le")) // 2), _DWORD(0),
                     _PTR(), _DWORD(0), _DWORD(1), _DWORD(0)), "RegisterProfile")

    def enable_machine_profile(self):
        """Migrate installations made with bEnabledByDefault=FALSE in place."""
        with _create(_system_dll("ole32.dll"), *_LANGUAGE) as interface:
            _check(_call(interface, 19, self.clsid, _WORD(LANGID), self.profile,
                         _DWORD(1)), "EnableLanguageProfileByDefault")

    def unregister_profile(self):
        # TF_URP_ALLPROFILES must never be set.
        _check(_call(self.profiles, 9, self.clsid, _WORD(LANGID), self.profile,
                     _DWORD(0)), "UnregisterProfile")

    def category(self, guid, add):
        _check(_call(self.categories, 3 if add else 4, self.clsid,
                     ct.pointer(_Guid.parse(guid)), self.clsid),
               "RegisterCategory" if add else "UnregisterCategory")


@contextmanager
def _api():
    ole = _system_dll("ole32.dll")
    ole.CoInitializeEx.argtypes = [_PTR, _DWORD]
    ole.CoCreateInstance.argtypes = [_PTR, _PTR, _DWORD, _PTR, _PTR]
    ole.CoUninitialize.restype = None
    init = ole.CoInitializeEx(None, 2)
    if init not in (0, 1, -2147417850):  # RPC_E_CHANGED_MODE means already initialized as MTA
        _check(init, "CoInitializeEx")
    try:
        with _create(ole, *_PROFILES) as profiles, _create(ole, *_CATEGORIES) as categories:
            yield _Tsf(profiles, categories)
    finally:
        if init in (0, 1):
            ole.CoUninitialize()


def _machine_profiles():
    """Second, read-only guard. Restricted desktops can omit TIPs from EnumProfiles."""
    import winreg

    def subkeys(key):
        return [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]

    try:
        base = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                              rf"SOFTWARE\Microsoft\CTF\TIP\{CLSID}\LanguageProfile")
    except FileNotFoundError:
        return set()
    profiles = set()
    with base:
        for language in subkeys(base):
            with winreg.OpenKey(base, language) as key:
                for profile in subkeys(key):
                    profiles.add(f"{int(language, 16):04X}:{CLSID}{profile.upper()}")
    return profiles


def machine_enabled():
    """Read the machine initial value separately from user and desktop state."""
    import winreg
    path = (rf"SOFTWARE\Microsoft\CTF\TIP\{CLSID}\LanguageProfile"
            rf"\0x{LANGID:08X}\{PROFILE}")
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            value, kind = winreg.QueryValueEx(key, "Enable")
    except FileNotFoundError:
        return None
    return bool(value) if kind == winreg.REG_DWORD else None


def _status(api):
    categories = sorted(api.list_categories())
    machine = _machine_profiles()
    ours, foreign = None, machine - {TIP}
    for item in api.list_profiles():
        if item.langid == LANGID and str(item.guid) == PROFILE:
            ours = item
        else:
            foreign.add(f"{item.langid:04X}:{CLSID}{item.guid}")
    flags = ours.flags if ours else 0
    return dict(tip=TIP, registered=ours is not None or TIP in machine,
                enumerated=ours is not None, enabled=bool(flags & 2),
                machine_enabled=machine_enabled() if TIP in machine else None,
                user_enabled=api.user_enabled() if ours else False,
                active=bool(flags & 1), keyboard=KEYBOARD in categories,
                categories=categories, foreign_profiles=sorted(foreign))


def status():
    """Read TSF state in the calling process. No activation or registration."""
    with _api() as api:
        return _status(api)


def register(icon: str):
    """Register only on a clean machine catalog. The caller owns COM setup."""
    path = Path(icon)
    if not path.is_absolute() or not path.is_file():
        raise ValueError("Expected an installed, absolute icon file")
    with _api() as api:
        state = _status(api)
        if state["registered"] or state["foreign_profiles"] or state["categories"]:
            raise RuntimeError("Existing PIME service or profile detected")
        api.register_profile(str(path))
        added = []
        try:
            for guid in CATEGORIES:
                api.category(guid, True)
                added.append(guid)
        except Exception as exc:
            for guid in reversed(added):
                try:
                    api.category(guid, False)
                except OSError as failure:
                    exc.add_note(f"Rollback {guid}: {failure}")
            try:
                api.unregister_profile()
            except OSError as failure:
                exc.add_note(f"Rollback {PROFILE}: {failure}")
            raise


def unregister():
    """Unregister only this profile. Shared PIME components block removal."""
    with _api() as api:
        state = _status(api)
        if state["foreign_profiles"] or set(state["categories"]).difference(CATEGORIES):
            raise RuntimeError("Another PIME profile or category exists, refusing removal")
        if state["registered"]:
            for guid in reversed(CATEGORIES):
                if guid in state["categories"]:
                    api.category(guid, False)
            api.unregister_profile()


def _set_enabled(flags):
    install = _system_dll("input.dll").InstallLayoutOrTip
    install.argtypes = [_WSTR, _DWORD]
    install.restype = ct.c_int32
    if not install("0x" + TIP, flags):
        raise OSError(f"InstallLayoutOrTip failed (flags={flags})")


def invalidate_cache():
    invalidate = _system_dll("msctf.dll").TF_InvalidAssemblyListCacheIfExist
    invalidate.argtypes = []
    invalidate.restype = ct.c_int32
    _check(invalidate(), "TF_InvalidAssemblyListCacheIfExist")


def enable():
    """Add the profile for the caller, preserving the default and other IMEs."""
    if not status()["registered"]:
        raise RuntimeError("Register Mix Translation before enabling")
    _set_enabled(0)
    with _api() as api:
        api.refresh_user()


def disable():
    """Remove only Mix Translation from the caller's enabled keyboards."""
    _set_enabled(1)  # ILOT_UNINSTALL


if __name__ == "__main__":
    print(json.dumps(status(), ensure_ascii=False))
