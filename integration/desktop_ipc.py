"""Login-scoped control pipe. Anonymous clients cannot supply drafts or commands to run."""
import ctypes as ct
from ctypes import wintypes as wt
import hashlib
import json
import os
import queue
import threading
import time
from multiprocessing.shared_memory import SharedMemory

from interaction.ime.pime import mix_control as api


def _security():
    # TokenLogonSid identifies this interactive logon, including when another
    # desktop is signed into the same account. Never grant access to Everyone.
    adv = ct.windll.advapi32
    token = wt.HANDLE()
    if not adv.OpenProcessToken(ct.c_void_p(-1), 8, ct.byref(token)):
        raise ct.WinError()
    try:
        class Group(ct.Structure):
            _fields_ = [("count", wt.DWORD), ("sid", ct.c_void_p), ("attributes", wt.DWORD)]
        buf = ct.create_string_buffer(1024)
        if not adv.GetTokenInformation(token, 28, buf, len(buf), ct.byref(wt.DWORD())):
            raise ct.WinError()
        sid = ct.cast(buf, ct.POINTER(Group)).contents.sid
        text = ct.c_wchar_p()
        if not adv.ConvertSidToStringSidW(ct.c_void_p(sid), ct.byref(text)):
            raise ct.WinError()
        try:
            descriptor = ct.c_void_p()
            if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                    "D:P(A;;GA;;;" + text.value + ")", 1, ct.byref(descriptor), None):
                raise ct.WinError()
            return descriptor
        finally:
            ct.windll.kernel32.LocalFree(text)
    finally:
        ct.windll.kernel32.CloseHandle(token)


def listener(profile):
    import _winapi as win
    from multiprocessing.connection import PipeListener

    class PrivateListener(PipeListener):
        def _new_handle(self, first=False):
            class Security(ct.Structure):
                _fields_ = [("length", wt.DWORD), ("descriptor", ct.c_void_p), ("inherit", wt.BOOL)]
            desc = _security()
            try:
                sa = Security(ct.sizeof(Security), desc, False)
                flags = win.PIPE_ACCESS_DUPLEX | win.FILE_FLAG_OVERLAPPED
                if first:
                    flags |= win.FILE_FLAG_FIRST_PIPE_INSTANCE
                return win.CreateNamedPipe(self._address, flags,
                    win.PIPE_TYPE_MESSAGE | win.PIPE_READMODE_MESSAGE | 8,  # PIPE_REJECT_REMOTE_CLIENTS
                    win.PIPE_UNLIMITED_INSTANCES, api.SIZE, 512, 1000, ct.addressof(sa))
            finally:
                ct.windll.kernel32.LocalFree(desc)

    return PrivateListener(api.pipe_name(profile))


def validate(row):
    if not isinstance(row, dict) or type(row.get("version")) is not int or row["version"] != api.VERSION:
        raise ValueError("管理器版本不匹配")
    action = row.get("action")
    keys = {"version", "action"}
    if action == "language" and row.get("target") in api.LANGUAGES:
        keys.add("target")
    elif action not in ("prepare", "settings", "status", "exit"):
        raise ValueError("不支持此操作")
    if set(row) != keys:
        raise ValueError("控制消息字段无效")
    return row


class Channel:
    """Single owner per login. Marshal requests to the manager main thread."""
    def __init__(self, profile):
        self.pending = queue.Queue(maxsize=16)
        self.page = SharedMemory(name="Local\\" + api.address(profile), create=True, size=api.SIZE)
        try:
            self.pipe = listener(profile)
        except Exception:
            self.page.close()
            raise
        self.closed = False
        self.clients = threading.BoundedSemaphore(12)
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self):
        while not self.closed:
            try:
                stream = self.pipe.accept()
            except (OSError, ValueError, IndexError):
                if not self.closed:
                    time.sleep(.1)
                continue
            if not self.clients.acquire(False):
                stream.close()
            else:
                threading.Thread(target=self._handle, args=(stream,), daemon=True).start()

    def _handle(self, stream):
        try:
            with stream:
                if not stream.poll(1):
                    return
                row = validate(json.loads(stream.recv_bytes(512)))
                answer = queue.Queue(maxsize=1)
                self.pending.put_nowait((row, answer, time.monotonic() + 1.5))
                stream.send_bytes(answer.get(timeout=1.8))
        except (OSError, EOFError, ValueError, TypeError, queue.Empty, queue.Full, RecursionError):
            pass
        finally:
            self.clients.release()

    def publish(self, state):
        row = dict(state, version=api.VERSION, tick=time.monotonic())
        raw = json.dumps(row, ensure_ascii=False, allow_nan=False).encode()
        if len(raw) + 32 > api.SIZE:
            raise ValueError("管理器状态过长")
        self.page.buf[:] = (hashlib.sha256(raw).digest() + raw).ljust(api.SIZE, b"\0")
        return raw

    def process(self, dispatch, status):
        for _ in range(16):
            try:
                row, answer, deadline = self.pending.get_nowait()
            except queue.Empty:
                break
            if time.monotonic() >= deadline:
                continue
            try:
                dispatch(row)
                answer.put_nowait(self.publish(status()))
            except (RuntimeError, OSError, ValueError) as exc:
                message = str(exc) if not isinstance(exc, OSError) else "保存设置失败，请检查用户目录权限"
                answer.put_nowait(json.dumps(dict(version=api.VERSION, error=message)).encode())

    def close(self):
        self.closed = True
        self.page.buf[0] ^= 255
        self.page.close()
        self.pipe.close()
