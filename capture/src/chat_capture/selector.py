"""Qt region picker over a fresh DXcam image, without global DPI assumptions."""
from __future__ import annotations

import sys

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QPushButton, QVBoxLayout, QWidget)

from .region import build_region, fit_image_rect, selection_to_pixels


class SelectionCanvas(QWidget):
    selection_changed = Signal(object)

    def __init__(self, image_bgr, parent=None):
        super().__init__(parent)
        import numpy as np
        if not isinstance(image_bgr, np.ndarray) or image_bgr.dtype != np.uint8 or image_bgr.ndim != 3 or image_bgr.shape[2] != 3:
            raise ValueError("selector expects an 8-bit BGR image")
        image_bgr = np.ascontiguousarray(image_bgr)
        height, width = image_bgr.shape[:2]
        if not width or not height:
            raise ValueError("selector image must not be empty")
        self.image = QImage(image_bgr.data, width, height, image_bgr.strides[0], QImage.Format.Format_BGR888).copy()
        self.image_size = (width, height)
        self._selection = None
        self._start: QPointF | None = None
        self.setMinimumSize(240, 160)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setObjectName("selectionCanvas")

    @property
    def selection(self):
        return dict(self._selection) if self._selection else None

    def clear_selection(self):
        self._start = None
        self._selection = None
        self.selection_changed.emit(None)
        self.update()

    def image_rect(self):
        return QRectF(*fit_image_rect(self.image_size, (self.width(), self.height())))

    def selection_rect(self):
        if not self._selection:
            return QRectF()
        image = self.image_rect()
        scale = image.width()/self.image_size[0]
        s = self._selection
        return QRectF(image.left()+s["left"]*scale, image.top()+s["top"]*scale,
                      s["width"]*scale, s["height"]*scale)

    def _drag(self, point):
        if self._start is None:
            return
        self._selection = selection_to_pixels((self._start.x(), self._start.y()),
                                              (point.x(), point.y()), self.image_size,
                                              (self.width(), self.height()))
        self.selection_changed.emit(self.selection)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.image_rect().contains(event.position()):
            self._start = event.position()
            self._selection = None
            self.selection_changed.emit(None)
            self.update()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._start is not None:
            self._drag(event.position())
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._start is not None:
            self._drag(event.position())
            self._start = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#15191f"))
        rect = self.image_rect()
        painter.drawImage(rect, self.image)
        shade = QPainterPath()
        shade.addRect(rect)
        if self._selection:
            selected = self.selection_rect()
            cutout = QPainterPath()
            cutout.addRect(selected)
            shade = shade.subtracted(cutout)
        painter.fillPath(shade, QColor(0, 0, 0, 90))
        if self._selection:
            painter.setPen(QPen(QColor("#58d9ee"), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.selection_rect())


class RegionDialog(QDialog):
    def __init__(self, image_bgr, output_info: dict, parent=None):
        super().__init__(parent)
        self.output_info = dict(output_info)
        self.setWindowTitle("聊天区域框选")
        self.setObjectName("chatRegionDialog")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setMinimumSize(500, 360)
        layout = QVBoxLayout(self)
        title = QLabel("拖动框选聊天区域")
        title.setStyleSheet("font-size: 20px; font-weight: 600;")
        layout.addWidget(title)
        description = QLabel("在当前屏幕快照上拖动选区；回车确认，Esc 取消。需要调整时可重新拖动。")
        description.setWordWrap(True)
        layout.addWidget(description)
        self.canvas = SelectionCanvas(image_bgr, self)
        if self.canvas.image_size != (output_info.get("width"), output_info.get("height")):
            raise ValueError("selector image size differs from output descriptor")
        layout.addWidget(self.canvas, 1)
        self.status = QLabel("尚未选择区域")
        self.status.setObjectName("selectionStatus")
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.clear_button = QPushButton("重新框选")
        self.clear_button.setObjectName("clearSelectionButton")
        self.clear_button.clicked.connect(self.canvas.clear_selection)
        controls.addWidget(self.clear_button)
        controls.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.confirm_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.confirm_button.setText("使用此选区")
        self.confirm_button.setObjectName("confirmRegionButton")
        self.confirm_button.setEnabled(False)
        self.confirm_button.setDefault(True)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        controls.addWidget(self.buttons)
        layout.addLayout(controls)
        self.canvas.selection_changed.connect(self._selection_changed)
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen else None
        self.resize(min(1200, available.width()-80) if available else 1000,
                    min(820, available.height()-80) if available else 700)

    def _selection_changed(self, selection):
        self.confirm_button.setEnabled(selection is not None)
        if selection:
            self.status.setText(f"选区：{selection['width']} × {selection['height']} 像素  ·  左上角 ({selection['left']}, {selection['top']})")
        else:
            self.status.setText("尚未选择区域")

    def accept(self):
        if self.canvas.selection:
            super().accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accept()
            event.accept()
        else:
            super().keyPressEvent(event)

    def config(self):
        selection = self.canvas.selection
        return build_region(selection, self.output_info) if selection else None


def choose_region(image_bgr, output_info: dict) -> dict | None:
    """Show the picker; cancel returns None and writes no file."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([sys.argv[0]])
    if not isinstance(app, QApplication):
        raise RuntimeError("region selection requires a QApplication, not QCoreApplication")
    dialog = RegionDialog(image_bgr, output_info)
    result = dialog.exec()
    config = dialog.config() if result == QDialog.DialogCode.Accepted else None
    dialog.close()
    dialog.deleteLater()
    app.processEvents()
    return config
