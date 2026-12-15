"""Interactive offline test host. Run with python -m desktop_interaction."""
import argparse
from pathlib import Path
import sys

from PySide6.QtCore import QEvent, QRect, QTimer, Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMainWindow, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from .backend import MockBackend, ReplayBackend, append_jsonl, read_jsonl
from .core import Controller, State
from .hotkeys import GlobalHotkey
from .overlay import TranslationOverlay
from .protocol import new_event
from .qt_adapter import DraftEditor, HostInputAdapter
from .trace import TraceLog
from .win32 import foreground_window


class TestHost(QMainWindow):
    def __init__(self, args):
        super().__init__()
        self.args, self.send_count = args, 0
        self._inbox_signature = None
        self._inbox_seen = set()
        self.trace_log = TraceLog(args.trace) if args.trace else None
        self._last_trace_snapshot = None
        self.explicit_target = None
        self._candidate_request_id = None
        self._offered_candidates = []
        self.passthrough_clicks = 0
        self.setWindowTitle("聊天翻译 · 受控测试宿主")
        self.resize(800, 760)
        self.move(35, 60)
        self.overlay = TranslationOverlay()
        screen = QApplication.primaryScreen().availableGeometry()
        self.overlay.move(screen.right() - self.overlay.width() - 20, screen.top() + 30)
        self.overlay.candidate_selected.connect(self.select_target)
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        heading = QLabel("桌面交互实验室 · 仅绑定此宿主的草稿输入框")
        heading.setStyleSheet("font-size:20px;font-weight:600;padding:8px 0;")
        layout.addWidget(heading)
        layout.addWidget(QLabel("1. 输入草稿  2. 释放翻译热键  3. 查看替换结果和发送计数\n自动流程只替换文本；Enter 仅供用户手动测试发送。"))
        self.chat = QPlainTextEdit("Alex [en]: Hello, team!\nHana [ja]: 準備はいいですか？")
        self.chat.setReadOnly(True)
        self.chat.setAccessibleName("聊天采集测试区域")
        self.chat.setMaximumHeight(100)
        self.chat.installEventFilter(self)
        layout.addWidget(self.chat)
        row = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(MockBackend.MODES)
        self.mode.setCurrentText(args.mode)
        self.mode.setAccessibleName("模拟模式")
        self.delay = QDoubleSpinBox()
        self.delay.setRange(0, 60)
        self.delay.setValue(args.delay)
        self.delay.setSuffix(" 秒延迟")
        self.delay.setAccessibleName("模拟延迟")
        row.addWidget(QLabel("Mock"))
        row.addWidget(self.mode)
        row.addWidget(self.delay)
        self.fixed = QLineEdit(args.translation)
        self.fixed.setAccessibleName("固定译文")
        row.addWidget(self.fixed)
        layout.addLayout(row)
        self.editor = DraftEditor()
        self.editor.setPlainText(getattr(args, "initial_draft", "大家好，我们准备好了。"))
        self.editor.setMinimumHeight(100)
        layout.addWidget(self.editor)
        self.send_label = QLabel("发送计数：0")
        layout.addWidget(self.send_label)
        self.editor.send_attempted.connect(self.on_send)
        self.editor.warning.connect(self.status)
        self.target_label = QLabel("目标：由后端提案提供；未显式选择")
        layout.addWidget(self.target_label)
        controls = QHBoxLayout()
        for label, action in (("取消当前请求", self.cancel_current),
                              ("复制译文", lambda: self.controller.copy_translation()),
                              ("复制原文", self.copy_original),
                              ("载入 JSONL 回放", self.load_replay)):
            button = QPushButton(label)
            button.clicked.connect(action)
            controls.addWidget(button)
        layout.addLayout(controls)
        self.interactive = QCheckBox("悬浮窗交互模式（移动、缩放、选候选）")
        self.interactive.toggled.connect(self.overlay.interaction_mode)
        layout.addWidget(self.interactive)
        tools = QHBoxLayout()
        self.reposition = QPushButton("将悬浮窗移到安全位置")
        self.reposition.clicked.connect(self.place_overlay_safely)
        tools.addWidget(self.reposition)
        self.click_probe = QPushButton("穿透点击测试：0")
        self.click_probe.setAccessibleName("穿透点击测试按钮")
        self.click_probe.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.click_probe.clicked.connect(self.passthrough_clicked)
        tools.addWidget(self.click_probe)
        layout.addLayout(tools)
        self.capture_warning = QLabel("请将悬浮窗放在聊天采集区域之外。这里不会启动 OCR。")
        layout.addWidget(self.capture_warning)
        self.shortcut_label = QLabel(f"翻译：{args.hotkey} · 安全恢复：{args.restore_hotkey}（保持输入框焦点）")
        layout.addWidget(self.shortcut_label)
        self.recovery_text = QPlainTextEdit()
        self.recovery_text.setReadOnly(True)
        self.recovery_text.setAccessibleName("原文和译文备份")
        self.recovery_text.setMaximumHeight(85)
        layout.addWidget(self.recovery_text)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setAccessibleName("状态记录")
        self.log.setMaximumBlockCount(200)
        layout.addWidget(self.log)
        from .capture_exclusion import CaptureExclusion
        self.capture_exclusion = CaptureExclusion(getattr(args, "capture_region_file", None), self.status)
        self.adapter = HostInputAdapter(self.editor, self)
        self.backend = MockBackend(args.mode, args.translation, args.delay,
                                   retain_cancelled=args.retain_cancelled)
        if getattr(args, "backend_url", None):
            import os
            from .http_backend import HttpBackendClient
            self.backend = HttpBackendClient(args.backend_url, timeout=args.network_timeout,
                bearer_token=os.environ.get(args.token_env), notify=self.status)
            for control in (self.mode, self.delay, self.fixed):
                control.setEnabled(False)
        self.controller = Controller(self.adapter, self.backend, session_id=args.session,
                                     native_language=args.native_language, timeout=args.timeout,
                                     emit=self.export_event, notify=self.status,
                                     display_chat=self.display_chat, audit=self.audit)
        self.translation_feed = None
        if getattr(args, "translations_url", None):
            import os
            from .translation_feed import TranslationFeedClient
            self.translation_feed = TranslationFeedClient(args.translations_url, args.session,
                self.controller.receive, timeout=args.network_timeout,
                bearer_token=os.environ.get(args.token_env), notify=self.status)
        self.translation_hotkey = GlobalHotkey(args.hotkey, self)
        self.restore_hotkey = GlobalHotkey(args.restore_hotkey, self)
        self.translation_hotkey.waiting.connect(self.waiting)
        for hotkey in (self.translation_hotkey, self.restore_hotkey):
            hotkey.status.connect(self.status)
            hotkey.error.connect(self.status)
        self.translation_hotkey.activate(self.begin_request)
        self.restore_hotkey.activate(self.controller.restore)
        if args.replay:
            self.controller.backend = ReplayBackend(read_jsonl(args.replay), args.delay)
            self.status(f"回放已载入：{args.replay}，按翻译热键开始；不会重绑定请求 ID")
        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.overlay.geometry_changed.connect(self.update_capture_regions)
        self.update_capture_regions()
        self.overlay.show()
        self.status("输入适配器：已配置受控宿主；外部编辑器和游戏尚未启用")

    def waiting(self, enabled):
        if enabled:
            self.controller.waiting_release()
        elif self.controller.state == State.RELEASE:
            self.controller.state = State.IDLE

    def cancel_current(self):
        self.translation_hotkey.cancel_wait()
        self.controller.cancel()
        if self.controller.pending is None or self.controller.pending.terminal:
            self.controller.state = State.IDLE
        self.status("当前流程已取消；请重新按热键发起请求")

    def begin_request(self):
        self._candidate_request_id = None
        self._offered_candidates = []
        backend = self.controller.backend
        if isinstance(backend, MockBackend):
            backend.mode, backend.delay = self.mode.currentText(), self.delay.value()
            backend.translated_text = self.fixed.text()
        self.controller.request(self.explicit_target)
        self.overlay.show_candidates([])

    def tick(self):
        self.controller.tick()
        if getattr(self, "translation_feed", None):
            self.translation_feed.poll()
        if self.args.inbox:
            try:
                info = self.args.inbox.stat()
                signature = (info.st_mtime_ns, info.st_size)
                if signature != self._inbox_signature:
                    self._inbox_signature = signature
                    if info.st_size > 8 * 1024 * 1024:
                        raise ValueError("inbox 超过原型的 8 MiB 限制；请使用新文件")
                    raw = self.args.inbox.read_bytes()
                    # A writer may still be appending a line. Keep updating the
                    # rest of the UI, especially capture-region exclusion.
                    events = [] if raw and not raw.endswith(b"\n") else read_jsonl(self.args.inbox)
                    for event in events:
                        if event["type"] in ("draft.proposed", "chat.translated") and event["event_id"] not in self._inbox_seen:
                            self._inbox_seen.add(event["event_id"])
                            self.controller.receive(event)
            except FileNotFoundError:
                pass  # Inbox may be created or rotated by a separate process.
            except Exception as exc:
                self.status(f"inbox 事件拒绝：{exc}")
        r = self.controller.recovery
        if r:
            text = f"原文：{r.original}\n译文：{r.translated or '（等待或无可用译文）'}"
            if self.recovery_text.toPlainText() != text:
                self.recovery_text.setPlainText(text)
        p = self.controller.pending
        if self.controller.state == State.SELECTION and p and p.proposal:
            candidates = p.proposal["payload"].get("candidates", [])
            if candidates != self.overlay._candidate_data:
                self._candidate_request_id = p.request["request_id"]
                self._offered_candidates = [dict(c) for c in candidates]
                self.overlay.show_candidates(candidates)
                self.audit("candidates_offered", {"request_id": p.request["request_id"], "candidates": candidates})
        # The application knows only its test capture rectangle. A real capture
        # process must supply its rectangle before external overlay placement.
        capture = self.chat.rect().translated(self.chat.mapToGlobal(self.chat.rect().topLeft()))
        overlap = capture.intersects(self.overlay.frameGeometry())
        if hasattr(self.overlay, "set_capture_regions"):
            self.update_capture_regions()
        else:  # Small non-window test doubles use the same conservative hide rule.
            self.overlay.setVisible(not overlap)
            self.capture_warning.setText("悬浮窗与采集测试区域重叠，已隐藏；移动宿主后重新摆放。" if overlap else
                                         "悬浮窗在采集测试区域之外；真实采集需另行配置区域。")
        if getattr(self.args, "trace", None):
            snapshot = self.trace_snapshot()
            if snapshot != self._last_trace_snapshot:
                self.audit("snapshot", {})
                self._last_trace_snapshot = snapshot

    def trace_snapshot(self):
        p = self.controller.pending
        snapshot = {"text": self.editor.toPlainText(), "activity": self.adapter.activity,
                "state": self.controller.state.value, "host_hwnd": int(self.winId()),
                "foreground_hwnd": foreground_window(), "input_focused": self.editor.hasFocus(),
                "host_active": QApplication.activeWindow() is self, "send_count": self.send_count,
                "request_id": p.request["request_id"] if p else None,
                "draft_version": p.request["payload"]["draft_version"] if p else None,
                "terminal": p.terminal if p else None,
                "explicit_target": self.explicit_target,
                "candidate_request_id": self._candidate_request_id,
                "passthrough_clicks": self.passthrough_clicks}
        snapshot["overlay"] = self.overlay.state_snapshot()
        from .win32 import native_overlay_snapshot
        snapshot["overlay_native"] = native_overlay_snapshot(int(self.overlay.winId()))
        return snapshot

    def capture_regions(self):
        region = self.chat.rect().translated(self.chat.mapToGlobal(self.chat.rect().topLeft()))
        extra = self.capture_exclusion.regions(QApplication.screens()) if hasattr(self, "capture_exclusion") else []
        return [region] + [QRect(*coords) for coords in getattr(self.args, "capture_rect", [])] + extra

    def update_capture_regions(self):
        if not hasattr(self, "capture_warning"):
            return
        self.overlay.set_capture_regions(self.capture_regions())
        safe = self.overlay.enforce_safe_placement()
        mapping_failed = getattr(getattr(self, "capture_exclusion", None), "failure_reason", None)
        self.capture_warning.setText(
            "采集区域与当前显示器不匹配，悬浮窗已隐藏；请检查显示设置或重新选区。" if mapping_failed else
            "悬浮窗在采集区域之外。" if safe else
            "悬浮窗与采集区域重叠，已隐藏；可点击移到安全位置。")

    def eventFilter(self, watched, event):
        if watched is getattr(self, "chat", None) and event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show):
            self.update_capture_regions()
        return super().eventFilter(watched, event)

    def moveEvent(self, event):
        super().moveEvent(event)
        if hasattr(self, "chat"):
            self.update_capture_regions()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.centralWidget() and self.centralWidget().layout():
            self.centralWidget().layout().activate()
        if hasattr(self, "chat"):
            self.update_capture_regions()

    def place_overlay_safely(self):
        screen = self.screen().availableGeometry()
        width, height = self.overlay.width(), self.overlay.height()
        regions = self.capture_regions()
        # Test corners and region edges. No focus/activation API is called.
        xs = {screen.left() + 12, screen.right() - width - 12}
        ys = {screen.top() + 12, screen.bottom() - height - 12}
        for region in regions:
            xs.update((region.right() + 12, region.left() - width - 12))
            ys.update((region.bottom() + 12, region.top() - height - 12))
        for x in sorted(xs, reverse=True):
            for y in sorted(ys):
                candidate = QRect(x, y, width, height)
                if screen.contains(candidate) and not any(candidate.intersects(r) for r in regions):
                    self.overlay.move(x, y)
                    self.overlay.show()
                    self.update_capture_regions()
                    self.audit("overlay_repositioned", {})
                    return True
        self.overlay.hide()
        self.status("当前屏幕没有足够的安全区域；请缩小悬浮窗或调整采集区域")
        return False

    def passthrough_clicked(self):
        self.passthrough_clicks += 1
        self.click_probe.setText(f"穿透点击测试：{self.passthrough_clicks}")
        self.audit("passthrough_clicked", {})

    def display_chat(self, event):
        self.overlay.chat(event)
        self.audit("chat_displayed", {"event": event})

    def audit(self, kind, data):
        if self.trace_log:
            try:
                self.trace_log.write(kind, data, self.trace_snapshot())
            except Exception as exc:
                self.status(f"诊断日志失败：{exc}")

    def status(self, text):
        self.log.appendPlainText(text)
        self.statusBar().showMessage(text)

    def export_event(self, event):
        append_jsonl(self.args.jsonl, event)
        if event["type"] == "draft.result" and hasattr(self.backend, "publish"):
            self.backend.publish(event)
        self.status(f"JSONL → {event['type']} · {event['request_id']}")

    def select_target(self, target):
        p = self.controller.pending
        offered = [{"message_id": c.get("message_id"), "language": c["language"]} for c in self._offered_candidates]
        if p is None or p.request["request_id"] != self._candidate_request_id or target not in offered:
            self.status("已拒绝过期或未知候选；请重新请求")
            self.audit("candidate_rejected", {"target": target})
            return
        source_id = self._candidate_request_id
        self.translation_hotkey.cancel_wait()
        self.explicit_target = dict(target)
        self.controller.cancel("explicit_target_selected_new_request_required")
        self.target_label.setText(f"显式目标：{target['message_id']} / {target['language']}；返回草稿按热键")
        self.interactive.setChecked(False)
        self._candidate_request_id = None
        self._offered_candidates = []
        self.overlay.show_candidates([])
        self.audit("candidate_selected", {"source_request_id": source_id, "target": target})

    def copy_original(self):
        if self.controller.recovery:
            try:
                self.adapter.copy(self.controller.recovery.original)
            except Exception as exc:
                self.status(f"原文复制失败：{exc}")
            else:
                self.status("已显式复制原文；请自行确认目标输入框后粘贴")

    def load_replay(self):
        path, _ = QFileDialog.getOpenFileName(self, "载入 JSONL", str(Path(self.args.jsonl).parent), "JSONL (*.jsonl)")
        if not path:
            return
        try:
            backend = ReplayBackend(read_jsonl(path), self.delay.value())
        except Exception as exc:
            self.status(f"回放拒绝：{exc}")
            return
        self.controller.cancel("transport_changed")
        self.controller.backend = backend
        self.status("回放已载入；返回草稿按热键开始（保持记录中的原始 ID）")

    def on_send(self, text):
        self.send_count += 1
        self.send_label.setText(f"发送计数：{self.send_count}")
        self.chat.appendPlainText(f"本地手动发送 [{self.send_count}]: {text}")

    def showEvent(self, event):
        super().showEvent(event)
        # A one-time demo inbound event exercises the display-only branch.
        if (not getattr(self, "_welcomed", False) and not getattr(self.args, "backend_url", None)
                and not getattr(self.args, "translations_url", None)):
            self._welcomed = True
            self.controller.receive(new_event("chat.translated", self.args.session, None, {
                "source_message_id": "demo-chat-1", "source_revision": 1,
                "translated_text": "大家好！", "target_language": "zh-CN",
                "detected_source_language": "en", "status": "ready",
                "author": "Alex", "original_text": "Hello, team!",
            }))

    def closeEvent(self, event):
        self.timer.stop()
        self.controller.cancel("host_closed")
        self.translation_hotkey.close()
        self.restore_hotkey.close()
        self.overlay.close()
        if self.translation_feed:
            self.translation_feed.close()
        if hasattr(self.backend, "close"):
            self.backend.close()
        if hasattr(self, "peer"):
            self.peer.close()
        super().closeEvent(event)


