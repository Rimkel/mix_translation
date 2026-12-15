"""Exercise the installed TSF service in one disposable process, without typing."""
from ctypes import wintypes as wt
import ctypes as ct
from datetime import datetime, timezone
import json
import subprocess
import sys
import time

import manage
import tsf


def pump(seconds):
    events = ct.WinDLL("user32", winmode=0x800)
    msg = wt.MSG()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while events.PeekMessageW(ct.byref(msg), None, 0, 0, 1):
            events.TranslateMessage(ct.byref(msg))
            events.DispatchMessageW(ct.byref(msg))
        time.sleep(.01)


def keyboard_service(thread_mgr):
    """Which foreground text service did TSF assign to this thread's key events?"""
    iid = tsf._Guid.parse("AA80E7F0-2021-11D2-93E0-0060B067B86E")
    mgr, clsid = tsf._PTR(), tsf._Guid()
    tsf._check(tsf._call(thread_mgr, 0, ct.pointer(iid), ct.pointer(mgr)),
               "QueryInterface(ITfKeystrokeMgr)")
    try:
        hr = tsf._call(mgr, 5, ct.pointer(clsid))
        return dict(foreground_hr=hr, keyboard_matches=hr == 0 and str(clsid) == tsf.CLSID)
    finally:
        tsf._call(mgr, 2)


def local_activation():
    """Do not request a session-wide switch or change the default keyboard."""
    kernel = ct.WinDLL("kernel32", winmode=0x800)
    kernel.GetModuleHandleW.restype = ct.c_void_p
    kernel.GetModuleHandleW.argtypes = [ct.c_wchar_p]
    path = str(manage.ROOT / "x64/PIMETextService.dll")
    with tsf._api() as api:
        if not api.user_enabled():
            raise RuntimeError("Enable the installed user profile before this test")
        with tsf._create(tsf._system_dll("ole32.dll"),
                         "529A9E6B-6587-4F23-AB9E-9C7D683E3C50",
                         "AA80E801-2021-11D2-93E0-0060B067B86E") as thread_mgr:
            client = tsf._DWORD()
            tsf._check(tsf._call(thread_mgr, 3, ct.pointer(client)), "ThreadMgr::Activate")
            try:
                before = bool(kernel.GetModuleHandleW(path))
                # TF_IPPMF_FORPROCESS, TF_IPPMF_ENABLEPROFILE. Only run in
                # a test process with an already enabled Simplified Chinese TIP.
                result = tsf._call(api.profiles, 3, tsf._DWORD(1), tsf._WORD(tsf.LANGID),
                                   api.clsid, api.profile, tsf._PTR(), tsf._DWORD(0x10000001))
                pump(.8)
                profile = tsf._Profile()
                hr = tsf._call(api.profiles, 10, ct.pointer(tsf._Guid.parse(tsf.KEYBOARD)),
                               ct.pointer(profile))
                return dict(activate_hr=result, active_query_hr=hr, language=profile.langid,
                            active_matches=hr == 0 and str(profile.clsid) == tsf.CLSID
                            and str(profile.guid) == tsf.PROFILE and profile.langid == tsf.LANGID,
                            flags=profile.flags, loaded_before=before,
                            loaded_after=bool(kernel.GetModuleHandleW(path)),
                            **keyboard_service(thread_mgr))
            finally:
                tsf._call(thread_mgr, 4)


def keyboard_open_probe():
    """Simulate a closed keyboard on a private launcher connection.

    Consume the reply locally, without a TSF editor or OS keyboard changes.
    """
    closed = dict(method="onActivate", isKeyboardOpen=False)
    messages = [
        dict(method="init", id=tsf.PROFILE, isWindows8Above=True, isConsole=False,
             isMetroApp=False, isUiLess=False),
        closed, dict(method="onKeyboardStatusChanged", opened=True),
        dict(method="onKeyboardStatusChanged", opened=False),
        dict(method="onDeactivate"), closed, dict(method="onDeactivate"),
    ]
    requests = []
    with open(manage.PIPE, "r+b", buffering=0) as pipe:
        manage.mix_start.verify_peer(pipe, manage.ROOT)
        for seq, packet in enumerate(messages, 1):
            pipe.write((json.dumps(dict(packet, seqNum=seq)) + "\n").encode("ascii"))
            reply = json.loads(pipe.readline(128 * 1024))
            if (not reply.get("success") or reply.get("seqNum") != seq
                    or reply.get("commitString") or reply.get("compositionString")):
                raise RuntimeError(f"Mix keyboard check failed at message {seq}")
            if "openKeyboard" in reply:
                requests.append((seq, reply["openKeyboard"]))
    if requests != [(2, True)]:
        raise RuntimeError("Expected a single keyboard open request on first activation")
    return dict(simulated_status=True, first_open_requested=True, manual_close_respected=True)


def report():
    files = manage.machine.check_owner()
    for name, expected in files.items():
        manage.package.verify(manage.ROOT / name, expected)
    data = dict(at=datetime.now(timezone.utc).isoformat(), files_verified=len(files),
                before=manage.status())
    for arch, python in (("x64", sys.executable), ("x86", str(manage.ROOT / "python/python3/python.exe"))):
        entry = json.loads(subprocess.check_output([python, "-B", str(manage.HERE / "check.py")],
                                                    timeout=20))
        if entry["arch"] != arch or not entry["com_registered"]:
            raise RuntimeError(f"Unexpected COM registration for {arch}")
        entry.pop("tsf")
        data[arch] = entry
    manage.launcher_check()
    data["launcher_handshake"] = True
    if "python/mix_start.py" in files:
        data["keyboard_open"] = json.loads(subprocess.check_output(
            [sys.executable, "-B", __file__, "--keyboard-probe"], timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW))
    data["local_process"] = local_activation()
    data["fresh_process"] = manage.fresh_status()
    return data


if __name__ == "__main__":
    print(json.dumps(keyboard_open_probe() if sys.argv[1:] == ["--keyboard-probe"] else report(),
                     indent=2))
