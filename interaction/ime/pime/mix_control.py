"""Mix desktop control. No drafts, keystrokes, URLs or credentials on this channel.

snapshot() reads shared memory only. All calls that can wait for another
process are for background threads, never PIME edit sessions.
"""
import ctypes as ct
import hashlib
import json
from multiprocessing.shared_memory import SharedMemory
import os
from pathlib import Path
import re
import subprocess
from time import monotonic, sleep

from .mix_theme import CANDIDATE_COUNTS, COLOR_MODES, THEMES

VERSION = 1
SIZE = 8192
KEYS = dict(toggle="Ctrl+F7", preview="Ctrl+F8", confirm="Ctrl+F10",
            session="Ctrl+Alt+O", reselect="Ctrl+Alt+R", hide="Ctrl+Alt+H")
LANGUAGES = {"en": "英语", "ja": "日语", "ko": "韩语"}
_UI_DEFAULTS = dict(theme="ink_jade", color_mode="dark", candidate_count=7, custom_hud=True, user_dict=True)
_CORE_KEYS = frozenset({"version", "target", "hotkeys", "login", "self_authors", "ocr_languages", "opacity"})
_cache = dict(target="en", hotkeys=KEYS, **_UI_DEFAULTS)
_launch_after = 0.


def chord(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"Ctrl\+(?:Alt\+)?(?:Shift\+)?(?:F(?:[1-9]|10|11)|[A-Z])", value):
        raise ValueError("请按 Ctrl 加 F1 到 F11，或 Ctrl 加 Alt 和字母，可同时按 Shift")
    if len(value.split("+")[-1]) == 1 and "+Alt+" not in value:
        raise ValueError("字母组合需要 Ctrl 和 Alt，避免覆盖常用编辑快捷键")
    if value in ("Ctrl+F4", "Ctrl+Shift+F4", "Ctrl+Alt+F4", "Ctrl+Alt+Shift+F4"):
        raise ValueError("不允许使用关闭窗口或文档的组合")
    return value


def preferences(data):
    if data["target"] not in LANGUAGES or data["hotkeys"].keys() != KEYS.keys():
        raise ValueError("目标语言或快捷键无效")
    keys = {k: chord(v) if v or k in ("toggle", "preview", "confirm") else ""
            for k, v in data["hotkeys"].items()}
    if len(set(filter(bool, keys.values()))) != sum(map(bool, keys.values())):
        raise ValueError("多个动作不能使用同一快捷键")
    theme = data.get("theme", _UI_DEFAULTS["theme"])
    color_mode = data.get("color_mode", _UI_DEFAULTS["color_mode"])
    candidate_count = data.get("candidate_count", _UI_DEFAULTS["candidate_count"])
    custom_hud = data.get("custom_hud", _UI_DEFAULTS["custom_hud"])
    user_dict = data.get("user_dict", _UI_DEFAULTS["user_dict"])
    if (theme not in THEMES or color_mode not in COLOR_MODES
            or type(candidate_count) is not int or candidate_count not in CANDIDATE_COUNTS
            or type(custom_hud) is not bool or type(user_dict) is not bool):
        raise ValueError("外观或输入设置无效")
    return dict(target=data["target"], hotkeys=keys, theme=theme, color_mode=color_mode,
                candidate_count=candidate_count, custom_hud=custom_hud, user_dict=user_dict)


def defaults():
    return dict(version=VERSION, target="en", hotkeys=dict(KEYS), login=True, self_authors="我",
                ocr_languages="base", opacity=90, **_UI_DEFAULTS)


def validated(data):
    if not isinstance(data, dict):
        raise ValueError("设置无效，请检查昵称、透明度和快捷键")
    all_keys = set(defaults().keys())
    if not _CORE_KEYS.issubset(data.keys()) or not set(data.keys()).issubset(all_keys):
        raise ValueError("设置无效，请检查昵称、透明度和快捷键")
    merged = {**defaults(), **data}
    if (type(merged["version"]) is not int or merged["version"] != VERSION
            or type(merged["login"]) is not bool or type(merged["opacity"]) is not int
            or not 40 <= merged["opacity"] <= 100 or merged["ocr_languages"] not in ("base", "base,ko")
            or not isinstance(merged["self_authors"], str) or len(merged["self_authors"]) > 200
            or not merged["self_authors"].isprintable()
            or not isinstance(merged["hotkeys"], dict)
            or any(type(value) is not str for value in merged["hotkeys"].values())
            or not isinstance(merged["target"], str)):
        raise ValueError("设置无效，请检查昵称、透明度和快捷键")
    names = [n.strip() for n in merged["self_authors"].replace("，", ",").split(",") if n.strip()]
    names = list(dict.fromkeys(["我", *names]))
    if len(",".join(names)) > 200:
        raise ValueError("昵称列表过长")
    return {**merged, **preferences(merged), "self_authors": ",".join(names)}


def seed(profile):
    """Read once at backend startup, before accepting TSF requests."""
    global _cache
    try:
        with (profile / "settings.json").open("rb") as stream:
            raw = stream.read(8193)
            if len(raw) > 8192:
                return
            data = validated(json.loads(raw))
        if data["version"] == VERSION:
            _cache = preferences(data)
    except (KeyError, ValueError, TypeError, AttributeError, OSError, RecursionError):
        pass


