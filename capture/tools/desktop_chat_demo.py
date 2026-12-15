"""Show synthetic local chat frames for manual/real desktop capture validation.

This app does not capture the desktop, read another app, or synthesize input.
The ready file describes only the image rendered inside this app's own window.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sys

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class ImageCanvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pixmap = QPixmap()
        self.setMinimumSize(320, 160)
        self.on_geometry_changed = None

    def image_rect(self):
        if self.pixmap.isNull():
            return QRect()
        size = self.pixmap.size()
        size.scale(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRect((self.width()-size.width())//2, (self.height()-size.height())//2,
                     size.width(), size.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(8, 12, 18))
        if not self.pixmap.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(self.image_rect(), self.pixmap)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.on_geometry_changed:
            QTimer.singleShot(0, self.on_geometry_changed)


class DemoWindow(QWidget):
    def __init__(self, manifest_path, advance_seconds=0, ready_file=None):
        super().__init__()
        self.manifest_path = Path(manifest_path).resolve()
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.frames = manifest.get("frames", [])
        if not self.frames:
            raise ValueError("manifest must contain at least one image frame")
        self.index = 0
        self.ready_file = Path(ready_file).resolve() if ready_file else None
        self.setWindowTitle("Capture C Demo")
        self.setStyleSheet("background:#121821; color:#edf3f9; font-size:14px; QPushButton {padding:8px 16px;}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        header = QLabel("Capture C Demo · 本项目自制聊天图片；请只框选下方图片")
        layout.addWidget(header)
        self.canvas = ImageCanvas(self)
        self.canvas.on_geometry_changed = self.write_ready
        layout.addWidget(self.canvas, 1)
        controls = QHBoxLayout()
        previous = QPushButton("上一帧 / Previous")
        previous.clicked.connect(lambda: self.show_frame(self.index-1))
        following = QPushButton("下一帧 / Next")
        following.clicked.connect(lambda: self.show_frame(self.index+1))
        self.status = QLabel()
        controls.addWidget(previous)
        controls.addWidget(following)
        controls.addStretch(1)
        controls.addWidget(self.status)
        layout.addLayout(controls)
        self.timer = QTimer(self)
        if advance_seconds > 0:
            self.timer.setInterval(max(1, round(advance_seconds*1000)))
            self.timer.timeout.connect(lambda: self.show_frame((self.index+1) % len(self.frames)))
            self.timer.start()
        self.show_frame(0)

    def show_frame(self, index):
        self.index = min(max(index, 0), len(self.frames)-1)
        path = self.manifest_path.parent / self.frames[self.index]["image"]
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            raise ValueError(f"cannot load demo image: {path}")
        self.canvas.pixmap = pixmap
        self.canvas.update()
        self.status.setText(f"帧 {self.index+1} / {len(self.frames)} · {path.name}")
        QTimer.singleShot(0, self.write_ready)

    def moveEvent(self, event):
        super().moveEvent(event)
        QTimer.singleShot(0, self.write_ready)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(100, self.write_ready)

    def write_ready(self):
        if not self.ready_file or not self.isVisible():
            return
        rect = self.canvas.image_rect()
        origin = self.canvas.mapToGlobal(rect.topLeft())
        dpr = self.devicePixelRatioF()
        result = {
            "title": self.windowTitle(), "frame_index": self.index,
            "image": str(self.manifest_path.parent / self.frames[self.index]["image"]),
            "source_width": self.canvas.pixmap.width(), "source_height": self.canvas.pixmap.height(),
            "device_pixel_ratio": dpr,
            "image_rect_logical": {"left": origin.x(), "top": origin.y(), "width": rect.width(), "height": rect.height()},
            "created_at": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            "provenance": "Synthetic local image rendered in this demo window only.",
        }
        if sys.platform == "win32":
            # Native client origin avoids assuming that a mixed-DPI screen's
            # global logical origin can simply be multiplied by its scale.
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            user32.ClientToScreen.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
            user32.ClientToScreen.restype = wintypes.BOOL
            native_origin = wintypes.POINT(0, 0)
            if user32.ClientToScreen(wintypes.HWND(int(self.winId())), ctypes.byref(native_origin)):
                local = self.canvas.mapTo(self, rect.topLeft())
                result["image_rect_desktop_pixels"] = {
                    "left": native_origin.x+round(local.x()*dpr),
                    "top": native_origin.y+round(local.y()*dpr),
                    "width": round(rect.width()*dpr), "height": round(rect.height()*dpr),
                }
        self.ready_file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.ready_file.with_name(self.ready_file.name+".tmp")
        temp.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        temp.replace(self.ready_file)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path(__file__).resolve().parents[1]/"samples/b/manifest.json")
    parser.add_argument("--advance-seconds", type=float, default=0, help="0 keeps the image still; positive values cycle frames")
    parser.add_argument("--quit-after", type=float, default=0, help="auto-close seconds; 0 waits for manual close")
    parser.add_argument("--geometry", type=int, nargs=4, metavar=("X", "Y", "WIDTH", "HEIGHT"), default=(60, 60, 1100, 660))
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--stay-on-top", action="store_true", help="keep this synthetic demo visible during desktop capture validation")
    args = parser.parse_args(argv)
    if (not math.isfinite(args.advance_seconds) or not math.isfinite(args.quit_after)
            or args.advance_seconds < 0 or args.quit_after < 0 or min(args.geometry[2:]) < 320):
        parser.error("timers must be nonnegative and window width/height at least 320")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    try:
        window = DemoWindow(args.manifest, args.advance_seconds, args.ready_file)
    except (OSError, ValueError, KeyError) as exc:
        print(f"demo error: {exc}", file=sys.stderr)
        return 1
    if args.stay_on_top:
        window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
    window.setGeometry(*args.geometry)
    window.show()
    if args.quit_after:
        QTimer.singleShot(max(1, round(args.quit_after*1000)), window.close)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
