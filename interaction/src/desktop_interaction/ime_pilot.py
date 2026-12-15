"""Portable PIME frontend for two explicitly armed blank Notepad samples.

The Python service is the actual PIME plugin. In this test frontend the Windows
TIP is not installed: only the selected editor's keys are routed to PIME, and
UIA performs and verifies the final document write. No simulated keystrokes.
"""
import argparse
import ctypes
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

from PySide6.QtCore import QProcess, QTimer, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from .activity import (ALT_KEYS, CTRL_KEYS, GUITHREADINFO, KBDLLHOOKSTRUCT, MODIFIER_KEYS,
                       SHIFT_META_KEYS, WM_KEYDOWN, WM_SYSKEYDOWN, WindowsActivityMonitor)
from .core import UnsafeInput
from .external_app import CompositionActivity
from .hotkeys import GlobalHotkey
from .ime_draft import FIXED_TRANSLATION, PREVIEW_SECONDS
from .uia_adapter import NativeUiaProvider, UiaInputAdapter, _NativeProcessInfo
from .win32 import (HotkeySpec, MOD_CONTROL, MOD_NOREPEAT, foreground_window, user32,
                    window_identity)

ROOT = Path(__file__).resolve().parents[2]
MODE, PREVIEW, CONFIRM = 0x76, 0x77, 0x79
COMMANDS = {MODE, PREVIEW, CONFIRM}
LETTERS = set(range(65, 91))
SELECTION = set(range(48, 58)) | {32}
PLAIN = LETTERS | SELECTION | {8, 13, 27, 0xBC, 0xBE, 0xDE, 0xBD, 0xBB}


def allowed_commit(previous, key, reply, sample):
    """No selection, preedit, or unexpected worker response can authorize E2."""
    text = reply["commit"]
    if not text:
        return ""
    if sample == "e1":
        if (not previous.get("mode") and not reply["mode"] and key in SELECTION
                and text in previous.get("candidates", ()) and text.strip()
                and all("\u3400" <= c <= "\u9fff" for c in text)):
            return text
    elif (sample == "e2" and previous.get("mode") is True and reply["mode"] is True and key == CONFIRM
          and previous.get("preview") == text == FIXED_TRANSLATION
          and previous.get("draft") and not previous.get("spelling") and not previous.get("candidates")
          and not reply["draft"] and not reply["preview"] and not reply.get("spelling")
          and not reply.get("candidates")
          and reply["version"] == previous["version"] + 1):
        return text
    raise UnsafeInput("unexpected_ime_commit")


def sample_active(binding, filename):
    if foreground_window() != binding.hwnd:
        return False
    info = GUITHREADINFO()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetGUIThreadInfo(0, ctypes.byref(info)) or info.hwndFocus != binding.control_hwnd:
        return False
    title = ctypes.create_unicode_buffer(512)
    if not user32.GetWindowTextW(ctypes.c_void_p(binding.hwnd), title, len(title)):
        return False
    return title.value.lstrip("*").startswith(filename + " - ")


