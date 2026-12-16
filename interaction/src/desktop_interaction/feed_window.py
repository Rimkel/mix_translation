"""Display-only chat viewer. No draft adapter, keyboard registration or POST."""
import argparse
import os
from pathlib import Path
import re
import sys

from PySide6.QtCore import QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .capture_exclusion import CaptureExclusion
from .overlay import TranslationOverlay, _resolve_palette
from .translation_feed import TranslationFeedClient


def _positions(areas, size, blocked, gap):
    """Try upper-right first, then the other corners and exclusion boundaries."""
    w, h = size.width(), size.height()
    for area in areas:
        xs = {area.left() + gap, area.right() + 1 - w - gap}
        ys = {area.top() + gap, area.bottom() + 1 - h - gap}
        for other in blocked:
            xs.update((other.left() - w - gap, other.right() + 1 + gap))
            ys.update((other.top() - h - gap, other.bottom() + 1 + gap))
        for x in sorted(xs, reverse=True):
            for y in sorted(ys):
                rect = QRect(x, y, w, h)
                if area.contains(rect) and not any(rect.intersects(other) for other in blocked):
                    yield rect


def _placement(areas, blocked, controls, preferred, minimum):
    for gap in (12, 0):
        for size in (preferred, minimum):
            for control in _positions(areas, controls, blocked, gap):
                overlay = next(_positions(areas, size, [*blocked, control], gap), None)
                if overlay is not None:
                    return control, overlay
    raise ValueError("屏幕没有足够空间显示译文和控制栏，请缩小聊天选区后重启")


