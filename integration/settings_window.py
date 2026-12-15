"""Simplified Chinese manager window. Recording is local to the focused field."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from integration.desktop_settings import defaults, validated
from integration.hotkeys import GLOBAL
from integration.service import ROOT
from integration.startup import save_preferences
from interaction.ime.pime.mix_control import KEYS, LANGUAGES, chord

ACTIONS = dict(toggle="暂存或取消本句", preview="预览译文", confirm="确认上屏",
               session="开启或停止智能会话", reselect="重新框选", hide="隐藏或显示悬浮窗")


class Recorder(QLineEdit):
    def __init__(self, name, notice):
        super().__init__()
        self.name, self.notice = name, notice
        self.setReadOnly(True)
        self.setAccessibleName(ACTIONS[name])
        self.setPlaceholderText("已禁用" if name in GLOBAL else "按下快捷键")
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)

    def keyPressEvent(self, event):
        key = event.key()
        if event.isAutoRepeat() or key in (Qt.Key_Control, Qt.Key_Alt, Qt.Key_Shift, Qt.Key_Meta):
            return
        if key in (Qt.Key_Delete, Qt.Key_Backspace) and self.name in GLOBAL:
            self.clear()
            return
        if key == Qt.Key_Escape:
            self.clearFocus()
            return
        mods = event.modifiers()
        names = [name for mask, name in ((Qt.ControlModifier, "Ctrl"), (Qt.AltModifier, "Alt"),
                 (Qt.ShiftModifier, "Shift"), (Qt.MetaModifier, "Win")) if mods & mask]
        if Qt.Key_F1 <= key <= Qt.Key_F11:
            names.append(f"F{key - Qt.Key_F1 + 1}")
        elif Qt.Key_A <= key <= Qt.Key_Z:
            names.append(chr(key))
        try:
            self.setText(chord("+".join(names)))
            self.notice("")
        except ValueError as exc:
            self.notice(str(exc))


def note(text=""):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def button(title, callback):
    widget = QPushButton(title)
    widget.clicked.connect(callback)
    return widget


class SettingsWindow(QWidget):
    def __init__(self, desktop):
        super().__init__()
        self.desktop = desktop
        self.setWindowTitle("Mix 翻译输入法设置")
        self.setMinimumWidth(510)
        self.setStyleSheet("""
            QWidget {font-family:'Microsoft YaHei UI';font-size:14px;}
            QLabel#heading {font-size:20px;font-weight:600;}
            QTabWidget::pane {border:1px solid #8999a8;}
            QTabBar::tab {padding:9px 17px;}
            QLineEdit,QComboBox,QSpinBox {padding:4px;min-width:154px;}
            QLineEdit:focus {border:2px solid #187f70;}
            QPushButton {padding:6px 15px;}
            QPushButton#save {background:#126b61;color:white;border-radius:4px;padding:8px 22px;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        heading = note("Mix 翻译输入法")
        heading.setObjectName("heading")
        layout.addWidget(heading)
        self.summary = note()
        layout.addWidget(self.summary)
        tabs = QTabWidget()
        layout.addWidget(tabs)

        def page(title):
            body = QWidget()
            tabs.addTab(body, title)
            form = QFormLayout(body)
            form.setContentsMargins(18, 16, 18, 16)
            form.setVerticalSpacing(9)
            form.setHorizontalSpacing(26)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            return form

        main = page("翻译与快捷键")
        self.target = QComboBox()
        for code, name in LANGUAGES.items():
            self.target.addItem(name, code)
        main.addRow("默认快译语言", self.target)
        main.addRow(note("点击按键框，再按 Ctrl 加功能键或 Ctrl + Alt 加字母。可加 Shift。"))
        self.fields = {}
        for name in KEYS:
            if name == "session":
                main.addRow(note("全局快捷键　按退格键可禁用，管理器退出后失效。"))
            field = self.fields[name] = Recorder(name, self.notice)
            main.addRow(ACTIONS[name], field)
        main.addRow(note("Esc 取消暂存。确认只写入译文，仍需自己按回车发送。"))

        feed = page("智能会话")
        self.capture = note()
        feed.addRow(self.capture)
        self.switch = button("开启智能会话", self.toggle)
        feed.addRow(self.switch, button("重新框选", self.reselect))
        feed.addRow(button("找回悬浮窗", desktop.restore), button("隐藏或显示", lambda: desktop.action("hide")))
        self.names = QLineEdit()
        self.names.setMaxLength(200)
        feed.addRow("本人昵称", self.names)
        self.korean = QCheckBox("额外识别韩语")
        feed.addRow("中英日识别", self.korean)
        self.opacity = QSpinBox()
        self.opacity.setRange(40, 100)
        self.opacity.setSuffix("%")
        feed.addRow("悬浮窗不透明度", self.opacity)
        feed.addRow(note("多个昵称用逗号分隔，始终过滤“我”。保存后重新框选可应用新昵称和识别语言。公屏统一译为简体中文。"))
        feed.addRow(note("隐藏悬浮窗仍会采集。停止会话后不再抓取屏幕，重启不会自动恢复采集。"))

        advanced = page("高级与隐私")
        self.login = QCheckBox("登录 Windows 时启动桌面管理器")
        advanced.addRow(self.login)
        self.diagnostics = note()
        advanced.addRow(self.diagnostics)
        advanced.addRow(note("请在 Windows 用户环境变量中配置 DEEPSEEK_API_KEY。若连接失败，请检查网络和密钥后重新预览。"))
        advanced.addRow(note("按预览键才会把本句已选词的草稿提交给 DeepSeek。普通拼音不提交。开启智能会话并确认选区后，识别出的文字也会交给 DeepSeek。"))
        advanced.addRow(note("桌面版不将原图和会话正文写入诊断文件。偏好仅保存在本机。管理器退出后，仍可使用普通拼音。"))
        self.feedback = note()
        layout.addWidget(self.feedback)
        actions = QHBoxLayout()
        actions.addWidget(button("恢复默认", lambda: self.load(defaults())))
        actions.addStretch()
        actions.addWidget(button("取消", self.close))
        save = button("保存设置", self.save)
        save.setObjectName("save")
        actions.addWidget(save)
        layout.addLayout(actions)
        self.reload()

    def toggle(self):
        if not self.desktop.status()["smart"].get("active"):
            self.hide()
        self.desktop.action("session")

    def reselect(self):
        if self.desktop.status()["smart"].get("active"):
            self.hide()
            self.desktop.action("reselect")
        else:
            self.notice("请先开启智能会话")

    def set_target(self, code):
        self.target.setCurrentIndex(self.target.findData(code))

    def load(self, data):
        self.set_target(data["target"])
        for name, field in self.fields.items():
            field.setText(data["hotkeys"][name])
        self.names.setText(data["self_authors"])
        self.login.setChecked(data["login"])
        self.korean.setChecked(data["ocr_languages"] == "base,ko")
        self.opacity.setValue(data["opacity"])
        self.notice("点击保存设置后生效")

    def reload(self):
        self.load(self.desktop.settings.data)
        self.refresh(self.desktop.status())
        self.notice(self.desktop.warning)

    def refresh(self, state):
        smart = state["smart"]
        mode = "智能回复（仅限选区窗口）" if smart.get("state") == "capturing" else "快捷翻译"
        self.summary.setText(f'{mode}　·　快译目标 {LANGUAGES[state["target"]]}　·　{state["message"]}')
        self.switch.setText("停止智能会话" if smart.get("active") else "开启智能会话")
        self.capture.setText(smart.get("message", "未采集") + "　" + smart.get("region", ""))
        elapsed = state.get("started_ms")
        self.diagnostics.setText("本机服务　" + state["message"] +
            (f"\n上次启动耗时　{elapsed} 毫秒" if elapsed is not None else "") +
            "\n模型　DeepSeek（首次预览时连接）\n公屏　" + smart.get("message", "未采集"))

    def notice(self, text):
        self.feedback.setText(text or " ")

    def save(self):
        try:
            data = validated(dict(defaults(), target=self.target.currentData(),
                login=self.login.isChecked(), self_authors=self.names.text(),
                hotkeys={name: field.text() for name, field in self.fields.items()},
                ocr_languages="base,ko" if self.korean.isChecked() else "base",
                opacity=self.opacity.value()))
            self.desktop.keys.change(data["hotkeys"], lambda: save_preferences(ROOT, self.desktop.settings, data))
        except ValueError as exc:
            self.notice(str(exc))
        except OSError:
            self.notice("保存失败，请检查用户目录权限。原设置仍然有效。")
        else:
            self.desktop.warning = ""
            self.reload()
            self.notice("已保存。新的输入法快捷键从下一组按键生效。")
