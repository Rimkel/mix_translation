"""Qt runs in the 64-bit manager, never in PIME."""
from time import monotonic

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from integration.branding import app_icon
from integration.hotkeys import Shortcuts
from interaction.ime.pime.mix_control import LANGUAGES
from interaction.ime.pime.mix_theme import palette


def _menu_qss(theme: str, color_mode: str) -> str:
    pal = palette(theme, color_mode)
    return f"""
        QMenu {{
            background: {pal['card']};
            color: {pal['text']};
            border: 1px solid {pal['border']};
            border-radius: 10px;
            padding: 6px;
            font-family: 'Microsoft YaHei UI';
            font-size: 13px;
        }}
        QMenu::item {{
            padding: 7px 22px 7px 14px;
            border-radius: 6px;
        }}
        QMenu::item:selected {{
            background: {pal['accent_soft']};
            color: {pal['accent']};
        }}
        QMenu::item:disabled {{
            color: {pal['text_muted']};
        }}
        QMenu::separator {{
            height: 1px;
            background: {pal['border']};
            margin: 5px 8px;
        }}
    """


class Desktop:
    def __init__(self, app, channel, engine, settings, test=False):
        self.app, self.channel, self.engine = app, channel, engine
        self.settings, self.test = settings, test
        self.smart = self.window = None
        self.warning = settings.warning
        self._tray_status = None
        self._icons = {
            None: app_icon(status=None),
            "capturing": app_icon(status="capturing"),
            "paused": app_icon(status="paused"),
            "error": app_icon(status="error"),
        }
        app.setWindowIcon(self._icons[None])
        self.tray = QSystemTrayIcon(self._icons[None], app)
        self.menu = QMenu()
        self.title = self.menu.addAction("Mix 翻译输入法")
        self.title.setEnabled(False)
        self.menu.addAction("打开设置", self.show_settings)
        self.menu.addSeparator()
        self.session_action = self.menu.addAction("开启智能会话", lambda: self.action("session"))
        self.reselect = self.menu.addAction("重新框选", lambda: self.action("reselect"))
        self.hide = self.menu.addAction("隐藏悬浮窗", lambda: self.action("hide"))
        self.menu.addAction("找回悬浮窗", self.restore)
        self.menu.addSeparator()
        self.menu.addAction("退出管理器", app.quit)
        self.apply_theme(settings.data.get("theme", "ink_jade"), settings.data.get("color_mode", "dark"))
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.activated)
        self.keys = Shortcuts(self.action)
        if not test:
            app.installNativeEventFilter(self.keys)
            try:
                self.keys.change(settings.data["hotkeys"])
            except ValueError as exc:
                self.warning = str(exc) + "。全局键暂未启用，可从托盘操作"
            self.tray.show()
            if self.warning:
                self.tray.showMessage("Mix 翻译输入法", self.warning)
        self.next_refresh = 0
        self.previous = None
        self.timer = QTimer(app)
        self.timer.timeout.connect(self.tick)
        self.timer.start(40)
        self.tick()

    def apply_theme(self, theme="ink_jade", color_mode="dark"):
        self.menu.setStyleSheet(_menu_qss(theme, color_mode))

    def activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_settings()

    def action(self, name):
        if self.smart is None and name == "session":
            from integration.smart import SmartSession
            self.smart = SmartSession(self.engine.ensure_service, lambda: self.settings.data)
        if self.smart:
            if name == "session":
                self.smart.toggle()
            elif name == "hide":
                self.smart.toggle_hidden()
            elif name == "reselect":
                self.smart.reselect()

    def restore(self):
        if self.smart:
            self.smart.restore()

    def show_settings(self):
        if self.window is None:
            from integration.settings_window import SettingsWindow
            self.window = SettingsWindow(self)
        self.window.reload()
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def status(self):
        data = self.settings.data
        return dict(
            self.engine.status(),
            target=data["target"],
            hotkeys=data["hotkeys"],
            theme=data.get("theme", "ink_jade"),
            color_mode=data.get("color_mode", "dark"),
            candidate_count=data.get("candidate_count", 7),
            custom_hud=data.get("custom_hud", True),
            user_dict=data.get("user_dict", True),
            smart=self.smart.snapshot() if self.smart else {},
        )

    def dispatch(self, row):
        action = row["action"]
        if action == "prepare":
            self.engine.prepare()
        elif action == "settings":
            QTimer.singleShot(0, self.show_settings)
        elif action == "language":
            self.settings.save(dict(self.settings.data, target=row["target"]))
            if self.window:
                self.window.set_target(row["target"])
        elif action == "exit":
            QTimer.singleShot(120, self.app.quit)

    def tick(self):
        self.channel.process(self.dispatch, self.status)
        state = self.status()
        self.channel.publish(state)
        smart = state["smart"]
        active = bool(smart.get("active"))
        if active:
            self.engine.keep_alive()
        if monotonic() < self.next_refresh:
            return
        self.next_refresh = monotonic() + .25
        target = LANGUAGES[state["target"]]
        label = smart.get("message") or "公屏未开启"
        status = f'快译 · {target}　{state["message"]}\n{label}'
        smart_state = smart.get("state")
        if smart_state != self.previous and smart_state in ("failed", "invalid"):
            self.tray.showMessage("智能会话", label)
        self.previous = smart_state
        tray_badge = (
            "capturing" if smart_state == "capturing"
            else "error" if smart_state in ("failed", "invalid") or state.get("state") == "failed"
            else "paused" if active
            else None
        )
        if tray_badge != self._tray_status:
            self._tray_status = tray_badge
            self.tray.setIcon(self._icons[tray_badge])
        self.title.setText(label)
        self.tray.setToolTip("Mix 翻译输入法\n" + status)
        self.session_action.setText("停止智能会话" if active else "开启智能会话")
        self.reselect.setEnabled(active)
        self.hide.setEnabled(active)
        self.hide.setText("显示悬浮窗" if smart.get("hidden") else "隐藏悬浮窗")
        if self.window and self.window.isVisible():
            self.window.refresh(state)

    def close(self):
        self.timer.stop()
        if self.smart:
            self.smart.close()
        self.keys.close()
        self.app.removeNativeEventFilter(self.keys)
        self.tray.hide()


def run(channel, engine, settings, args):
    app = QApplication([])
    app.setApplicationName("Mix 翻译输入法")
    app.setQuitOnLastWindowClosed(False)
    desktop = Desktop(app, channel, engine, settings, args.test_mock)
    try:
        if args.settings:
            desktop.show_settings()
        return app.exec()
    finally:
        desktop.close()
