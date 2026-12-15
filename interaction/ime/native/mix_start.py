"""One-shot Mix login and health check. Also runs in installed x86 pythonw.

Keep this file independent of the workspace, GUI, installer and user imports.
PIME itself owns the long-running watchdog. No key events are generated here.
"""
import ctypes as ct
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys
import os
import time


PROFILE = "{7DE9EAF7-E317-4D6D-933E-54485B7441D4}"
LAUNCHER_HASH = "0d8379284e1ae143070a513bee1949b912f0d24f5a909311a6cfa42ef70904bc"


def pipe_name():
    # Match PIMEClient and PIMELauncher, including an account renamed since logon.
    name = ct.create_unicode_buffer(257)
    size = ct.c_uint32(len(name))
    if not ct.windll.advapi32.GetUserNameW(name, ct.byref(size)):
        raise ct.WinError()
    return rf"\\.\pipe\{name.value}\PIME\Launcher"


def pipe_ready():
    return bool(ct.windll.kernel32.WaitNamedPipeW(pipe_name(), 100))


def verify_peer(pipe, root):
    """Do not mistake another PIME installation or session for this one."""
    import msvcrt
    kernel = ct.windll.kernel32
    pid, session, own = ct.c_uint32(), ct.c_uint32(), ct.c_uint32()
    handle = ct.c_void_p(msvcrt.get_osfhandle(pipe.fileno()))
    if not (kernel.GetNamedPipeServerProcessId(handle, ct.byref(pid))
            and kernel.ProcessIdToSessionId(pid, ct.byref(session))
            and kernel.ProcessIdToSessionId(kernel.GetCurrentProcessId(), ct.byref(own))
            and session.value == own.value):
        raise RuntimeError("Unexpected Mix pipe session")
    kernel.OpenProcess.restype = ct.c_void_p
    process = kernel.OpenProcess(0x1000, False, pid)
    if not process:
        raise ct.WinError()
    try:
        path = ct.create_unicode_buffer(32768)
        length = ct.c_uint32(len(path))
        if (not kernel.QueryFullProcessImageNameW(ct.c_void_p(process), 0, path, ct.byref(length))
                or Path(path.value) != root / "PIMELauncher.exe"):
            raise RuntimeError("Unexpected Mix pipe server")
    finally:
        kernel.CloseHandle(ct.c_void_p(process))


def probe(root, *, session=False):
    # Opening a pipe alone doesn't start Rime. onActivate checks pinyin_simp.
    init = dict(method="init", id=PROFILE, isWindows8Above=True, isConsole=False,
                isMetroApp=False, isUiLess=False)
    if session:
        init["mixSessionProbe"] = True
    with open(pipe_name(), "r+b", buffering=0) as pipe:
        verify_peer(pipe, root)
        for seq, packet in enumerate((
            init,
            dict(method="onActivate", isKeyboardOpen=True),
            dict(method="onDeactivate"),
        ), 1):
            pipe.write((json.dumps(dict(packet, seqNum=seq)) + "\n").encode("ascii"))
            reply = json.loads(pipe.readline(128 * 1024))
            if not reply.get("success") or reply.get("seqNum") != seq or reply.get("commitString"):
                raise RuntimeError(f"Launcher probe failed at {packet['method']}")
            if session and seq == 1:
                if reply.get("mixSessionVersion") != 1:
                    return "outdated"
                digest = reply.get("mixSessionDigest")
        if session:
            return digest


def check(root):
    # A stalled named-pipe read must not strand login or the installer.
    subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--probe", str(root)],
                   timeout=15, check=True, creationflags=subprocess.CREATE_NO_WINDOW)


def launch(root):
    launcher = root / "PIMELauncher.exe"
    with launcher.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != LAUNCHER_HASH:
            raise RuntimeError("Unexpected PIMELauncher binary")
    subprocess.Popen([str(launcher)], cwd=root, env={k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"},
                     creationflags=subprocess.CREATE_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def ensure_launcher(root):
    if ct.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Mix must run as the desktop user")
    if pipe_ready():
        return
    launch(root)
    for _ in range(80):
        if pipe_ready():
            return
        time.sleep(.1)
    raise TimeoutError("Mix pipe unavailable")


def start(root):
    for delay in (0, 1, 4):
        time.sleep(delay)
        try:
            ensure_launcher(root)
            check(root)
            return
        except (OSError, subprocess.SubprocessError):
            if delay == 4:
                raise


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--probe":
        probe(Path(sys.argv[2]))
    elif len(sys.argv) == 1:
        start(Path(__file__).resolve().parents[1])
    else:
        raise SystemExit(2)
