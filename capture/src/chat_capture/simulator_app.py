"""Local background-video player with timed, small simulated chat messages."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import math
from pathlib import Path
import sys
from time import monotonic

from PySide6.QtCore import QCoreApplication, QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QKeySequence, QPainter
from PySide6.QtWidgets import (QApplication, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QMainWindow, QMessageBox, QProgressDialog, QPushButton,
                               QSlider, QSpinBox, QVBoxLayout, QWidget)

from .simulator_script import load_script
from .simulator_render import ChatStyle, LocalVideo, SceneRenderer, ensure_fonts


def sample_directory():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)/"samples"/"simulator"
    return Path(__file__).resolve().parents[2]/"samples"/"simulator"


def time_label(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds//60:02d}:{seconds%60:02d}"


class ChatEditor(QLineEdit):
    """Ordinary single-line system IME target. No global keys or document hooks."""
    composing = False

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in (
                Qt.Key.Key_Space, Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if (self.composing or event.isAutoRepeat() or
                    event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
                event.accept()
                return
        if event.key() == Qt.Key.Key_Escape and not self.composing:
            self.parentWidget().setFocus()
            event.accept()
            return
        super().keyPressEvent(event)


class SceneCanvas(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(480, 180)
        self.renderer = self.background = None
        self.seconds = 0.0
        self.editor = ChatEditor(self)
        self.editor.setAccessibleName("公屏聊天输入框")
        self.editor.setPlaceholderText("输入消息，按 Enter 发送")
        self.editor.setMaxLength(2000)
        self.editor.setStyleSheet("""
            QLineEdit { color:#f3f8ff; background:rgba(9,17,25,205);
                border:1px solid rgba(183,208,226,95); border-radius:4px; padding:0 9px;
                font-size:15px; selection-background-color:#246878; }
            QLineEdit:focus { border-color:#71daca; }
        """)
        self.send = QPushButton("发送", self)
        self.send.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.send.setStyleSheet("""
            QPushButton { color:#c5fff3; font-size:14px; border-radius:4px;
                border:1px solid #467b7a; padding:0; background:rgba(17,57,62,225); }
            QPushButton:hover { background:#275d61; }
            QPushButton:pressed { background:#13383c; }
        """)
        self.editor.returnPressed.connect(self.post_message)
        self.send.clicked.connect(self.post_message)

    def scene_rect(self):
        return QRectF(self.rect())

    def place_editor(self):
        if self.renderer is None:
            return
        panel = self.renderer.style.panel_for(self.scene_rect()).toRect()
        y = panel.bottom() + 7
        # Very tall rows on a short window can shrink the history to less
        # than one button width. Keep the editor usable in that case.
        width = max(panel.width(), 244)
        self.editor.setGeometry(panel.left(), y, width-68, 34)
        self.send.setGeometry(panel.left()+width-62, y, 62, 34)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_editor()

    def post_message(self):
        text = self.editor.text()
        if not self.renderer or self.editor.composing or not text.strip():
            return
        self.renderer.post(self.seconds, text)
        self.editor.clear()
        self.editor.setFocus()
        self.update()

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.hasFocus()
                and not event.isAutoRepeat() and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
            self.editor.setFocus()
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(8, 12, 18))
        if self.renderer is not None:
            self.renderer.paint(painter, self.scene_rect(), self.background, self.seconds)
        painter.end()


class SimulatorWindow(QMainWindow):
    def __init__(self, background=None, subtitles=None, style=None):
        super().__init__()
        ensure_fonts()
        self.setWindowTitle("聊天模拟器")
        bounds = self.screen().availableGeometry()
        self.resize(min(1360, bounds.width() - 20), min(880, bounds.height() - 48))
        self.video = self.script = self.renderer = None
        self.background_path = self.script_path = None
        self.seconds = 0.0
        self.playing = False
        self.exporting = False
        self._anchor = 0.0
        self._closed = False
        self._default_script = sample_directory()/"chat_zh_ja_ko.json"
        self.style = style or ChatStyle()
        self.setStyleSheet("QMainWindow, QWidget {background:#151d29; color:#edf2f7;} "
                           "QPushButton {background:#29384c; padding:7px 12px; border:1px solid #41516a; border-radius:4px;} "
                           "QPushButton:disabled {color:#8290a3;} QLineEdit {background:#101722; padding:6px;} "
                           "QSpinBox,QDoubleSpinBox {padding:4px;} QSlider {min-height:22px;}")
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(8)
        self.sources = QWidget()
        source_layout = QVBoxLayout(self.sources)
        source_layout.setContentsMargins(0, 0, 0, 0)
        first = QHBoxLayout()
        self.video_name = QLineEdit()
        self.video_name.setReadOnly(True)
        self.video_name.setPlaceholderText("请选择背景视频，或使用内置样例")
        choose_video = QPushButton("选择背景视频")
        choose_video.clicked.connect(self.choose_video)
        first.addWidget(choose_video)
        first.addWidget(self.video_name, 1)
        builtin = QPushButton("使用内置样例")
        builtin.clicked.connect(self.load_defaults)
        first.addWidget(builtin)
        source_layout.addLayout(first)
        second = QHBoxLayout()
        self.script_name = QLineEdit()
        self.script_name.setReadOnly(True)
        self.script_name.setPlaceholderText("对话文件：JSON / SRT / TXT")
        choose_script = QPushButton("选择对话文件")
        choose_script.clicked.connect(self.choose_script)
        second.addWidget(choose_script)
        second.addWidget(self.script_name, 1)
        self.rows = QSpinBox()
        self.rows.setRange(4, 16)
        self.rows.setValue(self.style.rows)
        self.font_size = QSpinBox()
        self.font_size.setRange(12, 36)
        self.font_size.setValue(self.style.font_px)
        second.addWidget(QLabel("可见行数"))
        second.addWidget(self.rows)
        second.addWidget(QLabel("字体（1080p）"))
        second.addWidget(self.font_size)
        source_layout.addLayout(second)
        self.rows.valueChanged.connect(self.change_style)
        self.font_size.valueChanged.connect(self.change_style)
        layout.addWidget(self.sources)
        self.canvas = SceneCanvas()
        self.canvas.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        layout.addWidget(self.canvas, 1)
        self.canvas.setFocus()
        self.controls = QWidget()
        controls = QVBoxLayout(self.controls)
        controls.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.play_button = QPushButton("播放")
        self.play_button.clicked.connect(self.toggle_play)
        self.play_button.clicked.connect(lambda: self.canvas.setFocus())
        restart = QPushButton("从头开始")
        restart.clicked.connect(self.restart)
        self.progress = QSlider(Qt.Orientation.Horizontal)
        self.progress.setRange(0, 1)
        self.progress.sliderMoved.connect(lambda value: self.seek(value/1000))
        self.progress.sliderPressed.connect(self.pause)
        self.clock = QLabel("00:00 / 00:00")
        self.speed = QDoubleSpinBox()
        self.speed.setRange(0.25, 4.0)
        self.speed.setSingleStep(0.25)
        self.speed.setValue(1.0)
        self.speed.setSuffix(" ×")
        self.speed.valueChanged.connect(self.change_speed)
        export = QPushButton("导出测试视频")
        export.clicked.connect(self.choose_export)
        fullscreen = QPushButton("全屏 F11")
        fullscreen.clicked.connect(self.toggle_fullscreen)
        for widget in (self.play_button, restart, self.progress, self.clock, self.speed, export, fullscreen):
            row.addWidget(widget, 1 if widget is self.progress else 0)
        controls.addLayout(row)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        controls.addWidget(self.status)
        layout.addWidget(self.controls)
        for key, callback in (("Space", self.toggle_play), ("F11", self.toggle_fullscreen), ("Esc", self.leave_fullscreen)):
            action = QAction(self)
            action.setShortcut(QKeySequence(key))
            action.triggered.connect(callback)
            self.addAction(action)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.tick)
        try:
            self.set_background(background or sample_directory()/"background.mp4")
            self.set_script(subtitles or self._default_script)
        except BaseException:
            self.close()
            raise

    def _error(self, exc):
        QMessageBox.warning(self, "无法完成操作", str(exc))

    def choose_video(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择背景视频", "", "视频 (*.mp4 *.avi *.mkv *.mov *.webm *.wmv);;所有文件 (*)")
        if path:
            try:
                self.set_background(path)
            except (OSError, ValueError, RuntimeError) as exc:
                self._error(exc)

    def choose_script(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择对话文件", "", "对话字幕 (*.json *.srt *.txt);;所有文件 (*)")
        if path:
            try:
                self.set_script(path)
            except (OSError, ValueError, RuntimeError) as exc:
                self._error(exc)

    def load_defaults(self):
        try:
            self.set_background(sample_directory()/"background.mp4")
            self.set_script(self._default_script)
        except (OSError, ValueError, RuntimeError) as exc:
            self._error(exc)

    def set_background(self, path):
        replacement = LocalVideo(path)
        self.pause()
        if self.video:
            self.video.close()
        self.video = replacement
        self.background_path = replacement.path
        self.video_name.setText(str(replacement.path))
        self.video_name.setToolTip(str(replacement.path))
        self.refresh()

    def set_script(self, path):
        replacement = load_script(path)
        self.pause()
        self.script = replacement
        self.script_path = Path(path).resolve()
        self.renderer = SceneRenderer(replacement, self.style)
        self.canvas.renderer = self.renderer
        self.canvas.place_editor()
        self.script_name.setText(str(self.script_path))
        self.script_name.setToolTip(str(self.script_path))
        self.progress.setRange(0, math.ceil(replacement.duration_seconds*1000))
        self.seek(0)
        self.status.setText(f"{replacement.title}  ·  {len(replacement.messages)} 句  ·  Enter 发送到本地公屏  ·  从头开始会清空自己的消息")

    def change_style(self):
        self.style = replace(self.style, rows=self.rows.value(), font_px=self.font_size.value())
        if self.renderer:
            self.renderer.style = self.style
            self.canvas.place_editor()
            self.refresh()

    def change_speed(self):
        self._anchor = monotonic()

    def restart(self):
        self.renderer.clear_replies()
        self.seek(0)

    def toggle_play(self):
        if self.exporting or self._closed:
            return
        if self.playing:
            self.pause()
            return
        if self.script and self.video:
            if self.seconds >= self.script.duration_seconds:
                self.restart()
            self.playing = True
            self._anchor = monotonic()
            self.play_button.setText("暂停")
            self.timer.start()

    def pause(self):
        self.playing = False
        self.timer.stop()
        self.play_button.setText("播放")

    def seek(self, seconds):
        if not self.script:
            return
        if not math.isfinite(float(seconds)):
            raise ValueError("播放位置必须是有限秒数")
        self.seconds = min(max(0.0, float(seconds)), self.script.duration_seconds)
        self._anchor = monotonic()
        self.refresh()

    def tick(self):
        if not self.playing:
            return
        now = monotonic()
        self.seconds += (now-self._anchor)*self.speed.value()
        self._anchor = now
        if self.seconds >= self.script.duration_seconds:
            self.seconds = self.script.duration_seconds
            self.pause()
        try:
            self.refresh()
        except (ValueError, RuntimeError) as exc:
            self.pause()
            self.status.setText(str(exc))

    def refresh(self):
        if self.video:
            self.canvas.background = self.video.frame_at(self.seconds)
        self.canvas.seconds = self.seconds
        self.canvas.update()
        if self.script:
            if not self.progress.isSliderDown():
                self.progress.setValue(round(self.seconds*1000))
            self.clock.setText(f"{time_label(self.seconds)} / {time_label(self.script.duration_seconds)}")

    def toggle_fullscreen(self):
        if self.isFullScreen():
            self.leave_fullscreen()
        else:
            self.sources.hide()
            self.controls.hide()
            self.centralWidget().layout().setContentsMargins(0, 0, 0, 0)
            self.showFullScreen()
            if not self.canvas.editor.hasFocus():
                self.canvas.setFocus()

    def leave_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            self.sources.show()
            self.controls.show()
            self.centralWidget().layout().setContentsMargins(10, 8, 10, 8)

    def choose_export(self):
        if self.exporting or not self.script or not self.video:
            return
        self.pause()
        path, _ = QFileDialog.getSaveFileName(self, "导出带聊天的测试视频（使用新的文件名）", "chat-test.mp4", "MP4 (*.mp4);;AVI (*.avi)")
        if not path:
            return
        dialog = QProgressDialog("正在生成带聊天的测试视频…", "取消", 0, 100, self)
        dialog.setWindowTitle("导出视频")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0)
        self.exporting = True

        def progress(current, total):
            dialog.setValue(round(current/total*100))
            QApplication.processEvents()
            return not dialog.wasCanceled() and not self._closed

        try:
            from .simulator_export import export_video
            result = export_video(self.background_path, self.script, path, self.style, progress=progress)
            self.status.setText(f"视频已保存：{result['video']}")
        except InterruptedError:
            self.status.setText("已取消导出。")
        except (OSError, ValueError, RuntimeError) as exc:
            self._error(exc)
        finally:
            dialog.close()
            self.exporting = False

    def closeEvent(self, event):
        if self._closed:
            event.accept()
            return
        self.pause()
        self._closed = True
        if self.video:
            self.video.close()
        event.accept()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--background", type=Path)
    parser.add_argument("--subtitles", type=Path)
    parser.add_argument("--rows", type=int, default=8)
    parser.add_argument("--font-size", type=int, default=20)
    parser.add_argument("--autoplay", action="store_true")
    parser.add_argument("--quit-after", type=float, default=0, help="auto-close for bounded validation")
    parser.add_argument("--export-video", type=Path, help="render a test video without opening a player window")
    parser.add_argument("--fps", type=float, default=24)
    parser.add_argument("--self-test-report", type=Path, help="render our own frames, close decoder, report health, then exit")
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    window = None
    try:
        style = ChatStyle(args.rows, args.font_size)
        if not math.isfinite(args.quit_after) or args.quit_after < 0:
            raise ValueError("quit-after must be finite and nonnegative")
        background = args.background or sample_directory()/"background.mp4"
        subtitles = args.subtitles or sample_directory()/"chat_zh_ja_ko.json"
        if args.export_video:
            from .simulator_export import export_video
            report = export_video(background, load_script(subtitles), args.export_video, style, args.fps)
            if sys.stdout is not None:
                print(json.dumps(report, ensure_ascii=True))
            return 0
        window = SimulatorWindow(background, subtitles, style)
        if args.self_test_report:
            window.seek(35)
            renderer = window.renderer
            editor = window.canvas.editor
            blank_draft = not editor.text()
            editor.setText("我也到北门了。")
            editor.returnPressed.emit()
            snapshot = renderer.snapshot(window.seconds)
            args.self_test_report.parent.mkdir(parents=True, exist_ok=True)
            preview = args.self_test_report.with_suffix(".png")
            if not window.grab().save(str(preview)):
                raise OSError("Cannot save own-scene test image")
            window.toggle_play()
            window.close()
            report = {"messages": len(window.script.messages), "duration_seconds": window.script.duration_seconds,
                      "source": str(window.background_path), "background_frames": window.video.frames,
                      "preview": str(preview), "snapshot": snapshot, "decoder_closed": window.video.closed,
                      "timer_active_after_close": window.timer.isActive(), "screen_capture_used": False,
                      "chat_input": True, "blank_draft": blank_draft,
                      "chat_sent_visible": snapshot["visible_lines"][-1]["original_text"] == "我: 我也到北门了。"
                                           and not editor.text()}
            with args.self_test_report.open("x", encoding="utf-8") as stream:
                json.dump(report, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            return 0
        window.show()
        if args.autoplay:
            window.toggle_play()
        if args.quit_after:
            QTimer.singleShot(round(args.quit_after*1000), window.close)
        return app.exec()
    except (OSError, ValueError, RuntimeError) as exc:
        if window:
            window.close()
        if sys.stderr is not None:
            print(f"simulator error: {exc}", file=sys.stderr)
        if not args.export_video and not args.self_test_report:
            QMessageBox.critical(None, "聊天测试播放器", str(exc))
        return 1
    finally:
        # Destroy widgets/text layouts while QApplication and the font database
        # are still alive; do not rely on frozen-Python local teardown order.
        if window is not None:
            window.close()
            window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
