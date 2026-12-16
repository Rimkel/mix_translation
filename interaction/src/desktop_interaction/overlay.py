"""Output-only translucent overlay, with an explicit interactive layout mode.

Capture rectangles and window geometry use Qt global logical pixels. Geometry
events enforce exclusion synchronously, before Qt returns to painting; a host
timer is not the placement safety boundary.
"""
import copy

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QSizeGrip,
    QStyledItemDelegate,
    QVBoxLayout,
)

_FALLBACK_PALETTE = {
    "name": "ink_jade",
    "mode": "dark",
    "canvas": "#0F141B",
    "card": "#17202B",
    "border": "#263242",
    "rim_rgb": (255, 255, 255),
    "rim_alpha": 28,
    "accent": "#14B8A6",
    "accent_hover": "#2DD4BF",
    "accent_soft": "#103536",
    "accent_text": "#041614",
    "quick": "#38BDF8",
    "smart": "#F59E0B",
    "danger": "#F43F5E",
    "text": "#F1F5F9",
    "text_secondary": "#94A3B8",
    "text_muted": "#64748B",
}

_LANG_COLORS = {
    "英语": ("#38BDF8", "#102C3D"),
    "日语": ("#F472B6", "#38182C"),
    "韩语": ("#A78BFA", "#241D3D"),
    "中文": ("#2DD4BF", "#0E3331"),
    "公屏": ("#94A3B8", "#1E293B"),
}


def _resolve_palette(theme="ink_jade", color_mode="dark"):
    try:
        from interaction.ime.pime.mix_theme import palette
        return palette(theme, color_mode)
    except Exception:
        return dict(_FALLBACK_PALETTE)


class _MessageCardDelegate(QStyledItemDelegate):
    """Render each translated chat line as a clean frosted bubble with a language pill."""

    def __init__(self, parent, get_palette):
        super().__init__(parent)
        self._get_palette = get_palette

    def _split_badge(self, text: str):
        for tag in ("英语", "日语", "韩语", "中文", "公屏"):
            prefix = tag + "   "
            if text.startswith(prefix):
                return tag, text[len(prefix):]
        return None, text

    def sizeHint(self, option, index):
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        badge, body = self._split_badge(text)
        width = max(220, option.rect.width() - 28)
        font = QFont("Microsoft YaHei UI", 10)
        fm = QFontMetrics(font)
        content_w = width - (52 if badge else 18)
        bounds = fm.boundingRect(0, 0, max(120, content_w), 2000,
                                 Qt.TextFlag.TextWordWrap, body)
        return QSize(option.rect.width(), max(38, bounds.height() + 20))

    def paint(self, painter, option, index):
        pal = self._get_palette()
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        badge, body = self._split_badge(text)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        card = QRectF(option.rect.adjusted(4, 3, -4, -3))
        card_bg = QColor(pal["card"])
        card_bg.setAlpha(208 if pal["mode"] == "dark" else 235)
        painter.setBrush(card_bg)
        border = QColor(pal["border"])
        border.setAlpha(155)
        painter.setPen(QPen(border, 1.0))
        painter.drawRoundedRect(card, 9.0, 9.0)

        x = card.left() + 10.0
        top = card.top() + 8.0
        if badge:
            fg_hex, bg_hex = _LANG_COLORS.get(badge, (pal["accent"], pal["accent_soft"]))
            pill = QRectF(x, top + 1.0, 34.0, 20.0)
            painter.setBrush(QColor(bg_hex))
            painter.setPen(QPen(QColor(fg_hex), 0.9))
            painter.drawRoundedRect(pill, 6.0, 6.0)
            badge_font = QFont("Microsoft YaHei UI", 8)
            badge_font.setBold(True)
            painter.setFont(badge_font)
            painter.setPen(QColor(fg_hex))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, badge)
            x += 42.0

        body_font = QFont("Microsoft YaHei UI", 10)
        painter.setFont(body_font)
        painter.setPen(QColor(pal["text"]))
        text_rect = QRectF(x, top, max(60.0, card.right() - x - 10.0), card.height() - 14.0)
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap, body)
        painter.restore()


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
            self.overlay.resize(
                max(self.overlay.minimumWidth(), size.width() + delta.x()),
                max(self.overlay.minimumHeight(), size.height() + delta.y()),
            )
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._resize_start = None
        event.accept()