def follow(profile):
    """Retain remaps made while this backend is idle, even after tray exit."""
    from threading import Thread
    seed(profile)
    def watch():
        running = False
        while True:
            sleep(1)
            latest = snapshot()["state"] != "stopped"
            if running and not latest:
                seed(profile)
            running = latest
    if profile.name.lower() == "mixtranslationime":
        Thread(target=watch, name="MixPreferences", daemon=True).start()


def address(profile):
    ident = os.path.normcase(os.path.normpath(profile)).encode("utf-8")
    key = hashlib.sha256(ident).hexdigest()[:32]
    return "MixTranslationIME.Desktop.v1." + key


def _session(pid):
    sid = ct.c_uint32()
    if not ct.windll.kernel32.ProcessIdToSessionId(pid, ct.byref(sid)):
        raise OSError("session")
    return sid.value


def pipe_name(profile):
    return rf"\\.\pipe\{address(profile)}.{_session(os.getpid())}"


def _profile():
    return Path(os.environ.get("LOCALAPPDATA", ""))


def snapshot():
    for _ in range(2):
        row = _read()
        if row is not None:
            return row
    return dict(_cache, smart={}, instance_id=None, state="stopped")


def _read():
    try:
        page = SharedMemory(name="Local\\" + address(_profile()))
        try:
            if page.size != SIZE:
                raise ValueError()
            raw = bytes(page.buf)
        finally:
            page.close()
        # Checksum protects readers crossing a publication boundary.
        payload = raw[32:].rstrip(b"\0")
        if hashlib.sha256(payload).digest() == raw[:32]:
            row = json.loads(payload)
            if row["version"] == VERSION and monotonic() - row["tick"] < 2:
                return _remember(row)
    except (KeyError, ValueError, TypeError, OSError, AttributeError, RecursionError):
        return dict(_cache, smart={}, instance_id=None, state="stopped")


def _remember(row):
    global _cache
    _cache = preferences(row)
    return row


def request(profile, action, **fields):
    """One bounded message per connection. Never deserialize Python objects."""
    import _winapi as win
    from multiprocessing.connection import PipeConnection
    handle = win.CreateFile(pipe_name(profile), win.GENERIC_READ | win.GENERIC_WRITE,
                            0, 0, win.OPEN_EXISTING, win.FILE_FLAG_OVERLAPPED | 0x100000, 0)
    with PipeConnection(handle) as stream:
        pid = ct.c_uint32()
        if not ct.windll.kernel32.GetNamedPipeServerProcessId(ct.c_void_p(handle), ct.byref(pid)) or (
                _session(pid.value) != _session(os.getpid())):
            raise RuntimeError("管理器登录会话不匹配")
        win.SetNamedPipeHandleState(handle, win.PIPE_READMODE_MESSAGE, None, None)
        stream.send_bytes(json.dumps(dict(fields, action=action, version=VERSION)).encode())
        if not stream.poll(2):
            raise RuntimeError("管理器响应超时，请从开始菜单重新打开 Mix")
        result = json.loads(stream.recv_bytes(SIZE))
        if not isinstance(result, dict) or result.get("version") != VERSION:
            raise RuntimeError("管理器版本不匹配，请更新 Mix")
        if result.get("error"):
            raise RuntimeError(result["error"])
        return _remember(result)


def _launch(profile):
    global _launch_after
    if monotonic() < _launch_after:
        return
    _launch_after = monotonic() + 2
    # Fixed per-user installation slot. Neither a setting nor an RPC supplies code.
    root = profile / "desktop"
    exe = root / "runtime/pythonw.exe"
    script = root / "integration/manager.py"
    if (not profile.is_absolute() or profile.name != "MixTranslationIME"
            or not all(p.is_file() and p.resolve() == p for p in (exe, script))):
        raise RuntimeError("未安装 Mix 桌面管理器，请运行桌面安装程序")
    env = dict(os.environ)
    env.pop("DEEPSEEK_API_KEY", None)
    for name in ("LOCALAPPDATA", "TMP", "TEMP", "APPDATA"):
        env.pop(name, None)
    env.update(LOCALAPPDATA=str(profile.parent), TEMP=str(profile), TMP=str(profile))
    subprocess.Popen([str(exe), "-I", "-B", str(script)], cwd=root, env=env,
                     creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _send(action, **fields):
    profile = _profile()
    deadline = monotonic() + 8
    launched = False
    while True:
        try:
            return request(profile, action, **fields)
        except (EOFError, ValueError, TypeError, KeyError):
            raise RuntimeError("管理器响应无效，请检查版本或稍后重试") from None
        except OSError as exc:
            if monotonic() >= deadline:
                raise RuntimeError("无法连接管理器，请从开始菜单打开 Mix 后重试") from None
            if not launched and isinstance(exc, FileNotFoundError):
                _launch(profile)
                launched = True
            sleep(.08)


def prepare():
    state = _send("prepare")
    deadline = monotonic() + 34
    while state["state"] == "starting" and monotonic() < deadline:
        sleep(.08)
        state = snapshot()
        if state["state"] == "stopped":
            try:
                state = request(_profile(), "status")
            except (OSError, EOFError):
                raise RuntimeError("管理器已退出，请重新预览") from None
    if state["state"] != "ready":
        raise RuntimeError(state.get("message") or "服务尚未就绪，请稍后重新预览")
    return state


def save_language(code):
    if code not in LANGUAGES:
        raise RuntimeError("不支持此语言")
    return _send("language", target=code)


def open_settings():
    return _send("settings")