def parser():
    p = argparse.ArgumentParser(description="Offline desktop draft translation test host")
    p.add_argument("--session", default="demo-001")
    p.add_argument("--native-language", default="zh-CN")
    p.add_argument("--initial-draft", default="大家好，我们准备好了。", help="Initial text in the controlled test input")
    p.add_argument("--hotkey", default="Ctrl+Alt+F8")
    p.add_argument("--restore-hotkey", default="Ctrl+Alt+F9")
    p.add_argument("--mode", choices=MockBackend.MODES, default="fixed")
    p.add_argument("--translation", default="Hello, everyone. We are ready.")
    p.add_argument("--delay", type=float, default=0)
    p.add_argument("--timeout", type=float, default=8)
    p.add_argument("--jsonl", type=Path, default=Path(__file__).resolve().parents[2] / "logs" / "events.jsonl")
    p.add_argument("--replay", type=Path)
    p.add_argument("--inbox", type=Path, help="Poll inbound JSONL without rebinding IDs or changing focus")
    p.add_argument("--retain-cancelled", action="store_true", help="Mock delivers even cancelled requests, for B safety tests")
    p.add_argument("--trace", type=Path, help="Opt-in local diagnostic JSONL; includes local drafts, NOT public wire protocol")
    p.add_argument("--b-peer", action="store_true", help="Open a second local window without input-adapter authority")
    def capture_rect(value):
        try:
            x, y, width, height = (int(part) for part in value.split(","))
            if width <= 0 or height <= 0:
                raise ValueError()
        except ValueError:
            raise argparse.ArgumentTypeError("采集区域格式为 x,y,width,height，尺寸必须为正数")
        return x, y, width, height
    p.add_argument("--capture-rect", action="append", type=capture_rect, default=[],
                   help="Additional capture exclusion in global Qt logical pixels: x,y,width,height; repeatable")
    p.add_argument("--capture-region-file", type=Path, help="DXcam region JSON; map physical pixels to Qt logical coordinates")
    p.add_argument("--backend-url", help="Explicit HTTP envelope endpoint; no assumed Java route")
    p.add_argument("--translations-url", help="Explicit read-only /translations feed URL for this session")
    p.add_argument("--network-timeout", type=float, default=5)
    p.add_argument("--token-env", default="MIX_TRANSLATION_BACKEND_TOKEN")
    return p


def main():
    args = parser().parse_args()
    if args.backend_url and args.replay:
        raise SystemExit("HTTP 后端与文件回放不能同时启用")
    if args.hotkey.lower() == args.restore_hotkey.lower():
        raise SystemExit("翻译和恢复热键不能相同")
    if args.delay < 0 or args.timeout <= 0:
        raise SystemExit("延迟必须非负，超时必须大于零")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Desktop Translation Interaction")
    app.setStyle("Fusion")
    host = TestHost(args)
    host.show()
    host.editor.setFocus()
    if args.b_peer:
        host.peer = QWidget()
        host.peer.setWindowTitle("B切窗测试窗口 · 无输入授权")
        peer_layout = QVBoxLayout(host.peer)
        peer_layout.addWidget(QLabel("切换到本窗口会撤销原宿主请求。这里没有输入适配器授权。"))
        peer_input = QLineEdit("PEER_UNCHANGED")
        peer_input.setAccessibleName("无授权测试输入框")
        peer_layout.addWidget(peer_input)
        host.peer.resize(500, 140)
        host.peer.move(850, 430)
        host.peer.show()
        app.aboutToQuit.connect(host.peer.close)
    return app.exec()