class TranslationOverlay(QFrame):
    candidate_selected = Signal(dict)
    geometry_changed = Signal()

    def __init__(self, *, theme="ink_jade", color_mode="dark"):
        super().__init__()
        self._capture_regions = []
        self._display_requested = False
        self._placement_hidden = False
        self._enforcing_placement = False
        self._interactive = False
        self._drag = None
        self._candidate_data = []
        self._theme = theme
        self._color_mode = color_mode
        self._pal = _resolve_palette(theme, color_mode)

        self.setWindowTitle("译文悬浮窗 · 默认穿透")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(8)
        self._dot = QLabel("●")
        self._dot.setFixedWidth(12)
        self._dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        header.addWidget(self._dot)
        self.title = QLabel("公屏译文 · 穿透显示")
        self.title.setWordWrap(True)
        self.title.setFixedHeight(34)
        # A passive title must pass its mouse events to the frame's drag handler.
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.title.setAccessibleName("悬浮窗拖动标题")
        header.addWidget(self.title, 1)
        layout.addLayout(header)

        self.messages = QListWidget()
        self.messages.setWordWrap(True)
        self.messages.setMinimumHeight(64)
        self.messages.setSpacing(2)
        self.messages.setItemDelegate(_MessageCardDelegate(self.messages, lambda: self._pal))
        layout.addWidget(self.messages, 1)

        self.candidates = QListWidget()
        self.candidates.setAccessibleName("翻译目标候选")
        self.candidates.setMaximumHeight(110)
        self.candidates.setMinimumHeight(70)
        self.candidates.hide()
        layout.addWidget(self.candidates)

        self.choose = QPushButton("使用候选（返回输入框后再次按热键）")
        self.choose.setCursor(Qt.CursorShape.PointingHandCursor)
        self.choose.clicked.connect(self._choose)
        self.choose.hide()
        layout.addWidget(self.choose)

        self.grip = _OverlaySizeGrip(self)
        self.grip.setAccessibleName("悬浮窗缩放手柄")
        self.grip.hide()
        layout.addWidget(self.grip, alignment=Qt.AlignmentFlag.AlignRight)

        self.apply_theme(theme, color_mode)
        self.setMinimumSize(340, 320)
        self.resize(380, 340)

    def apply_theme(self, theme="ink_jade", color_mode="dark"):
        self._theme, self._color_mode = theme, color_mode
        self._pal = _resolve_palette(theme, color_mode)
        pal = self._pal
        dot_color = pal["smart"] if self._interactive else pal["accent"]
        self._dot.setStyleSheet(f"color:{dot_color};font-size:11px;background:transparent;")
        self.setStyleSheet(f"""
            QFrame {{border:0; font-family:'Microsoft YaHei UI';}}
            QLabel {{color:{pal['text_secondary']}; font-size:12.5px; font-weight:600; background:transparent; border:0;}}
            QListWidget {{color:{pal['text']}; background:transparent; border:0; outline:0;}}
            QListWidget::item:selected {{background:{pal['accent_soft']}; color:{pal['accent']}; border-radius:8px;}}
            QPushButton {{background:{pal['accent']}; color:{pal['accent_text']}; border:none; border-radius:8px; padding:7px 12px; font-weight:700;}}
            QPushButton:hover {{background:{pal['accent_hover']};}}
            QScrollBar:vertical {{width:6px; background:transparent;}}
            QScrollBar::handle:vertical {{background:{pal['border']}; border-radius:3px; min-height:24px;}}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{height:0;}}
        """)
        self.messages.viewport().update()
        self.update()

    @property
    def is_interactive(self):
        return self._interactive

    def paintEvent(self, event):
        # A translucent top-level QWidget does not reliably paint stylesheet
        # backgrounds on Windows. Paint one layered frosted surface explicitly.
        pal = self._pal
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)

        bg = QColor(pal["canvas"])
        bg.setAlpha(210 if pal["mode"] == "dark" else 238)
        painter.setBrush(bg)
        border_color = QColor(pal["smart"] if self._interactive else pal["border"])
        border_color.setAlpha(230 if self._interactive else 190)
        painter.setPen(QPen(border_color, 1.6 if self._interactive else 1.0))
        painter.drawRoundedRect(rect, 13.0, 13.0)

        # Subtle top inner rim light for Fluent glass depth.
        rim_r, rim_g, rim_b = pal.get("rim_rgb", (255, 255, 255))
        rim = QColor(rim_r, rim_g, rim_b, pal.get("rim_alpha", 28))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(rim, 1.0))
        painter.drawRoundedRect(rect.adjusted(1.0, 1.0, -1.0, -1.0), 12.0, 12.0)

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
            flags |= (
                Qt.WindowType.Tool
                | Qt.WindowType.WindowTransparentForInput
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
        self.setWindowFlags(flags)
        self.setGeometry(geometry)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("译文悬浮窗 · 交互模式" if enabled else "译文悬浮窗 · 默认穿透")
        self.title.setText("公屏译文 · 交互模式：拖动标题，右下角缩放" if enabled else "公屏译文 · 穿透显示")
        self.grip.setVisible(enabled)
        self.apply_theme(self._theme, self._color_mode)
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
        return {
            "geometry": {
                "x": geometry.x(),
                "y": geometry.y(),
                "width": geometry.width(),
                "height": geometry.height(),
            },
            "visible": self.isVisible(),
            "interactive": self._interactive,
            "safe": not self._overlaps_capture(),
            "overlap": self._overlaps_capture(),
            "placement_hidden": self._placement_hidden,
            "display_requested": self._display_requested,
            "transparent_input": bool(self.windowFlags() & Qt.WindowType.WindowTransparentForInput),
            "no_focus": bool(self.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus),
            "messages": [self.messages.item(i).text() for i in range(self.messages.count())],
            "candidates": copy.deepcopy(self._candidate_data),
            "capture_regions": [
                {"x": r.x(), "y": r.y(), "width": r.width(), "height": r.height()}
                for r in self._capture_regions
            ],
        }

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
            self.candidates.addItem(
                f"{candidate.get('author_hint') or candidate.get('message_id') or '未指定作者'} · {candidate['language']}"
            )
        self.candidates.setVisible(bool(candidates))
        self.choose.setVisible(bool(candidates))

    def _choose(self):
        row = self.candidates.currentRow()
        if 0 <= row < len(self._candidate_data):
            target = self._candidate_data[row]
            self.candidate_selected.emit(
                {"message_id": target.get("message_id"), "language": target["language"]}
            )

    def mousePressEvent(self, event):
        if (
            self._interactive
            and event.button() == Qt.MouseButton.LeftButton
            and event.position().y() <= self.title.geometry().bottom() + 10
        ):
            self._drag = event.globalPosition().toPoint() - self.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag = None
        super().mouseReleaseEvent(event)
