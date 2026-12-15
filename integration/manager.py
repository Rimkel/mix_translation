"""Mix desktop entry point. A per-login owner, no control-channel draft text."""
from __future__ import annotations

import argparse
import ctypes as ct
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from time import monotonic, sleep

BASE = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path[:0] = [str(BASE), str(BASE / "interaction/src")]

from integration.desktop_ipc import Channel, api
from integration.native_session import native_session
from integration.service import JavaService


def login_key():
    """PIME deliberately does not forward its environment's credentials."""
    import winreg
    for hive, subkey in ((winreg.HKEY_CURRENT_USER, "Environment"),
                         (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(hive, subkey) as handle:
                value, kind = winreg.QueryValueEx(handle, "DEEPSEEK_API_KEY")
            if kind == winreg.REG_SZ and value.strip():
                return value.strip()
        except OSError:
            pass
    return None


def check_health(java):
    conn = HTTPConnection("127.0.0.1", java.ready["port"], timeout=2)
    try:
        conn.request("GET", "/health")
        res = conn.getresponse()
        data = json.loads(res.read(4097))
        if (res.status != 200 or data.get("instance_id") != java.ready["instance_id"]
                or data.get("status") != "ok" or data.get("schema_version") != "1.0"):
            raise RuntimeError("实例校验失败")
    finally:
        conn.close()


class Engine:
    """One worker owns both the process and its lease, including on early exits."""
    def __init__(self, profile, model="deepseek", idle=180, key=login_key):
        self.profile, self.model, self.idle, self.key = profile, model, idle, key
        self.lock = Lock()
        self.cancel = Event()
        self.worker = None
        self.state, self.message, self.info = "idle", "待机", None
        self.started_ms = None
        self.deadline = 0
        self.retry = 0

    def status(self):
        with self.lock:
            return dict(state=self.state, message=self.message, started_ms=self.started_ms,
                        instance_id=self.info["instance_id"] if self.info else None)

    def prepare(self):
        with self.lock:
            if self.cancel.is_set():
                return
            # A request may take 35 s followed by a visible preview for 30 s.
            self.deadline = monotonic() + max(70, self.idle)
            if self.state in ("idle", "failed") and monotonic() >= self.retry:
                self.state, self.message = "starting", "正在准备翻译服务"
                self.worker = Thread(target=self._run, name="MixJava", daemon=True)
                self.worker.start()

    def ensure_service(self):
        """Polled by the selector after confirmation, never while selecting."""
        with self.lock:
            if self.state in ("stopping", "stopped") or (self.state == "failed" and monotonic() < self.retry):
                raise RuntimeError(self.message)
            if self.info:
                self.deadline = max(self.deadline, monotonic() + self.idle)
                return dict(self.info)
        self.prepare()
        return None

    def keep_alive(self):
        with self.lock:
            self.deadline = max(self.deadline, monotonic() + self.idle)

    def _run(self):
        started = monotonic()
        error = "服务启动失败，请检查安装并重新预览"
        try:
            key = self.key() if self.model == "deepseek" else None
            if not key and self.model == "deepseek":
                error = "缺少 DeepSeek 密钥，请配置用户环境变量后重新预览"
                raise RuntimeError()
            with TemporaryDirectory(dir=self.profile, prefix="service-") as folder, JavaService(
                    Path(folder), model=self.model, managed=True, key=key, cancel=self.cancel) as java:
                check_health(java)
                instance = java.ready["instance_id"]
                error = "其他启动器正在使用输入法，请先关闭旧会话"
                with native_session(java, "quick-" + instance, "zh-CN", self.model, enabled=True):
                    error = "翻译服务已退出，请重新预览"
                    with self.lock:
                        if self.cancel.is_set():
                            return
                        self.started_ms = round((monotonic() - started) * 1000)
                        self.info = dict(url=java.url, instance_id=instance)
                        self.deadline = monotonic() + self.idle
                        self.state, self.message = "ready", "翻译服务就绪"
                    while not self.cancel.wait(.15):
                        if java.process.poll() is not None:
                            raise RuntimeError()
                        with self.lock:
                            if monotonic() >= self.deadline:
                                self.info = None
                                self.state, self.message = "stopping", "服务回收中，请稍后再试"
                                break
            error = None
        except Exception:
            # Expose only local, fixed error codes/messages.
            pass
        finally:
            with self.lock:
                self.info = None
                if self.cancel.is_set():
                    self.state, self.message = "stopped", "管理器已退出"
                elif error:
                    self.state, self.message, self.retry = "failed", error, monotonic() + 1
                else:
                    self.state, self.message = "idle", "待机"

    def close(self):
        with self.lock:
            self.cancel.set()
            self.info = None
            self.state, self.message = "stopped", "管理器已退出"
        if self.worker:
            self.worker.join(10)


def own_children():
    """This process is a dedicated host. Reap its descendants even on a crash."""
    import ctypes.wintypes as wt
    kernel = ct.windll.kernel32
    kernel.CreateJobObjectW.restype = wt.HANDLE
    job = wt.HANDLE(kernel.CreateJobObjectW(None, None))
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, x64 only. Keep the handle open
    # until process teardown so a forced exit also stops Java and OCR.
    limits = (ct.c_uint32 * 36)()
    limits[4] = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not job or ct.sizeof(ct.c_void_p) != 8
            or not kernel.SetInformationJobObject(job, 9, limits, ct.sizeof(limits))
            or not kernel.AssignProcessToJobObject(job, wt.HANDLE(-1))):
        raise ct.WinError()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--settings", action="store_true")
    parser.add_argument("--login", action="store_true")
    parser.add_argument("--test-mock", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    os.environ.pop("DEEPSEEK_API_KEY", None)
    if ct.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("请以普通账户运行 Mix")
    if args.test_mock and (BASE / "runtime").exists():
        raise RuntimeError("安装版不支持测试模型")
    profile = Path(os.environ["LOCALAPPDATA"]) / "MixTranslationIME"
    if not profile.is_absolute():
        raise ValueError("用户目录无效")
    profile.mkdir(parents=True, exist_ok=True)
    try:
        channel = Channel(profile)
    except FileExistsError:
        if args.settings:
            api.request(profile, "settings")
        return 0
    engine = Engine(profile, "mock" if args.test_mock else "deepseek")
    try:
        own_children()
        from integration.desktop_settings import Settings
        settings = Settings(profile)
        if args.login and not settings.data["login"]:
            return 0
        from integration.tray import run
        return run(channel, engine, settings, args)
    finally:
        channel.close()
        engine.close()


if __name__ == "__main__":
    raise SystemExit(main())
