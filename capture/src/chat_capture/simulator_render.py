"""Render only our own simulated scene; never access a screen or input device."""
from __future__ import annotations

from bisect import bisect_right, insort_right
from dataclasses import dataclass
import math
import os
from operator import attrgetter
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QPainter, QTextLayout, QTextOption

from .simulator_script import ChatMessage, ChatScript


WIDTH, HEIGHT = 1920, 1080
_arrival = attrgetter("at_seconds")
_fonts_loaded = False


def ensure_fonts():
    """Use installed fonts also with Qt's offscreen backend (no system DB there)."""
    global _fonts_loaded
    if _fonts_loaded:
        return
    directory = Path(os.environ.get("WINDIR", "C:/Windows"))/"Fonts"
    for filename in ("msyh.ttc", "malgun.ttf", "meiryo.ttc", "arial.ttf"):
        path = directory/filename
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    if not QFontDatabase.families():
        raise RuntimeError("未找到可用字体，请安装中文、日文和韩文字体后重试")
    # Initialize widget defaults after loading fonts, rather than keeping the
    # offscreen platform's empty initial font (which renders even digits as tofu).
    font = QFont()
    font.setFamilies(["Microsoft YaHei UI", "Malgun Gothic", "Meiryo", "Arial"])
    font.setPointSize(10)
    QGuiApplication.setFont(font)
    _fonts_loaded = True


@dataclass(frozen=True)
class ChatStyle:
    rows: int = 8
    font_px: int = 20
    panel_width: int = 620
    panel_opacity: int = 65

    def __post_init__(self):
        if not 4 <= self.rows <= 16 or not 12 <= self.font_px <= 36:
            raise ValueError("rows must be 4..16 and font_px 12..36")
        if not 300 <= self.panel_width <= 1000 or not 0 <= self.panel_opacity <= 220:
            raise ValueError("invalid chat panel width or opacity")

    @property
    def line_height(self):
        return math.ceil(self.font_px * 1.4)

    @property
    def panel(self):
        height = self.rows * self.line_height + 20
        return QRectF(32, (HEIGHT-height)/2, self.panel_width, height)

    def panel_for(self, scene):
        """Keep the history centered on the left. Reserve space below for typing."""
        panel = self.panel
        scale = min(max(.80, scene.width() / WIDTH), scene.width() * .56 / self.panel_width,
                    max(1, scene.height() - 100) / panel.height())
        return QRectF(scene.left() + panel.left() * scale, scene.center().y() - panel.height() * scale / 2,
                      panel.width() * scale, panel.height() * scale)


class LocalVideo:
    """Bounded, one-frame decode cache for an explicitly selected local file."""
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_file():
            raise ValueError(f"背景视频不存在：{self.path}")
        self.capture = cv2.VideoCapture(str(self.path))
        self.closed = False
        self._index, self._image = -1, None
        try:
            if not self.capture.isOpened():
                raise ValueError("无法打开背景视频，请选择本地 MP4、AVI 或其他可解码视频")
            self.fps = float(self.capture.get(cv2.CAP_PROP_FPS))
            self.frames = int(self.capture.get(cv2.CAP_PROP_FRAME_COUNT))
            if not math.isfinite(self.fps) or not 0 < self.fps <= 500 or self.frames <= 0:
                raise ValueError("无法读取视频时长或帧率")
            self.duration = self.frames/self.fps
            self.frame_at(0)
        except BaseException:
            self.close()
            raise

    def frame_at(self, seconds):
        if self.closed:
            raise RuntimeError("video is closed")
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("video time must be finite and nonnegative")
        index = int((seconds % self.duration)*self.fps) % self.frames
        if index == self._index:
            return self._image
        if index != self._index + 1:
            if 0 < index-self._index <= 8:
                for _ in range(index-self._index-1):
                    if not self.capture.grab():
                        raise RuntimeError("背景视频解码中断")
            else:
                if not self.capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                    raise RuntimeError("背景视频无法定位到指定时间")
        ok, bgr = self.capture.read()
        if not ok or bgr is None:
            raise RuntimeError(f"背景视频第 {index} 帧解码失败")
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        self._image = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0],
                             QImage.Format.Format_RGB888).copy()
        self._index = index
        return self._image

    def close(self):
        if not self.closed:
            self.capture.release()
            self._image = None
            self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def _fragment(text, start, length):
    # QTextLine offsets use UTF-16 units; Python indexes Unicode code points.
    return text.encode("utf-16-le")[start*2:(start+length)*2].decode("utf-16-le")


