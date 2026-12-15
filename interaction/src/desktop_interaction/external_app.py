"""Opt-in UIA desktop client. No target discovery, simulated keys or auto-send."""
import argparse
from dataclasses import asdict
import os
from pathlib import Path
import sys

from PySide6.QtCore import QTimer, QRect
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .backend import MockBackend, append_jsonl
from .core import Controller, UnsafeInput
from .hotkeys import GlobalHotkey
from .overlay import TranslationOverlay
from .trace import TraceLog
from .win32 import foreground_window


class BoundAdapter:
    def __init__(self):
        self.delegate = None
        self.last_snapshot = None

    def read(self):
        if self.delegate is None:
            raise UnsafeInput("target_not_verified_press_probe_hotkey")
        self.last_snapshot = self.delegate.read()
        return self.last_snapshot

    def replace(self, expected, text):
        if self.delegate is None:
            raise UnsafeInput("target_not_verified")
        self.last_snapshot = self.delegate.replace(expected, text)
        return self.last_snapshot

    def copy(self, text):
        clipboard = QApplication.clipboard()
        clipboard.setText(text)
        if clipboard.text() != text or not clipboard.ownsClipboard():
            raise UnsafeInput("clipboard_write_not_verified")


class CompositionActivity:
    """UIA TextEdit evidence, otherwise the conservative native IME policy."""
    def __init__(self, monitor, provider, binding):
        self.monitor, self.provider, self.binding = monitor, provider, binding

    def current_epoch(self):
        return self.monitor.current_epoch()

    def composition_known_idle(self, hwnd):
        if hwnd != (self.binding.control_hwnd or self.binding.hwnd):
            return False
        if not self.monitor.composition_check_ready():
            return False
        proof = self.provider.composition_idle(self.binding)
        if proof is not None:
            return proof is True
        return self.monitor.composition_known_idle(hwnd)


