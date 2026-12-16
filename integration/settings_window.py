"""Simplified Chinese Fluent settings center for Mix Translation IME."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from integration.branding import app_icon, render_icon_image
from integration.desktop_settings import defaults, validated
from integration.hotkeys import GLOBAL
from integration.service import ROOT
from integration.startup import save_preferences
from interaction.ime.pime.mix_control import KEYS, LANGUAGES, chord
from interaction.ime.pime.mix_theme import (
    CANDIDATE_COUNTS,
    COLOR_MODES,
    THEMES,
    THEME_DESCRIPTIONS,
    palette,
)

ACTIONS = dict(
    toggle="暂存或取消本句",
    preview="预览译文",
    confirm="确认上屏",
    session="开启或停止智能会话",
    reselect="重新框选",
    hide="隐藏或显示悬浮窗",
)


class Recorder(QLineEdit):
    def __init__(self, name, notice):
        super().__init__()
        self.name, self.notice = name, notice
        self.setReadOnly(True)
        self.setObjectName("keycapRecorder")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAccessibleName(ACTIONS[name])
        self.setPlaceholderText("已禁用（点击录制）" if name in GLOBAL else "点击后按下快捷键")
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
        names = [
            name
            for mask, name in (
                (Qt.ControlModifier, "Ctrl"),
                (Qt.AltModifier, "Alt"),
                (Qt.ShiftModifier, "Shift"),
                (Qt.MetaModifier, "Win"),
            )
            if mods & mask
        ]
        if Qt.Key_F1 <= key <= Qt.Key_F11:
            names.append(f"F{key - Qt.Key_F1 + 1}")
        elif Qt.Key_A <= key <= Qt.Key_Z:
            names.append(chr(key))
        try:
            self.setText(chord("+".join(names)))
            self.notice("")
        except ValueError as exc:
            self.notice(str(exc))


def note(text="", *, role="muted"):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setProperty("role", role)
    return label


def button(title, callback, *, role="secondary"):
    widget = QPushButton(title)
    widget.setProperty("role", role)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.clicked.connect(callback)
    return widget


def _card(title=None, subtitle=None):
    frame = QFrame()
    frame.setObjectName("card")
    box = QVBoxLayout(frame)
    box.setContentsMargins(18, 15, 18, 15)
    box.setSpacing(10)
    if title:
        head = note(title, role="cardTitle")
        box.addWidget(head)
    if subtitle:
        sub = note(subtitle, role="muted")
        box.addWidget(sub)
    return frame, box


def _build_qss(pal: dict) -> str:
    return f"""
        QWidget#settingsRoot {{
            background: {pal['canvas']};
            color: {pal['text']};
            font-family: 'Microsoft YaHei UI';
            font-size: 13px;
        }}
        QFrame#sidebar {{
            background: {pal['sidebar']};
            border-right: 1px solid {pal['border']};
        }}
        QFrame#card {{
            background: {pal['card']};
            border: 1px solid {pal['border']};
            border-radius: 12px;
        }}
        QFrame#statusPill {{
            background: {pal['card']};
            border: 1px solid {pal['border']};
            border-radius: 10px;
        }}
        QFrame#themeTile {{
            background: {pal['input']};
            border: 1px solid {pal['border']};
            border-radius: 10px;
        }}
        QFrame#themeTile[selected="true"] {{
            background: {pal['accent_soft']};
            border: 2px solid {pal['accent']};
        }}
        QLabel {{
            color: {pal['text']};
            background: transparent;
        }}
        QLabel#heading {{
            font-size: 18px;
            font-weight: 700;
            color: {pal['text']};
        }}
        QLabel#pageHeading {{
            font-size: 17px;
            font-weight: 700;
            color: {pal['text']};
        }}
        QLabel[role="cardTitle"] {{
            font-size: 14px;
            font-weight: 600;
            color: {pal['text']};
        }}
        QLabel[role="muted"] {{
            color: {pal['text_secondary']};
            font-size: 12.5px;
        }}
        QLabel[role="feedback"] {{
            color: {pal['accent']};
            font-size: 12.5px;
            font-weight: 600;
        }}
        QPushButton[role="nav"] {{
            text-align: left;
            padding: 10px 14px;
            border: none;
            border-left: 3px solid transparent;
            border-radius: 8px;
            background: transparent;
            color: {pal['text_secondary']};
            font-size: 13.5px;
            font-weight: 500;
        }}
        QPushButton[role="nav"]:hover {{
            background: {pal['card_hover']};
            color: {pal['text']};
        }}
        QPushButton[role="nav"]:checked {{
            background: {pal['accent_soft']};
            border-left: 3px solid {pal['accent']};
            color: {pal['accent']};
            font-weight: 700;
        }}
        QPushButton[role="secondary"] {{
            background: {pal['keycap_bg']};
            color: {pal['text']};
            border: 1px solid {pal['keycap_border']};
            border-radius: 8px;
            padding: 7px 14px;
            font-weight: 500;
        }}
        QPushButton[role="secondary"]:hover {{
            background: {pal['card_hover']};
            border-color: {pal['accent']};
        }}
        QPushButton#save {{
            background: {pal['accent']};
            color: {pal['accent_text']};
            border: none;
            border-radius: 8px;
            padding: 8px 22px;
            font-weight: 700;
        }}
        QPushButton#save:hover {{
            background: {pal['accent_hover']};
        }}
        QLineEdit, QComboBox, QSpinBox {{
            background: {pal['input']};
            color: {pal['text']};
            border: 1px solid {pal['border']};
            border-radius: 8px;
            padding: 6px 10px;
            min-height: 22px;
        }}
        QLineEdit#keycapRecorder {{
            background: {pal['keycap_bg']};
            border: 1px solid {pal['keycap_border']};
            font-family: 'Consolas';
            font-weight: 600;
            letter-spacing: 0.4px;
            min-width: 170px;
        }}
        QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
            border: 2px solid {pal['accent']};
        }}
        QComboBox::drop-down {{
            border: none;
            width: 24px;
        }}
        QComboBox QAbstractItemView {{
            background: {pal['card']};
            color: {pal['text']};
            border: 1px solid {pal['border']};
            selection-background-color: {pal['accent_soft']};
            selection-color: {pal['accent']};
        }}
        QCheckBox, QRadioButton {{
            color: {pal['text']};
            spacing: 8px;
        }}
        QCheckBox::indicator {{
            width: 17px;
            height: 17px;
            border-radius: 5px;
            border: 1px solid {pal['keycap_border']};
            background: {pal['input']};
        }}
        QCheckBox::indicator:checked {{
            background: {pal['accent']};
            border-color: {pal['accent']};
        }}
        QSlider::groove:horizontal {{
            height: 6px;
            border-radius: 3px;
            background: {pal['border']};
        }}
        QSlider::sub-page:horizontal {{
            height: 6px;
            border-radius: 3px;
            background: {pal['accent']};
        }}
        QSlider::handle:horizontal {{
            width: 16px;
            height: 16px;
            margin: -5px 0;
            border-radius: 8px;
            background: {pal['accent']};
            border: 2px solid {pal['card']};
        }}
        QScrollArea {{
            border: none;
            background: transparent;
        }}
        QScrollArea > QWidget > QWidget {{
            background: transparent;
        }}
        QScrollBar:vertical {{
            width: 8px;
            background: transparent;
            margin: 2px 0;
        }}
        QScrollBar::handle:vertical {{
            background: {pal['border']};
            border-radius: 4px;
            min-height: 28px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0;
        }}
    """


class SettingsWindow(QWidget):
    def __init__(self, desktop):
        super().__init__()
        self.desktop = desktop
        self.setObjectName("settingsRoot")
        self.setWindowTitle("Mix 翻译输入法设置")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(760, 560)
        self.resize(820, 610)

        self._theme_code = "ink_jade"
        self._theme_tiles = {}
        self._nav_buttons = []

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- Left Sidebar Navigation ----
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(222)
        side_box = QVBoxLayout(sidebar)
        side_box.setContentsMargins(16, 20, 14, 18)
        side_box.setSpacing(8)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(QPixmap.fromImage(render_icon_image(34)))
        logo.setFixedSize(34, 34)
        brand_row.addWidget(logo)
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        heading = note("Mix 输入法", role="normal")
        heading.setObjectName("heading")
        title_col.addWidget(heading)
        title_col.addWidget(note("Fluent 翻译拼音", role="muted"))
        brand_row.addLayout(title_col)
        brand_row.addStretch()
        side_box.addLayout(brand_row)
        side_box.addSpacing(12)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        nav_items = (
            ("翻译与热键", 0),
            ("输入与外观", 1),
            ("智能会话", 2),
            ("高级与隐私", 3),
        )
        for idx, (label, page_index) in enumerate(nav_items):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("role", "nav")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=page_index: self._pages.setCurrentIndex(i))
            self._nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            side_box.addWidget(btn)
        self._nav_buttons[0].setChecked(True)
        side_box.addStretch()

        # Live status summary pill at bottom of sidebar.
        status_pill = QFrame()
        status_pill.setObjectName("statusPill")
        pill_box = QVBoxLayout(status_pill)
        pill_box.setContentsMargins(12, 10, 12, 10)
        pill_box.setSpacing(4)
        pill_head = QHBoxLayout()
        self._status_dot = QLabel("●")
        self._status_dot.setFixedWidth(14)
        pill_head.addWidget(self._status_dot)
        pill_head.addWidget(note("运行状态", role="cardTitle"))
        pill_head.addStretch()
        pill_box.addLayout(pill_head)
        self.summary = note("快捷翻译 · 英语 · 待机", role="muted")
        pill_box.addWidget(self.summary)
        side_box.addWidget(status_pill)
        root.addWidget(sidebar)

        # ---- Right Content Column ----
        right = QVBoxLayout()
        right.setContentsMargins(24, 20, 24, 18)
        right.setSpacing(14)

        self._pages = QStackedWidget()
        right.addWidget(self._pages, 1)

        def add_scroll_page(title_text):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            container = QWidget()
            col = QVBoxLayout(container)
            col.setContentsMargins(0, 0, 8, 8)
            col.setSpacing(14)
            head = QLabel(title_text)
            head.setObjectName("pageHeading")
            col.addWidget(head)
            scroll.setWidget(container)
            self._pages.addWidget(scroll)
            return col

        # -- Page 0: 翻译与热键 --
        p0 = add_scroll_page("翻译与快捷键")

        lang_card, lang_box = _card("快捷翻译目标语言", "日常输入按暂存键即可单句翻译，也支持暂存中用 /u en、/u ja、/u ko 即时切换。")
        lang_form = QFormLayout()
        lang_form.setHorizontalSpacing(22)
        lang_form.setVerticalSpacing(10)
        lang_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.target = QComboBox()
        for code, name in LANGUAGES.items():
            self.target.addItem(name, code)
        lang_form.addRow("默认快译语言", self.target)
        lang_box.addLayout(lang_form)
        p0.addWidget(lang_card)

        ime_card, ime_box = _card("输入法内快捷键", "点击按键框，按 Ctrl + 功能键（F1–F11）或 Ctrl + Alt + 字母，可加 Shift。")
        ime_form = QFormLayout()
        ime_form.setHorizontalSpacing(22)
        ime_form.setVerticalSpacing(10)
        ime_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.fields = {}
        for name in ("toggle", "preview", "confirm"):
            field = self.fields[name] = Recorder(name, self.notice)
            ime_form.addRow(ACTIONS[name], field)
        ime_box.addLayout(ime_form)
        ime_box.addWidget(note("Esc 取消暂存；确认上屏只写入译文，仍由您自行按回车发送。"))
        p0.addWidget(ime_card)

        glob_card, glob_box = _card("桌面全局快捷键", "按退格键可禁用全局快捷键；管理器退出后全局键不再生效。")
        glob_form = QFormLayout()
        glob_form.setHorizontalSpacing(22)
        glob_form.setVerticalSpacing(10)
        glob_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        for name in ("session", "reselect", "hide"):
            field = self.fields[name] = Recorder(name, self.notice)
            glob_form.addRow(ACTIONS[name], field)
        glob_box.addLayout(glob_form)
        p0.addWidget(glob_card)
        p0.addStretch()

        # -- Page 1: 输入与外观 --
        p1 = add_scroll_page("输入体验与外观主题")

        theme_card, theme_box = _card("视觉主题与色彩模式", "三套完整设计语言覆盖设置中心、翻译预览卡、自绘候选栏与公屏悬浮窗。")
        tiles_row = QHBoxLayout()
        tiles_row.setSpacing(10)
        for code, title in THEMES.items():
            tile = QFrame()
            tile.setObjectName("themeTile")
            tile.setCursor(Qt.CursorShape.PointingHandCursor)
            tbox = QVBoxLayout(tile)
            tbox.setContentsMargins(12, 10, 12, 10)
            tbox.setSpacing(6)
            swatches = QHBoxLayout()
            swatches.setSpacing(5)
            for hex_color in palette(code, "dark")["swatch"]:
                dot = QLabel()
                dot.setFixedSize(14, 14)
                dot.setStyleSheet(f"background:{hex_color};border-radius:7px;border:1px solid rgba(255,255,255,0.22);")
                swatches.addWidget(dot)
            swatches.addStretch()
            tbox.addLayout(swatches)
            tbox.addWidget(note(title.split(" · ")[0], role="cardTitle"))
            tbox.addWidget(note(THEME_DESCRIPTIONS[code], role="muted"))
            tile.mousePressEvent = lambda _e, c=code: self._select_theme(c)
            self._theme_tiles[code] = tile
            tiles_row.addWidget(tile, 1)
        theme_box.addLayout(tiles_row)

        mode_form = QFormLayout()
        mode_form.setHorizontalSpacing(22)
        mode_form.setVerticalSpacing(10)
        self.color_mode = QComboBox()
        for code, name in COLOR_MODES.items():
            self.color_mode.addItem(name, code)
        self.color_mode.currentIndexChanged.connect(lambda _: self._preview_theme())
        mode_form.addRow("深浅模式", self.color_mode)
        theme_box.addLayout(mode_form)
        p1.addWidget(theme_card)

        typing_card, typing_box = _card("横向候选与流畅打字", "普通拼音默认改为横向单行展示，一次看到更多候选词。")
        typing_form = QFormLayout()
        typing_form.setHorizontalSpacing(22)
        typing_form.setVerticalSpacing(10)
        self.candidate_count = QComboBox()
        for count in CANDIDATE_COUNTS:
            suffix = "（推荐）" if count == 7 else ""
            self.candidate_count.addItem(f"横向 {count} 个候选{suffix}", count)
        typing_form.addRow("单页候选数量", self.candidate_count)
        typing_box.addLayout(typing_form)

        self.custom_hud = QCheckBox("开启自绘圆角毛玻璃横向候选窗（特殊全屏窗口自动无缝降级为原生横向框）")
        typing_box.addWidget(self.custom_hud)
        self.user_dict = QCheckBox("开启本地词频记忆（常用词自动靠前，仅保存在本机用户目录，不上传云端）")
        typing_box.addWidget(self.user_dict)
        typing_box.addWidget(note("修改候选数量或词频设置后，点击“保存设置”将在下次打开输入法会话时自动生效。"))
        p1.addWidget(typing_card)
        p1.addStretch()

        # -- Page 2: 智能会话 --
        p2 = add_scroll_page("智能会话与公屏译文")

        cap_card, cap_box = _card("公屏采集控制", "手动框选聊天区域后实时识别并译为简体中文，隐藏悬浮窗时仍保持采集。")
        self.capture = note("未采集", role="cardTitle")
        cap_box.addWidget(self.capture)
        btn_row1 = QHBoxLayout()
        btn_row1.setSpacing(10)
        self.switch = button("开启智能会话", self.toggle, role="secondary")
        btn_row1.addWidget(self.switch, 1)
        btn_row1.addWidget(button("重新框选", self.reselect), 1)
        cap_box.addLayout(btn_row1)
        btn_row2 = QHBoxLayout()
        btn_row2.setSpacing(10)
        btn_row2.addWidget(button("找回悬浮窗", desktop.restore), 1)
        btn_row2.addWidget(button("隐藏或显示", lambda: desktop.action("hide")), 1)
        cap_box.addLayout(btn_row2)
        p2.addWidget(cap_card)

        ocr_card, ocr_box = _card("识别过滤与悬浮窗外观")
        ocr_form = QFormLayout()
        ocr_form.setHorizontalSpacing(22)
        ocr_form.setVerticalSpacing(10)
        ocr_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.names = QLineEdit()
        self.names.setMaxLength(200)
        ocr_form.addRow("本人昵称", self.names)
        self.korean = QCheckBox("额外识别韩语（默认识别中/英/日）")
        ocr_form.addRow("识别语种", self.korean)

        op_row = QHBoxLayout()
        op_row.setSpacing(10)
        self._opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self._opacity_slider.setRange(40, 100)
        self.opacity = QSpinBox()
        self.opacity.setRange(40, 100)
        self.opacity.setSuffix("%")
        self.opacity.setFixedWidth(82)
        self._opacity_slider.valueChanged.connect(self.opacity.setValue)
        self.opacity.valueChanged.connect(self._opacity_slider.setValue)
        op_row.addWidget(self._opacity_slider, 1)
        op_row.addWidget(self.opacity)
        ocr_form.addRow("悬浮窗不透明度", op_row)
        ocr_box.addLayout(ocr_form)
        ocr_box.addWidget(note("多个昵称用逗号分隔，始终过滤“我”。保存后重新框选可应用新昵称和识别语言。"))
        p2.addWidget(ocr_card)
        p2.addStretch()

        # -- Page 3: 高级与隐私 --
        p3 = add_scroll_page("高级设置与隐私说明")

        sys_card, sys_box = _card("启动与服务诊断")
        self.login = QCheckBox("登录 Windows 时自动启动桌面管理器（不会自动开始抓屏）")
        sys_box.addWidget(self.login)
        self.diagnostics = note("", role="muted")
        sys_box.addWidget(self.diagnostics)
        p3.addWidget(sys_card)

        priv_card, priv_box = _card("隐私与安全承诺")
        priv_box.addWidget(note("• 请在 Windows 用户环境变量中配置 DEEPSEEK_API_KEY，密钥绝不写入配置文件或日志。"))
        priv_box.addWidget(note("• 仅在您主动按预览键时，才将当前暂存草稿发送给 DeepSeek；普通拼音完全在本地处理。"))
        priv_box.addWidget(note("• 桌面版默认不将截图原图与聊天正文写入诊断文件，偏好与本地词频仅保存在本机。"))
        p3.addWidget(priv_card)
        p3.addStretch()

        # ---- Bottom Action Bar ----
        self.feedback = note(" ", role="feedback")
        right.addWidget(self.feedback)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addWidget(button("恢复默认", lambda: self.load(defaults())))
        actions.addStretch()
        actions.addWidget(button("取消", self.close))
        save = button("保存设置", self.save, role="primary")
        save.setObjectName("save")
        actions.addWidget(save)
        right.addLayout(actions)
        root.addLayout(right, 1)

        self.reload()

    def _select_theme(self, code):
        if code in THEMES:
            self._theme_code = code
            self._preview_theme()

    def _preview_theme(self):
        mode = self.color_mode.currentData() or "dark"
        self.apply_theme(self._theme_code, mode)

    def apply_theme(self, theme="ink_jade", color_mode="dark"):
        pal = palette(theme, color_mode)
        self.setStyleSheet(_build_qss(pal))
        for code, tile in self._theme_tiles.items():
            tile.setProperty("selected", "true" if code == pal["name"] else "false")
            tile.style().unpolish(tile)
            tile.style().polish(tile)
        self._status_dot.setStyleSheet(f"color:{pal['accent']};font-size:12px;")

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
        self._theme_code = data.get("theme", "ink_jade")
        self.color_mode.setCurrentIndex(max(0, self.color_mode.findData(data.get("color_mode", "dark"))))
        self.candidate_count.setCurrentIndex(
            max(0, self.candidate_count.findData(data.get("candidate_count", 7)))
        )
        self.custom_hud.setChecked(bool(data.get("custom_hud", True)))
        self.user_dict.setChecked(bool(data.get("user_dict", True)))
        self.apply_theme(self._theme_code, data.get("color_mode", "dark"))
        self.notice("点击保存设置后生效")

    def reload(self):
        self.load(self.desktop.settings.data)
        self.refresh(self.desktop.status())
        self.notice(self.desktop.warning)

    def refresh(self, state):
        smart = state["smart"]
        mode = "智能回复（仅限选区窗口）" if smart.get("state") == "capturing" else "快捷翻译"
        self.summary.setText(f'{mode} · {LANGUAGES[state["target"]]} · {state["message"]}')
        pal = palette(self._theme_code, self.color_mode.currentData() or "dark")
        dot_color = (
            pal["success"] if smart.get("state") == "capturing"
            else pal["smart"] if smart.get("paused") and smart.get("active")
            else pal["danger"] if state.get("state") == "failed"
            else pal["accent"]
        )
        self._status_dot.setStyleSheet(f"color:{dot_color};font-size:12px;")
        self.switch.setText("停止智能会话" if smart.get("active") else "开启智能会话")
        self.capture.setText((smart.get("message", "未采集") + "  " + smart.get("region", "")).strip())
        elapsed = state.get("started_ms")
        self.diagnostics.setText(
            "本机服务：" + state["message"]
            + (f"\n上次启动耗时：{elapsed} 毫秒" if elapsed is not None else "")
            + "\n翻译模型：DeepSeek（首次预览时连接）\n公屏状态：" + smart.get("message", "未采集")
        )

    def notice(self, text):
        self.feedback.setText(text or " ")

    def save(self):
        try:
            data = validated(
                dict(
                    defaults(),
                    target=self.target.currentData(),
                    login=self.login.isChecked(),
                    self_authors=self.names.text(),
                    hotkeys={name: field.text() for name, field in self.fields.items()},
                    ocr_languages="base,ko" if self.korean.isChecked() else "base",
                    opacity=self.opacity.value(),
                    theme=self._theme_code,
                    color_mode=self.color_mode.currentData() or "dark",
                    candidate_count=self.candidate_count.currentData() or 7,
                    custom_hud=self.custom_hud.isChecked(),
                    user_dict=self.user_dict.isChecked(),
                )
            )
            self.desktop.keys.change(
                data["hotkeys"],
                lambda: save_preferences(ROOT, self.desktop.settings, data),
            )
        except ValueError as exc:
            self.notice(str(exc))
        except OSError:
            self.notice("保存失败，请检查用户目录权限。原设置仍然有效。")
        else:
            self.desktop.warning = ""
            if hasattr(self.desktop, "apply_theme"):
                self.desktop.apply_theme(data["theme"], data["color_mode"])
            self.reload()
            self.notice("已保存。主题与新快捷键立即生效，候选数改动将在下次会话应用。")