class SceneRenderer:
    def __init__(self, script: ChatScript, style=None):
        ensure_fonts()
        self.script = script
        self.style = style or ChatStyle()
        self._cache_key = None
        self._lines = []
        self._replies: list[ChatMessage] = []
        self._reply_ids = set()

    def post(self, seconds, text):
        """Insert after all messages at this instant, including earlier paused replies."""
        message = ChatMessage("local-" + uuid4().hex, seconds, "我: " + text)
        insort_right(self._replies, message, key=_arrival)
        self._reply_ids.add(message.id)
        self._cache_key = None

    def clear_replies(self):
        self._replies.clear()
        self._reply_ids.clear()
        self._cache_key = None

    def _visible_lines(self, seconds):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("playback seconds must be finite and nonnegative")
        scripted = self.script.messages
        end = bisect_right(scripted, seconds, key=_arrival)
        sent = bisect_right(self._replies, seconds, key=_arrival)
        key = (end, sent, self.style)
        if key != self._cache_key:
            # A stable sort keeps scripted chat before replies at the same time.
            rows = self.style.rows
            appeared = list(scripted[max(0, end-rows):end])
            appeared.extend(self._replies[max(0, sent-rows):sent])
            appeared.sort(key=_arrival)
            font = QFont()
            font.setFamilies(["Microsoft YaHei UI", "Malgun Gothic", "Meiryo", "Arial"])
            font.setPixelSize(self.style.font_px)
            lines = []
            # Only the newest rows messages can possibly contribute to the last
            # rows visual lines. Keep complete line layout until after wrapping.
            for message in appeared[-self.style.rows:]:
                for paragraph in message.text.split("\n"):
                    layout = QTextLayout(paragraph or " ", font)
                    option = QTextOption()
                    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
                    layout.setTextOption(option)
                    layout.beginLayout()
                    while True:
                        line = layout.createLine()
                        if not line.isValid():
                            break
                        line.setLineWidth(self.style.panel_width-24)
                        line.setPosition(QPointF(0, 0))
                        fragment = _fragment(paragraph or " ", line.textStart(), line.textLength())
                        lines.append((message, layout, line, fragment))
                    layout.endLayout()
            self._lines = lines[-self.style.rows:]
            self._cache_key = key
        return self._lines

    def paint(self, painter, target, background, seconds):
        if target.isEmpty():
            return
        painter.save()
        painter.setClipRect(target)
        painter.fillRect(target, QColor(15, 25, 35))
        if background is not None and not background.isNull():
            source = QRectF(background.rect())
            scale = max(target.width()/source.width(), target.height()/source.height())
            crop_w, crop_h = target.width()/scale, target.height()/scale
            source = QRectF((source.width()-crop_w)/2, (source.height()-crop_h)/2, crop_w, crop_h)
            painter.drawImage(target, background, source)
        bounds = self.style.panel_for(target)
        panel = self.style.panel
        painter.translate(bounds.topLeft())
        painter.scale(bounds.width()/panel.width(), bounds.height()/panel.height())
        panel.moveTopLeft(QPointF())
        painter.fillRect(panel, QColor(5, 10, 15, self.style.panel_opacity))
        lines = self._visible_lines(seconds)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        painter.setClipRect(panel)
        top = panel.bottom()-10-len(lines)*self.style.line_height
        for index, (message, layout, line, _) in enumerate(lines):
            origin = QPointF(panel.left()+12, top+index*self.style.line_height)
            painter.setPen(QColor(0, 0, 0, 225))
            line.draw(painter, origin+QPointF(1.25, 1.25))
            painter.setPen(QColor(137, 245, 218) if message.id in self._reply_ids else QColor(245, 248, 251))
            line.draw(painter, origin)
        painter.restore()

    def render(self, background, seconds, width=WIDTH, height=HEIGHT):
        image = QImage(width, height, QImage.Format.Format_RGB888)
        image.fill(QColor(0, 0, 0))
        painter = QPainter(image)
        try:
            self.paint(painter, QRectF(0, 0, width, height), background, seconds)
        finally:
            painter.end()
        return image

    def snapshot(self, seconds):
        lines = self._visible_lines(seconds)
        panel = self.style.panel
        top = panel.bottom()-10-len(lines)*self.style.line_height
        return {"time_seconds": seconds, "reference_size": [WIDTH, HEIGHT],
                "chat_rect": [panel.x(), panel.y(), panel.width(), panel.height()],
                "rows_limit": self.style.rows, "font_px": self.style.font_px,
                "visible_lines": [{"message_id": message.id, "original_text": message.text,
                                   "text": fragment, "appeared_at": message.at_seconds,
                                   "bbox": [panel.left()+12, top+i*self.style.line_height,
                                            panel.left()+12+line.naturalTextWidth(),
                                            top+(i+1)*self.style.line_height]}
                                  for i, (message, _, line, fragment) in enumerate(lines)]}


def image_bgr(image):
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    array = np.frombuffer(image.bits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())
    rgb = array[:, :image.width()*3].reshape(image.height(), image.width(), 3)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
