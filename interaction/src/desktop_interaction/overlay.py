"""Output-only translucent overlay, with an explicit interactive layout mode.

Capture rectangles and window geometry use Qt global logical pixels. Geometry
events enforce exclusion synchronously, before Qt returns to painting; a host
timer is not the placement safety boundary.
"""
import copy

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QLabel, QListWidget, QPushButton, QSizeGrip, QVBoxLayout


class _OverlaySizeGrip(QSizeGrip):
    """Route a user resize through the overlay's before-move capture guard."""
    def __init__(self, overlay):
        super().__init__(overlay)
        self.overlay = overlay
        self._resize_start = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._resize_start = (event.globalPosition().toPoint(), self.overlay.size())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resize_start is not None and event.buttons() & Qt.MouseButton.LeftButton:
            start, size = self._resize_start
            delta = event.globalPosition().toPoint() - start
            self.overlay.resize(max(self.overlay.minimumWidth(), size.width() + delta.x()),
                                max(self.overlay.minimumHeight(), size.height() + delta.y()))
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._resize_start = None
        event.accept()


class TranslationOverlay(QFrame):
    candidate_selected = Signal(dict)
    geometry_changed = Signal()

    def __init__(self):
        super().__init__()
        self._capture_regions = []
        self._display_requested = False
        self._placement_hidden = False
        self._enforcing_placement = False
        self._interactive = False
        self._drag = None
        self._candidate_data = []
        self.setWindowTitle("译文悬浮窗 · 默认穿透")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                            Qt.WindowType.WindowStaysOnTopHint |
                            Qt.WindowType.WindowDoesNotAcceptFocus |
                            Qt.WindowType.WindowTransparentForInput)
        self.setStyleSheet("QFrame {border:0;} "
                           "QLabel,QListWidget {color:#e1efff; background:transparent; border:0;} "
                           "QPushButton {background:#285b85;color:white;padding:7px;}")
        layout = QVBoxLayout(self)
        self.title = QLabel("译文 · 穿透显示")
        self.title.setWordWrap(True)
        self.title.setFixedHeight(40)
        # A passive title must pass its mouse events to the frame's drag handler.
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.title.setAccessibleName("悬浮窗拖动标题")
        layout.addWidget(self.title)
        self.messages = QListWidget()
        self.messages.setWordWrap(True)
        self.messages.setMinimumHeight(64)
        layout.addWidget(self.messages)
        self.candidates = QListWidget()
        self.candidates.setAccessibleName("翻译目标候选")
        self.candidates.setMaximumHeight(110)
        self.candidates.setMinimumHeight(70)
        self.candidates.hide()
        layout.addWidget(self.candidates)
        self.choose = QPushButton("使用候选（返回输入框后再次按热键）")
        self.choose.clicked.connect(self._choose)
        self.choose.hide()
        layout.addWidget(self.choose)
        self.grip = _OverlaySizeGrip(self)
        self.grip.setAccessibleName("悬浮窗缩放手柄")
        self.grip.hide()
        layout.addWidget(self.grip, alignment=Qt.AlignmentFlag.AlignRight)
        self.setMinimumSize(340, 320)
        self.resize(380, 340)

    @property
    def is_interactive(self):
        return self._interactive

    def paintEvent(self, event):
        # A translucent top-level QWidget does not reliably paint stylesheet
        # backgrounds on Windows. Paint one alpha layer explicitly instead.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(17, 25, 38, 210))
        painter.drawRoundedRect(self.rect(), 12, 12)
        painter.end()
        super().paintEvent(event)

    def interaction_mode(self, enabled):
        enabled = bool(enabled)
        geometry = self.geometry()
        self._interactive = enabled
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        if enabled:
            # A normal top-level window is targetable by desktop accessibility
            # tools and the taskbar while the user explicitly edits its layout.
            flags |= Qt.WindowType.Window
        else:
            flags |= (Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput |
                      Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setWindowFlags(flags)
        self.setGeometry(geometry)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("译文悬浮窗 · 交互模式" if enabled else "译文悬浮窗 · 默认穿透")
        self.title.setText("译文 · 交互模式：拖动标题，右下角调整大小" if enabled else "译文 · 穿透显示")
        self.grip.setVisible(enabled)
        self.show()

    def set_capture_regions(self, regions):
        """Update already-known capture rectangles; never infer them from OCR."""
        self._capture_regions = [QRect(region) for region in regions if not region.isEmpty()]
        return self.enforce_safe_placement()

    def _overlaps_capture(self):
        geometry = self.frameGeometry()
        return any(geometry.intersects(region) for region in self._capture_regions)

    def enforce_safe_placement(self):
        """Hide any overlap immediately; restore a requested display when safe."""
        if self._enforcing_placement:
            return not self._placement_hidden
        self._enforcing_placement = True
        try:
            self._placement_hidden = self._overlaps_capture()
            visible = self._display_requested and not self._placement_hidden
            if visible != self.isVisible():
                # Bypass our public request setter; a safety hide is not a user
                # request to keep the window hidden after it moves away.
                QFrame.setVisible(self, visible)
            return not self._placement_hidden
        finally:
            self._enforcing_placement = False

    def setVisible(self, visible):
        self._display_requested = bool(visible)
        self.enforce_safe_placement()

    def show(self):
        self.setVisible(True)

    def hide(self):
        self.setVisible(False)

    def move(self, *args):
        point = QPoint(args[0]) if len(args) == 1 else QPoint(*args)
        target = QRect(self.frameGeometry())
        target.moveTopLeft(point)
        self._preflight_geometry(target)
        QFrame.move(self, *args)
        self.enforce_safe_placement()
        self.geometry_changed.emit()

    def resize(self, *args):
        size = QSize(args[0]) if len(args) == 1 else QSize(*args)
        size = size.expandedTo(self.minimumSize())
        target = QRect(self.frameGeometry())
        target.setSize(size)
        self._preflight_geometry(target)
        QFrame.resize(self, *args)
        self.enforce_safe_placement()
        self.geometry_changed.emit()

    def setGeometry(self, *args):
        target = QRect(args[0]) if len(args) == 1 else QRect(*args)
        target.setSize(target.size().expandedTo(self.minimumSize()))
        self._preflight_geometry(target)
        QFrame.setGeometry(self, *args)
        self.enforce_safe_placement()
        self.geometry_changed.emit()

    def _preflight_geometry(self, target):
        # Our title drag and resize grip enter here before a native geometry
        # mutation, so no requested move/resize paints an overlapping frame.
        if any(target.intersects(region) for region in self._capture_regions):
            self._placement_hidden = True
            QFrame.setVisible(self, False)

    def showEvent(self, event):
        self.enforce_safe_placement()
        super().showEvent(event)

    def closeEvent(self, event):
        self._display_requested = False
        super().closeEvent(event)

    def moveEvent(self, event):
        self.enforce_safe_placement()
        self.geometry_changed.emit()
        super().moveEvent(event)

    def resizeEvent(self, event):
        self.enforce_safe_placement()
        self.geometry_changed.emit()
        super().resizeEvent(event)

    def state_snapshot(self):
        geometry = self.frameGeometry()
        return {"geometry": {"x": geometry.x(), "y": geometry.y(),
                             "width": geometry.width(), "height": geometry.height()},
                "visible": self.isVisible(), "interactive": self._interactive,
                "safe": not self._overlaps_capture(), "overlap": self._overlaps_capture(),
                "placement_hidden": self._placement_hidden,
                "display_requested": self._display_requested,
                "transparent_input": bool(self.windowFlags() & Qt.WindowType.WindowTransparentForInput),
                "no_focus": bool(self.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus),
                "messages": [self.messages.item(i).text() for i in range(self.messages.count())],
                "candidates": copy.deepcopy(self._candidate_data),
                "capture_regions": [{"x": r.x(), "y": r.y(), "width": r.width(), "height": r.height()}
                                    for r in self._capture_regions]}

    def chat(self, event, *, compact=False, original_text=None):
        p = event["payload"]
        key = (event["session_id"], p["source_message_id"])
        existing = None
        for index in range(self.messages.count()):
            item = self.messages.item(index)
            record = item.data(Qt.ItemDataRole.UserRole)
            if record and tuple(record["key"]) == key:
                if record["revision"] >= p["source_revision"]:
                    return
                existing = item
                break
        author = p.get("author", p.get("author_hint")) or "作者未提供"
        original = p.get("original_text", "原文未提供")
        text = p.get("translated_text", "") if p["status"] == "ready" else f"翻译失败：{p['error']['message']}"
        if compact:
            language = (p.get("detected_source_language") or "und").split("-")[0]
            label = {"en": "英语", "ja": "日语", "ko": "韩语", "zh": "中文", "und": "公屏"}.get(language, language)
            display = f"{label}   {original_text}\n→  {text}" if original_text else f"{label}   {text}"
        else:
            display = f"{author} · {p['source_message_id']} / r{p['source_revision']}\n{original}\n→ {text}"
        if existing is None:
            self.messages.addItem(display)
            existing = self.messages.item(self.messages.count() - 1)
        else:
            existing.setText(display)
        existing.setData(Qt.ItemDataRole.UserRole, {"key": key, "revision": p["source_revision"]})
        while self.messages.count() > 50:
            self.messages.takeItem(0)
        self.messages.scrollToBottom()

    def show_candidates(self, candidates):
        self._candidate_data = copy.deepcopy(candidates)
        self.candidates.clear()
        for candidate in candidates:
            self.candidates.addItem(f"{candidate.get('author_hint') or candidate.get('message_id') or '未指定作者'} · {candidate['language']}")
        self.candidates.setVisible(bool(candidates))
        self.choose.setVisible(bool(candidates))

    def _choose(self):
        row = self.candidates.currentRow()
        if 0 <= row < len(self._candidate_data):
            target = self._candidate_data[row]
            self.candidate_selected.emit({"message_id": target.get("message_id"), "language": target["language"]})

    def mousePressEvent(self, event):
        if (self._interactive and event.button() == Qt.MouseButton.LeftButton and
                event.position().y() <= self.title.geometry().bottom() + 5):
            self._drag = event.globalPosition().toPoint() - self.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag = None
        super().mouseReleaseEvent(event)