class SampleKeys(WindowsActivityMonitor):
    """The hook only queues bounded, in-scope actions. No COM or IPC in a hook."""
    def __init__(self):
        super().__init__()
        self.binding = None
        self.queue = []
        self.held = set()
        self.revoked = False
        self.released_at = 0.0
        self.preview_visible = False
        self.confirmation_refused = False
        self.commit_deadline = None

    def arm(self, binding, filename):
        self.epoch = self.current_epoch()
        self.binding, self.filename = binding, filename
        self.revoked = False

    def disarm(self):
        self.binding = None
        self.queue.clear()
        self.held.clear()
        self.preview_visible = False
        self.confirmation_refused = False
        self.commit_deadline = None

    def current_epoch(self):
        # UIA can pump messages during a provider call. Recheck input even
        # in the adapter's last prewrite guard, not just when a reply arrives.
        if self.commit_deadline is not None and (
                self.queue or not self.valid() or time.monotonic() >= self.commit_deadline):
            raise UnsafeInput("确认期间有新输入、焦点变化或预览过期，已停止。")
        return super().current_epoch()

    def valid(self):
        return (self.active and self.binding and not self.revoked and
                self._epoch == self.epoch and sample_active(self.binding, self.filename))

    def _keyboard_hook(self, code, message, pointer):
        try:
            if code >= 0 and self.binding and self.valid():
                event = ctypes.cast(pointer, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = int(event.vkCode)
                down = int(message) in (WM_KEYDOWN, WM_SYSKEYDOWN)
                ctrl, alt = self._down & CTRL_KEYS, self._down & ALT_KEYS
                chord = vk in COMMANDS and ctrl and not alt and not self._down & SHIFT_META_KEYS
                plain = vk in PLAIN and not self._down & MODIFIER_KEYS
                if vk in self.held or (down and (chord or plain or vk == 13)):
                    self._input_serial += 1
                    if down and vk not in self.held:
                        self.held.add(vk)
                        self._down.add(vk)
                        # A confirmation pressed before the preview arrived
                        # must not become valid while waiting in the queue.
                        if vk == CONFIRM and not self.preview_visible:
                            self.confirmation_refused = True
                            return 1
                        self.preview_visible = False
                        if len(self.queue) >= 96:
                            self.revoked = True
                        else:
                            self.queue.append(vk)
                    elif not down:
                        self.held.discard(vk)
                        self._down.discard(vk)
                        self.released_at = time.monotonic()
                    return 1
                if down and vk not in MODIFIER_KEYS:
                    self.revoked = True
        except Exception:
            self.revoked = True
        return super()._keyboard_hook(code, message, pointer)


def notepad_provider(hwnd):
    identity = window_identity(hwnd)
    if not identity:
        raise UnsafeInput("invalid_sample_window")
    path, _ = _NativeProcessInfo().inspect(identity.process_id)
    if Path(path).name.lower() != "notepad.exe":
        raise UnsafeInput("only_notepad_is_supported")
    return NativeUiaProvider([path])


class Pilot(QWidget):
    def __init__(self, hwnd, sample, trace):
        super().__init__()
        self.hwnd, self.sample = hwnd, sample
        self.filename = {"e1": "MixE1_Pinyin.txt", "e2": "MixE2_Translation.txt"}[sample]
        self.provider = notepad_provider(hwnd) if hwnd else None
        self.trace = trace
        self.monitor = SampleKeys()
        self.ready = self.busy = False
        self.adapter = None
        self.state = {}
        self.preview_deadline = 0.0
        self.setWindowTitle("PIME · " + sample.upper() + " 记事本验证")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet("QWidget{background:#162538;color:#eff6ff;font:15px 'Microsoft YaHei UI';}"
                           "QPushButton{background:#294660;border-radius:6px;padding:7px;}")
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 14, 18, 14)
        box.setSpacing(10)
        self.labels = []
        for size, color in [(17, "#8ae3cb"), (15, "#dceaf9"), (19, "#ffffff"),
                            (16, "#ffdc91"), (17, "#8ae3cb"), (13, "#cad8e6")]:
            label = QLabel()
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setStyleSheet(f"font-size:{size}px;color:{color}")
            label.setMinimumWidth(380)
            box.addWidget(label)
            self.labels.append(label)
        self.heading, self.status, self.spelling, self.menu, self.draft, self.tips = self.labels
        self.draft.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.heading.setText("PIME  /  Rime    ·    " + self.filename)
        self.status.setText("正在加载简体拼音…")
        self.tips.setText("Ctrl+F6 绑定  ·  Ctrl+F7 切换翻译模式\n"
                          "Ctrl+F8 预览  ·  Ctrl+F10 确认  ·  Esc 取消\n"
                          "输入拼音后按数字或空格选词。")
        close = QPushButton("停止验证并退出")
        close.clicked.connect(self.close)
        box.addWidget(close)
        self.setFixedWidth(450)
        self.adjustSize()
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - 465, screen.top() + 60)
        # Avoid Notepad's Alt menu. The normal application hotkey allowlist
        # stays unchanged. This single pilot binding cannot be user-remapped.
        self.hotkey = GlobalHotkey(parent=self)
        self.hotkey.spec = HotkeySpec("Ctrl+F6", MOD_CONTROL | MOD_NOREPEAT, 0x75)
        self.hotkey.error.connect(self.status.setText)
        if not self.hotkey.activate(self.probe):
            raise UnsafeInput("F6 registration failed")
        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(ROOT / ".ime-runtime"))
        self.process.readyReadStandardOutput.connect(self.receive)
        self.process.finished.connect(self.exited)
        self.process.errorOccurred.connect(self.process_error)
        self.closing = False
        self.process.start(str(ROOT / ".ime-runtime/python/python3/python.exe"),
                           ["-B", "-X", "utf8", str(ROOT / "ime/worker.py")])
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(15)

    def process_error(self, error):
        if not self.closing and error == QProcess.ProcessError.FailedToStart:
            self.disarm("无法启动 PIME。请先运行 ime/prepare.py。")

    def log(self, event, **values):
        if self.trace:
            row = dict(time=datetime.now(timezone.utc).isoformat(), event=event,
                       sample=self.sample, hwnd=self.hwnd, **values)
            self.trace.write(json.dumps(row, ensure_ascii=False) + "\n")
            self.trace.flush()

    def probe(self):
        if not self.ready or self.busy or self.adapter:
            return
        try:
            hwnd = self.hwnd or foreground_window()
            provider = self.provider or notepad_provider(hwnd)
            binding = provider.bind_focused(hwnd)
            if (binding.control_class not in ("RichEditD2DPT", "Edit") or not binding.can_write
                    or not binding.control_hwnd or not sample_active(binding, self.filename)):
                raise UnsafeInput("请聚焦指定样例的记事本正文")
            if not self.monitor.start():
                raise UnsafeInput("活动监测不可用")
            activity = CompositionActivity(self.monitor, provider, binding)
            adapter = UiaInputAdapter(provider, binding, activity)
            self.before = adapter.verify_read(expected_text="")
            self.hwnd, self.provider = hwnd, provider
            self.monitor.arm(binding, self.filename)
            self.adapter = adapter
            self.state = {}
            self.draft.clear()
            self.status.setText("已绑定空白正文。普通拼音已启用。" if self.sample == "e1"
                                else "已绑定空白正文。按 Ctrl+F7 开启翻译暂存。")
            self.log("bound", pid=binding.pid, control=binding.control_hwnd,
                     runtime_id=binding.runtime_id, path=binding.process_path, document=self.before.text)
        except Exception as exc:
            self.disarm(str(exc))

    def disarm(self, reason):
        self.monitor.disarm()
        self.monitor.close()
        was_bound = self.adapter is not None
        self.adapter = None
        # Keep a manually selectable copy only for a confirmed submission.
        # Never try to roll back an uncertain UIA write into a changed document.
        backup = self.state.get("backup")
        self.state = {}
        self.status.setText(reason)
        for label in (self.spelling, self.menu, self.draft):
            label.clear()
        if backup:
            self.draft.setText(backup)
            self.status.setText(reason + " 可选中下方文本右键复制。")
        self.adjustSize()
        self.log("disarmed", reason=reason)
        if was_bound and self.ready:
            self.ready = False
            self.process.write(b'"reset"\n')

    def tick(self):
        if not self.adapter:
            return
        try:
            now = time.monotonic()
            if not self.monitor.valid():
                raise UnsafeInput("焦点或编辑状态改变，已停止。请重新验证。")
            if self.busy:
                if now >= self.deadline:
                    raise UnsafeInput("输入法无响应，已停止")
                return
            if self.monitor.confirmation_refused:
                self.monitor.confirmation_refused = False
                self.status.setText("请先完成选词，看到预览后再确认。")
                self.log("confirmation_refused", reason="preview_not_visible_at_keydown")
            if self.state.get("preview") and now >= self.preview_deadline:
                self.state["preview"] = None
                self.monitor.preview_visible = False
                self.render("预览已过期，请重新翻译")
            # GetLastInputInfo can move just before the matching low-level
            # callback. Check health after release, never between those events.
            # Focus and physical edits revoke immediately via valid() above.
            if not self.monitor.queue or self.monitor._down or now - self.monitor.released_at < .05:
                return
            if self.monitor.current_epoch() != self.before.activity:
                raise UnsafeInput("输入活动已改变，请重新验证")
            vk = self.monitor.queue.pop(0)
            if vk == 27:
                self.disarm("已取消。Ctrl+F6 可重新绑定空白样例。")
                return
            if vk == 13:
                self.disarm("已拦截回车并停止。请按 Ctrl+F6 重新绑定。")
                return
            if self.sample == "e1" and vk in COMMANDS:
                self.status.setText("E1 仅验证普通拼音。")
                return
            if self.sample == "e2" and not self.state.get("mode") and vk != MODE:
                self.status.setText("按 Ctrl+F7 开启翻译暂存。")
                return
            if vk == CONFIRM and (not self.state.get("preview") or self.monitor.queue):
                self.status.setText("请先完成选词并重新预览。")
                self.log("confirmation_refused", reason="no_current_preview_or_queued_input")
                return
            self.key = vk
            self.busy = True
            self.deadline = now + 3
            self.process.write(f"{vk}\n".encode("ascii"))
        except Exception as exc:
            self.disarm(str(exc))

    def receive(self):
        while self.process.canReadLine():
            try:
                reply = json.loads(bytes(self.process.readLine()))
                if "schema" in reply or "reset" in reply:
                    self.ready, self.busy = True, False
                    if "schema" in reply:
                        self.log("engine", **reply)
                        self.status.setText("在指定空白文档按 Ctrl+F6 启用。")
                elif self.busy and self.adapter:
                    self.busy = False
                    self.apply_reply(reply)
            except Exception as exc:
                self.disarm(str(exc))

    def apply_reply(self, reply):
        if not self.monitor.valid() or time.monotonic() >= self.deadline:
            raise UnsafeInput("输入位置变化或响应超时")
        commit = allowed_commit(self.state, self.key, reply, self.sample)
        previous = self.state
        self.state = reply
        if self.key == PREVIEW and reply["preview"]:
            self.preview_deadline = time.monotonic() + PREVIEW_SECONDS
        if commit and self.sample == "e2":
            if self.before.text or self.monitor.queue or time.monotonic() >= self.preview_deadline:
                raise UnsafeInput("确认期间正文变化、继续输入或预览过期，拒绝提交")
            self.monitor.commit_deadline = self.preview_deadline
            self.state["backup"] = previous["draft"] + "\n" + commit
        # Never log spelling or arbitrary keystrokes. The optional sample trace
        # records the selected segments and real fresh document reads only.
        if commit or self.key in COMMANDS or reply["draft"] != previous.get("draft", ""):
            if self.adapter.read() != self.before:
                raise UnsafeInput("记事本正文或输入位置已改变")
            self.log("step", action={MODE: "mode", PREVIEW: "preview", CONFIRM: "confirm"}.get(
                self.key, "choose" if self.key in SELECTION else "edit"),
                candidates=previous.get("candidates", []), mode=reply["mode"],
                draft=reply["draft"], preview=reply["preview"], version=reply["version"],
                commit=commit, document=self.before.text)
        if commit:
            if not self.monitor.valid():
                raise UnsafeInput("输入位置改变")
            self.before = self.adapter.replace(self.before, self.before.text + commit)
            self.log("verified", document=self.before.text, method="UIA.ValuePattern.SetValue")
            if self.sample == "e2":
                self.disarm("英文已写入并读回，已停止。未发送。")
                return
        self.render("中文已上屏，未发送。" if commit else reply["message"])
        self.monitor.preview_visible = bool(reply["preview"]) and not self.monitor.queue

    def render(self, message):
        row = self.state
        self.status.setText(message.replace("Ctrl+Alt+", "Ctrl+") or ("翻译暂存" if row["mode"] else "普通拼音"))
        self.spelling.setText(row["spelling"])
        self.menu.setText("    ".join(f"{i} {word}" for i, word in enumerate(row["candidates"], 1)))
        self.draft.setText(row["draft"] + ("\n" + row["preview"] if row["preview"] else ""))
        self.adjustSize()

    def exited(self, *_):
        if not self.closing:
            self.ready = False
            self.disarm("PIME 子进程已停止，请检查本地依赖。")

    def closeEvent(self, event):
        self.closing = True
        self.timer.stop()
        self.hotkey.close()
        self.monitor.disarm()
        self.monitor.close()
        self.process.closeWriteChannel()
        if not self.process.waitForFinished(2000):
            self.process.kill()
            self.process.waitForFinished(1000)
        self.log("closed")
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description="PIME / Rime local Notepad pilot")
    parser.add_argument("--target-hwnd", type=lambda s: int(s, 0),
                        help="Pin a Notepad HWND, otherwise bind once on Ctrl+F6 in the named sample")
    parser.add_argument("--sample", choices=["e1", "e2"], required=True)
    parser.add_argument("--trace", type=Path)
    args = parser.parse_args()
    if args.target_hwnd is not None and args.target_hwnd <= 0:
        parser.error("invalid Notepad HWND")
    if args.trace and not args.trace.resolve().is_relative_to(ROOT):
        parser.error("sample trace must be under interaction")
    app = QApplication(sys.argv[:1])
    trace = args.trace.open("x", encoding="utf-8", newline="\n") if args.trace else None
    try:
        panel = Pilot(args.target_hwnd, args.sample, trace)
        panel.show()
        return app.exec()
    finally:
        if trace:
            trace.close()


if __name__ == "__main__":
    raise SystemExit(main())