class FeedWindow(QWidget):
    failed = Signal(str)
    stopped = Signal()

    def __init__(
        self,
        session,
        translations_url,
        capture_region_file=None,
        *,
        region=None,
        theme="ink_jade",
        color_mode="dark",
    ):
        super().__init__(
            None,
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/translations", translations_url)
        if not match or int(match[1]) > 65535 or not session.strip():
            raise ValueError("请指定有效会话和本机 Java 译文地址")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("公屏译文 · 控制栏")
        self._theme = theme
        self._color_mode = color_mode
        self._pal = _resolve_palette(theme, color_mode)

        self.overlay = TranslationOverlay(theme=theme, color_mode=color_mode)

        status_row = QHBoxLayout()
        status_row.setSpacing(6)
        self._dot = QLabel("●")
        self._dot.setFixedWidth(12)
        status_row.addWidget(self._dot)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        status_row.addWidget(self.status, 1)

        self.interactive = QCheckBox("交互模式")
        self.interactive.toggled.connect(self.overlay.interaction_mode)
        self.restore = QPushButton("恢复悬浮窗")
        self.restore.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restore.clicked.connect(self.restore_overlay)
        self.exit_button = QPushButton("停止智能会话" if region else "关闭退出")
        self.exit_button.setObjectName("dangerBtn")
        self.exit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.exit_button.clicked.connect(self.close)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(8)
        layout.addLayout(status_row)

        ime = os.environ.get("MIX_IME_STATUS") if not region else None
        if ime:
            self.ime_status = QLabel(
                {
                    "ready": "Mix 输入法已连接   ·   使用暂存快捷键",
                    "outdated": "Mix 输入法需更新   ·   仅公屏翻译",
                }.get(ime, "Mix 输入法未连接   ·   检查输入法后台")
            )
            self.ime_status.setStyleSheet(
                "color:" + (self._pal["accent"] if ime == "ready" else self._pal["smart"]) + ";font-size:12px;"
            )
            layout.addWidget(self.ime_status)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        tools.addWidget(self.interactive)
        tools.addStretch()
        tools.addWidget(self.restore)
        tools.addWidget(self.exit_button)
        layout.addLayout(tools)

        self.apply_theme(theme, color_mode)
        self.setFixedSize(self.sizeHint().expandedTo(QSize(352, 88)))
        self._closed = False
        self._hidden = False
        self.capture_notice = ""
        self._message = "正在连接"
        self._capture = CaptureExclusion(capture_region_file, self._notice)
        if region is not None:
            self._capture.config = dict(region)
        self._regions = []
        self._areas = []
        self._arrange()
        self.feed = TranslationFeedClient(
            translations_url,
            session,
            lambda event: self.overlay.chat(event, compact=True),
            timeout=2,
            notify=self._notice,
        )
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._poll)
        self._update_status()

    def apply_theme(self, theme="ink_jade", color_mode="dark"):
        self._theme, self._color_mode = theme, color_mode
        self._pal = _resolve_palette(theme, color_mode)
        pal = self._pal
        self.setStyleSheet(f"""
            QWidget {{
                background: transparent;
                color: {pal['text']};
                font-family: 'Microsoft YaHei UI';
                font-size: 12.5px;
            }}
            QLabel {{
                background: transparent;
                color: {pal['text']};
                font-weight: 600;
            }}
            QCheckBox {{
                color: {pal['text_secondary']};
                spacing: 6px;
            }}
            QPushButton {{
                padding: 5px 11px;
                background: {pal['card']};
                color: {pal['text']};
                border: 1px solid {pal['border']};
                border-radius: 7px;
                font-weight: 500;
            }}
            QPushButton:hover {{
                border-color: {pal['accent']};
                color: {pal['accent']};
            }}
            QPushButton#dangerBtn {{
                background: {pal['accent_soft']};
                color: {pal['accent']};
                border: 1px solid {pal['accent']};
                font-weight: 600;
            }}
            QPushButton#dangerBtn:hover {{
                background: {pal['accent']};
                color: {pal['accent_text']};
            }}
        """)
        self._dot.setStyleSheet(f"color:{pal['accent']};font-size:11px;background:transparent;")
        self.overlay.apply_theme(theme, color_mode)
        self.update()

    def paintEvent(self, event):
        pal = self._pal
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        bg = QColor(pal["canvas"])
        bg.setAlpha(236 if pal["mode"] == "dark" else 245)
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(pal["border"]), 1.0))
        painter.drawRoundedRect(rect, 12.0, 12.0)
        painter.end()
        super().paintEvent(event)

    def _notice(self, message):
        if "暂不可用" in message:
            self._message = "暂时断开，正在重连"
        elif "已恢复" in message:
            self._message = ""
        elif "重启" in message:
            self._message = "服务已重启，正在重新加载"
        else:
            self._message = "正在重新加载保留的消息"

    def _arrange(self, force=False):
        screens = QApplication.screens()
        areas = [screen.availableGeometry() for screen in screens]
        regions = self._capture.regions(screens)
        if self._capture.failure_reason:
            raise ValueError("无法将采集区域映射到当前屏幕，请重新框选聊天区域后启动")
        if not force and areas and self._areas == areas and self._regions == regions:
            return
        self.overlay.hide()
        self.hide()
        self._areas, self._regions = areas, regions
        control, display = _placement(
            areas, regions, self.size(), QSize(380, 340), self.overlay.minimumSize()
        )
        self.setGeometry(control)
        self.overlay.set_capture_regions([*regions, control])
        self.overlay.setGeometry(display)

    def _update_status(self):
        pal = self._pal
        if self.capture_notice:
            label = self.capture_notice
            dot_color = pal["smart"]
        elif not self.overlay.isVisible():
            label = "译文已隐藏，请点恢复悬浮窗"
            dot_color = pal["smart"]
        elif self._message:
            label = self._message
            dot_color = pal["smart"]
        else:
            label = f"已连接 · 最近 {self.overlay.messages.count()} 条"
            dot_color = pal["accent"]
        self._dot.setStyleSheet(f"color:{dot_color};font-size:11px;background:transparent;")
        self.status.setText("公屏译文  ·  " + label)

    def _show_pair(self):
        self.show()
        if self._closed:
            return
        self.overlay.show()
        if not self.overlay.isVisible():
            self._fail("无法在采集区外显示悬浮窗，请重新框选")
            return
        self._update_status()

    def start(self):
        self._show_pair()
        if not self._closed:
            self.timer.start()

    def _poll(self):
        if self._closed:
            return
        try:
            self._arrange()
        except ValueError as exc:
            self._fail(str(exc))
            return
        if not self._hidden and not self.isVisible():
            self._show_pair()
            if self._closed:
                return
        previous = self.feed.instance_id
        self.feed.poll()
        if previous is None and self.feed.instance_id is not None:
            self._message = ""
        self._update_status()

    def hide_pair(self):
        self._hidden = True
        self.overlay.hide()
        self.hide()

    def restore_overlay(self):
        if self._closed:
            return
        self._hidden = False
        try:
            self._arrange(force=True)
            self._show_pair()
        except ValueError as exc:
            self._fail(str(exc))

    def _fail(self, message):
        if self._closed:
            return
        self.overlay.hide()
        self.hide()
        self.close()
        self.failed.emit(message)

    def moveEvent(self, event):
        super().moveEvent(event)
        if self._closed or not hasattr(self, "feed"):
            return
        rect = self.frameGeometry()
        if any(rect.intersects(region) for region in self._regions):
            self._fail("控制栏将遮挡采集区，已停止显示，请重新选区")
        else:
            self.overlay.set_capture_regions([*self._regions, rect])

    def closeEvent(self, event):
        if not self._closed:
            self._closed = True
            self.timer.stop()
            self.feed.close()
            self.overlay.close()
            self.stopped.emit()
        super().closeEvent(event)


def main(argv=None):
    parser = argparse.ArgumentParser(description="只显示当前会话的公屏译文")
    parser.add_argument("--session", required=True)
    parser.add_argument("--translations-url", required=True)
    parser.add_argument("--capture-region-file", type=Path)
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    try:
        window = FeedWindow(args.session, args.translations_url, args.capture_region_file)
    except ValueError as exc:
        print(f"无法启动译文窗口。{exc}", file=sys.stderr)
        return 2

    def fail(message):
        print(message, file=sys.stderr)
        app.exit(2)

    window.failed.connect(fail)
    try:
        window.start()
        return 2 if window._closed else app.exec()
    finally:
        window.close()


if __name__ == "__main__":
    raise SystemExit(main())
