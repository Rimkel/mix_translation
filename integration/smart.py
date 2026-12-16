"""Owner of one opt-in OCR session on the desktop manager's Qt thread.

The picker and OCR each use a private child process. No screenshots, selected
regions, credentials or identified chat contents go to a file. The five-field
Java lease is separately owned by the manager, including after stop().
"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from threading import Thread
import time
from uuid import uuid4

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Qt
from PySide6.QtWidgets import QMessageBox

from .capture_bridge import CaptureControl, capture_environment, run_bridge
from .service import ROOT, python_for


def _target_alive(target):
    if os.name != "nt":
        return False
    pid = wt.DWORD()
    thread = ct.windll.user32.GetWindowThreadProcessId(wt.HWND(target["hwnd"]), ct.byref(pid))
    return bool(thread and pid.value == target["pid"])


def _selection(raw):
    if len(raw) > 8192:
        raise ValueError("region too large")
    region = json.loads(raw)
    target = region.get("target_window") if isinstance(region, dict) else None
    if (not isinstance(target, dict) or set(target) != {"hwnd", "pid"}
            or any(type(v) is not int or not 0 < v < 2**63 for v in target.values())
            or any(type(region.get(key)) is not int or region[key] < 1 for key in ("width", "height"))):
        raise ValueError("invalid target")
    # FeedWindow checks physical display mapping before capture can start.
    # The capture interpreter also validates all region fields and current DXGI geometry.
    return region


def _run_capture(control, python, service, session, settings):
    args = [ROOT / "capture/run.py", "live", "--managed", "--session-id", session,
            "--fps", "2", "--ocr-mode", "balanced", "--ocr-languages", settings["ocr_languages"]]
    try:
        run_bridge(backend_url=service["url"] + "/events", session_id=session,
                   capture_python=python, capture_args=args, control=control, batch_size=3,
                   self_authors=settings["self_authors"])
    except Exception:
        # Do not send child stderr/HTTP exceptions to desktop logs or Qt.
        control.status = "stopped"
    finally:
        control.close()


class SmartSession(QObject):
    """ensure_service() returns a checked {url, instance_id}, None or a localized error.

    All actions run on the GUI thread. snapshot() copies a published value and
    is safe for control-pipe readers without calling Qt from another thread.
    """

    def __init__(self, ensure_service, settings):
        super().__init__()
        self.ensure_service, self.settings = ensure_service, settings
        self._consented = False
        self._dialog = self._picker = None
        self._selecting = self._invalid = self._hidden = False
        self._region = self._session = self._service = None
        self._window = self._control = None
        self._snapshot = {}
        self._publish("off", "未采集")
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)

    def snapshot(self):
        return self._snapshot.copy()

    def _publish(self, state, message):
        target = self._region["target_window"] if self._region else {}
        hidden = self._hidden or bool(self._window and not self._window.overlay.isVisible())
        if hidden and state == "capturing":
            message += " · 悬浮窗已隐藏"
        self._snapshot = {
            "active": state not in ("off", "failed"), "selecting": self._selecting,
            "paused": state != "capturing", "hidden": hidden, "state": state, "message": message,
            "session_id": self._session, "instance_id": (self._service or {}).get("instance_id"),
            "hwnd": target.get("hwnd"), "pid": target.get("pid"),
            "region": f"{self._region['width']} × {self._region['height']} 像素" if self._region else "",
        }

    def toggle(self):
        if self._snapshot["active"]:
            self.stop()
        elif self._consented:
            self._select()
        else:
            self._selecting = True
            self._publish("consent", "等待确认屏幕采集")
            dialog = self._dialog = QMessageBox()
            dialog.setWindowTitle("开启智能会话")
            dialog.setText("先拍摄当前屏幕快照，用于手动框选公屏。请避开输入框和隐私内容。")
            dialog.setInformativeText(
                "确认选区后才会持续识别该区域。使用 DeepSeek 时，公屏识别文字和主动提交的草稿会发送给模型。"
                "快照仅在本机内存中使用。隐藏悬浮窗仍在采集，请从托盘停止智能会话。")
            accept = dialog.addButton("继续框选", QMessageBox.ButtonRole.AcceptRole)
            cancel = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            dialog.setDefaultButton(cancel)
            dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
            try:
                from integration.branding import app_icon
                from interaction.ime.pime.mix_theme import palette
                cfg = self.settings()
                pal = palette(cfg.get("theme", "ink_jade"), cfg.get("color_mode", "dark"))
                dialog.setWindowIcon(app_icon())
                dialog.setStyleSheet(
                    f"QMessageBox {{background:{pal['canvas']};color:{pal['text']};font-family:'Microsoft YaHei UI';}}"
                    f"QLabel {{color:{pal['text']};background:transparent;}}"
                    f"QPushButton {{padding:7px 16px;border-radius:8px;background:{pal['card']};color:{pal['text']};"
                    f"border:1px solid {pal['border']};font-weight:600;}}"
                    f"QPushButton:hover {{border-color:{pal['accent']};color:{pal['accent']};}}"
                )
            except Exception:
                pass

            def finish(_):
                if self._dialog is dialog:
                    self._dialog = None
                    if dialog.clickedButton() is accept:
                        self._consented = True
                        self._select()
                    else:
                        self.stop()
                dialog.deleteLater()

            dialog.finished.connect(finish)
            dialog.show()

    def reselect(self):
        if self._region and not self._selecting:
            self._select()

    def _select(self):
        try:
            self._python = python_for("capture")
            if not (ROOT / "capture/run.py").is_file():
                raise RuntimeError
        except (OSError, RuntimeError):
            self._fail("未安装屏幕识别组件，请安装后重试。快捷翻译仍可用")
            return
        self._selecting = True
        self._publish("selecting", "正在准备框选聊天区域")
        if self._control:
            self._control.pause(True)
            self._window.hide_pair()
        self._deadline = time.monotonic() + 8
        self._timer.start()

    def _start_picker(self):
        picker = self._picker = QProcess(self)
        env = QProcessEnvironment()
        for name, value in capture_environment().items():
            env.insert(name, value)
        picker.setProcessEnvironment(env)
        picker.setStandardErrorFile(QProcess.nullDevice())
        picker.finished.connect(lambda code, _: self._selected(picker, code))
        picker.errorOccurred.connect(lambda _: self._selected(picker, -1))
        picker.start(str(self._python), ["-I", "-B", "-u", str(ROOT / "capture/run.py"),
                                         "select-region", "--managed"])
        self._publish("selecting", "请框选聊天记录并按回车确认，按 Esc 取消")

    def _selected(self, picker, code):
        if self._picker is not picker:
            return
        self._picker = None
        picker.deleteLater()
        self._selecting = False
        raw = bytes(picker.readAllStandardOutput())
        try:
            if code:
                raise ValueError
            selected = _selection(raw) if raw else None
        except (ValueError, RecursionError):
            self._fail("框选失败，请检查识别组件并完整露出同一聊天窗口后重新框选")
            return
        if selected is None:
            if not self._region:
                self.stop()
                return
            if self._control:
                self._control.pause(False)
                if not self._hidden:
                    self._window.restore_overlay()
            self._deadline = time.monotonic() + 40
            self._tick()
            return
        # Confirmation atomically retires the old feed/worker and every old
        # draft association. Late HTTP completions only have the old ID.
        self._release()
        self._region = selected
        self._session = "smart-" + uuid4().hex
        self._deadline = time.monotonic() + 40
        self._publish("preparing", "正在准备智能会话")
        self._tick()

    def _open(self, service):
        from desktop_interaction.feed_window import FeedWindow
        self._service = dict(service)
        settings = dict(self.settings())
        theme = settings.get("theme", "ink_jade")
        color_mode = settings.get("color_mode", "dark")
        self._active_theme = (theme, color_mode)
        window = self._window = FeedWindow(
            self._session,
            service["url"] + "/translations",
            region=self._region,
            theme=theme,
            color_mode=color_mode,
        )
        window.overlay.setWindowOpacity(settings["opacity"] / 100)
        self._window_error = ""
        window.failed.connect(self._display_failed)
        control = self._control = CaptureControl(self._region)
        window.stopped.connect(control.close)
        window.start()
        if self._hidden:
            window.hide_pair()
        if not control.stop.is_set():
            Thread(target=_run_capture, args=(control, self._python, self._service,
                                             self._session, settings),
                   daemon=True, name="smart-capture").start()
        self._deadline = time.monotonic() + 30

    def _display_failed(self, message):
        self._window_error = message

    def _tick(self):
        if self._selecting:
            if self._dialog or self._picker:
                return
            if self._control and self._control.status != "paused":
                if self._control.stop.is_set() or time.monotonic() >= self._deadline:
                    self._fail("无法暂停采集，已停止智能会话，请重新开启")
                return
            self._start_picker()
            return
        if not self._region or self._invalid:
            return
        if not _target_alive(self._region["target_window"]):
            self._release()
            self._invalid = True
            self._publish("invalid", "目标窗口已失效，采集已停止，请重新框选")
            return
        try:
            service = self.ensure_service()
            if self._service and (not service or service["instance_id"] != self._service["instance_id"]
                                  or service["url"] != self._service["url"]):
                self._fail("翻译服务已重启，采集已停止，请重新开启智能会话")
                return
            if not service:
                if time.monotonic() >= self._deadline:
                    self._fail("翻译服务启动超时，请重试")
                return
            if not self._control:
                self._open(service)
        except (RuntimeError, ValueError) as exc:
            self._fail(str(exc))
            return
        except (ImportError, OSError, KeyError, TypeError):
            self._fail("无法启动智能会话，请检查屏幕识别组件和设置")
            return
        if self._window._closed:
            if self._window_error:
                self._fail(self._window_error)
            else:
                self.stop()
            return
        state = self._control.status
        if (self._control.stop.is_set() or state == "stopped"
                or (state in ("starting", "paused") and time.monotonic() >= self._deadline)):
            self._fail("公屏采集或翻译中断，请检查识别模型和服务后重试")
            return
        cfg = self.settings()
        self._window.overlay.setWindowOpacity(cfg["opacity"] / 100)
        theme_key = (cfg.get("theme", "ink_jade"), cfg.get("color_mode", "dark"))
        if getattr(self, "_active_theme", None) != theme_key:
            self._active_theme = theme_key
            self._window.apply_theme(*theme_key)
        if state == "capturing":
            self._window.capture_notice = ""
            self._publish("capturing", "采集中")
        elif state == "blocked":
            self._window.capture_notice = "选区被遮挡，已暂停"
            self._publish("blocked", "选区被遮挡，已暂停。请露出聊天窗口或重新框选")
        else:
            self._window.capture_notice = "正在启动识别"
            self._publish("starting", "正在启动屏幕识别")

    def toggle_hidden(self):
        if self._window and not self._selecting:
            if self._window.overlay.isVisible():
                self._hidden = True
                self._window.hide_pair()
                self._tick()
            else:
                self.restore()

    def restore(self):
        if self._window and not self._selecting:
            self._hidden = False
            self._window.restore_overlay()
            self._tick()

    def _release(self):
        if self._control:
            self._control.close()
        if self._window:
            self._window.close()
            self._window.overlay.deleteLater()
            self._window.deleteLater()
        self._window = self._control = self._service = self._session = None
        self._invalid = False

    def _fail(self, message):
        self.stop()
        self._publish("failed", message)

    def stop(self):
        self._timer.stop()
        self._selecting = self._hidden = False
        self._region = None
        self._release()
        if self._dialog:
            dialog, self._dialog = self._dialog, None
            dialog.reject()
        if self._picker:
            picker, self._picker = self._picker, None
            picker.finished.connect(picker.deleteLater)
            picker.closeWriteChannel()
            picker.kill()
        self._publish("off", "未采集")

    def close(self):
        self.stop()