class ExternalClient(QWidget):
    def __init__(self, args):
        super().__init__()
        from .activity import WindowsActivityMonitor
        from .uia_adapter import NativeUiaProvider, UiaInputAdapter
        self.args = args
        self.setWindowTitle("外部编辑器 UIA · 显式绑定")
        self.resize(760, 430)
        self.adapter = BoundAdapter()
        self.trace = TraceLog(args.trace) if args.trace else None
        self.binding = None
        self.provider = NativeUiaProvider(allowed_process_paths=args.allow_exe or None)
        self.monitor = WindowsActivityMonitor(allow_english_non_ime=args.english_non_ime)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"仅绑定 HWND {args.target_hwnd}；先在目标输入框按 Ctrl+Alt+F6 验证。\n"
                                "Ctrl+Alt+F8 读取翻译；Ctrl+Alt+F9 恢复。只替换，不发送。"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        layout.addWidget(self.log)
        from .capture_exclusion import CaptureExclusion
        self.capture_exclusion = CaptureExclusion(getattr(args, "capture_region_file", None), self.status)
        self.overlay = TranslationOverlay()
        screen = QApplication.primaryScreen().availableGeometry()
        self.overlay.move(screen.right() - self.overlay.width() - 20, screen.top() + 30)
        self.overlay.set_capture_regions([QRect(*rect) for rect in getattr(args, "capture_rect", [])] +
                                         self.capture_exclusion.regions(QApplication.screens()))
        self.explicit_target = None
        self._candidate_request_id = None
        self._offered_candidates = []
        self.overlay.candidate_selected.connect(self.select_target)
        self.interactive = QCheckBox("悬浮窗交互模式（移动、缩放、选候选）")
        self.interactive.toggled.connect(self.overlay.interaction_mode)
        layout.addWidget(self.interactive)
        for label, callback in (("取消", self.cancel),
                                ("复制译文", lambda: self.controller.copy_translation()),
                                ("复制原文", self.copy_original)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            layout.addWidget(button)
        if args.backend_url:
            from .http_backend import HttpBackendClient
            self.backend = HttpBackendClient(args.backend_url, timeout=args.network_timeout,
                                            bearer_token=os.environ.get(args.token_env), notify=self.status)
        else:
            self.backend = MockBackend(mode=args.mode, translated_text=args.translation,
                                       delay=args.delay, retain_cancelled=True)
        self.controller = Controller(self.adapter, self.backend, session_id=args.session,
                                     native_language=getattr(args, "native_language", "zh-CN"),
                                     timeout=args.timeout, emit=self.emit_event, notify=self.status,
                                     display_chat=self.overlay.chat,
                                     audit=self.audit)
        self.translation_feed = None
        if getattr(args, "translations_url", None):
            from .translation_feed import TranslationFeedClient
            self.translation_feed = TranslationFeedClient(args.translations_url, args.session,
                self.controller.receive, timeout=args.network_timeout,
                bearer_token=os.environ.get(args.token_env), notify=self.status)
        self.hotkeys = []
        for combo, callback in (("Ctrl+Alt+F6", self.probe), ("Ctrl+Alt+F8", self.request),
                                ("Ctrl+Alt+F9", self.controller.restore)):
            hotkey = GlobalHotkey(combo, self)
            hotkey.status.connect(self.status)
            hotkey.error.connect(self.status)
            if combo in ("Ctrl+Alt+F6", "Ctrl+Alt+F8"):
                hotkey.waiting.connect(self.waiting)
            hotkey.activate(callback)
            self.hotkeys.append(hotkey)
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        if not self.monitor.start():
            self.status("活动监测启动失败；自动读写保持关闭")
        self.status("模式：HTTP 实际网络传输" if args.backend_url else "模式：Mock 模拟提案")
        self.overlay.show()

    def tick(self):
        self.controller.tick()
        self.overlay.set_capture_regions([QRect(*rect) for rect in getattr(self.args, "capture_rect", [])] +
                                         self.capture_exclusion.regions(QApplication.screens()))
        if self.translation_feed:
            self.translation_feed.poll()
        from .core import State
        pending = self.controller.pending
        if self.controller.state == State.SELECTION and pending and pending.proposal:
            candidates = pending.proposal["payload"].get("candidates", [])
            if candidates != self.overlay._candidate_data:
                self._candidate_request_id = pending.request["request_id"]
                self._offered_candidates = [dict(item) for item in candidates]
                self.overlay.show_candidates(candidates)

    def select_target(self, target):
        pending = self.controller.pending
        offered = [{"message_id": c.get("message_id"), "language": c["language"]}
                   for c in self._offered_candidates]
        if pending is None or pending.request["request_id"] != self._candidate_request_id or target not in offered:
            self.status("已拒绝过期或未知候选；请重新请求")
            return
        self.cancel()
        self.explicit_target = dict(target)
        self._candidate_request_id = None
        self._offered_candidates = []
        self.overlay.show_candidates([])
        self.interactive.setChecked(False)
        self.status("已选择目标；返回已验证输入框，再按翻译热键")

    def status(self, text):
        self.log.appendPlainText(text)

    def waiting(self, enabled):
        from .core import State
        if enabled:
            self.controller.waiting_release()
        elif self.controller.state == State.RELEASE:
            self.controller.state = State.IDLE

    def cancel(self):
        for hotkey in self.hotkeys:
            hotkey.cancel_wait()
        self.controller.cancel()

    def audit(self, kind, data):
        if self.trace:
            try:
                self.trace.write(kind, data, {"foreground_hwnd": foreground_window(),
                    "binding": asdict(self.binding) if self.binding else None,
                    "last_verified": asdict(self.adapter.last_snapshot) if self.adapter.last_snapshot else None,
                    "state": self.controller.state.value})
            except Exception as exc:
                self.status(f"诊断记录失败：{exc}")

    def probe(self):
        self.controller.cancel("explicit_reverification")
        self.adapter.delegate = None
        self.adapter.last_snapshot = None
        self.binding = None
        try:
            binding = self.provider.bind_focused(expected_hwnd=self.args.target_hwnd)
            self.binding = binding
            capability = self.provider.capture(binding)
            self.audit("uia_capabilities", {"binding": asdict(binding), "verified": False,
                "read_pattern": capability.read_pattern, "text": capability.text,
                "can_read": capability.can_read, "can_write": capability.can_write,
                "composition_idle": getattr(capability, "composition_idle", None),
                "ime_diagnostics": self.monitor.composition_diagnostics(binding.control_hwnd or binding.hwnd)})
            from .uia_adapter import UiaInputAdapter
            activity = CompositionActivity(self.monitor, self.provider, binding)
            delegate = UiaInputAdapter(self.provider, binding, activity, copy_text=self.adapter.copy)
            snapshot = delegate.verify_read()
            self.adapter.delegate = delegate
            self.adapter.last_snapshot = snapshot
            self.status(f"UIA 完整读取验证通过；ValuePattern 写入能力：{binding.can_write}")
            self.audit("uia_probe", {"binding": asdict(binding), "snapshot": asdict(snapshot)})
        except Exception as exc:
            self.status(f"UIA 验证拒绝：{exc}")
            self.audit("uia_probe_failed", {"reason": str(exc)})

    def request(self):
        self._candidate_request_id = None
        self._offered_candidates = []
        self.overlay.show_candidates([])
        self.controller.request(self.explicit_target)

    def emit_event(self, event):
        append_jsonl(self.args.jsonl, event)
        if event["type"] == "draft.result" and hasattr(self.backend, "publish"):
            self.backend.publish(event)

    def copy_original(self):
        if self.controller.recovery:
            try:
                self.adapter.copy(self.controller.recovery.original)
            except Exception as exc:
                self.status(f"复制失败：{exc}")

    def closeEvent(self, event):
        self.timer.stop()
        self.controller.cancel("client_closed")
        for hotkey in self.hotkeys:
            hotkey.close()
        self.monitor.close()
        self.overlay.close()
        if self.translation_feed:
            self.translation_feed.close()
        if hasattr(self.backend, "close"):
            self.backend.close()
        super().closeEvent(event)


def main():
    p = argparse.ArgumentParser(description="Explicitly bound, verified UIA editor client")
    p.add_argument("--target-hwnd", type=lambda s: int(s, 0), required=True)
    p.add_argument("--allow-exe", action="append", help="Exact verified executable path; no wildcard")
    p.add_argument("--english-non-ime", action="store_true", help="Allow only a known English non-IME layout; other layouts remain blocked")
    p.add_argument("--session", default="demo-001")
    p.add_argument("--native-language", default="zh-CN")
    p.add_argument("--translation", default="UIA replacement verified.")
    p.add_argument("--delay", type=float, default=0)
    p.add_argument("--mode", choices=MockBackend.MODES, default="fixed")
    p.add_argument("--timeout", type=float, default=8)
    p.add_argument("--backend-url")
    p.add_argument("--translations-url", help="Explicit read-only /translations feed URL")
    def capture_rect(value):
        try:
            x, y, width, height = (int(part) for part in value.split(","))
            if width <= 0 or height <= 0:
                raise ValueError()
            return x, y, width, height
        except ValueError:
            raise argparse.ArgumentTypeError("采集区域格式为 x,y,width,height，尺寸必须为正数")
    p.add_argument("--capture-rect", action="append", type=capture_rect, default=[],
                   help="Capture exclusion in Qt global logical pixels: x,y,width,height")
    p.add_argument("--capture-region-file", type=Path, help="DXcam region JSON in output physical pixels")
    p.add_argument("--network-timeout", type=float, default=5)
    p.add_argument("--token-env", default="MIX_TRANSLATION_BACKEND_TOKEN")
    p.add_argument("--jsonl", type=Path, default=Path(__file__).resolve().parents[2]/"logs"/"external-events.jsonl")
    p.add_argument("--trace", type=Path)
    args = p.parse_args()
    if args.delay < 0 or args.timeout <= 0 or args.network_timeout <= 0:
        p.error("Delay must be nonnegative; timeouts must be positive")
    app = QApplication(sys.argv[:1])
    client = ExternalClient(args)
    client.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
