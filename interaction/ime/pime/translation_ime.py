"""PIME/E3 service. In translation mode only a confirmed preview reaches TSF.

Install this package beside PIME's input_methods.rime. Keep all preedit and
segments out of TSF document text in translation mode, even on focus loss.
"""
import os
from unicodedata import category

from input_methods.rime.rime_ime import RimeTextService, rime
from input_methods.rime.rime_keyevent import translateKeyCode, translateModifiers
from keycodes import (VK_BACK, VK_CONTROL, VK_ESCAPE,
                      VK_LWIN, VK_MENU, VK_RETURN, VK_RWIN, VK_SHIFT)

from .ime_draft import DraftBuffer


_NATIVE = dict(toggle="Ctrl+F7", preview="Ctrl+F8", confirm="Ctrl+F10")
_PORTABLE = dict(toggle="Ctrl+Alt+F7", preview="Ctrl+Alt+F8", confirm="Ctrl+Alt+F10")
_MODIFIERS = (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN, *range(0xA0, 0xA6))
_PLUGIN = os.path.dirname(os.path.abspath(__file__))
_MODE_BUTTONS = ("windows-mode-icon", "switch-lang")
_MODE_ICONS = {
    f"{lang}_{shape}_caps{caps}.ico"
    for lang in ("chi", "eng") for shape in ("half", "full") for caps in ("on", "off")
}


def _mode_icon(path):
    name = os.path.basename(path).lower().removeprefix("mode_")
    if name in ("eng.ico", "chi.ico"):
        name = name[:3] + "_half_capsoff.ico"
    if name not in _MODE_ICONS:
        name = "chi_half_capsoff.ico"
    return os.path.join(_PLUGIN, "mode_" + name)


def _chord(event):
    """Match the exact physical gesture, not a subset of its modifiers."""
    if not event.isKeyDown(VK_CONTROL) or event.isKeyDown(VK_LWIN) or event.isKeyDown(VK_RWIN):
        return None
    vk = event.keyCode
    if 65 <= vk <= 90:
        name = chr(vk)
    elif 112 <= vk <= 122:
        name = f"F{vk - 111}"
    else:
        return None
    return "Ctrl+" + ("Alt+" if event.isKeyDown(VK_MENU) else "") + (
        "Shift+" if event.isKeyDown(VK_SHIFT) else "") + name


class TranslationTextService(RimeTextService):
    # Isolated RPC probes can override this on their own test instance/class.
    # No TSF packet, environment setting or launcher option can enable it.
    _offline_fixture = False

    def __init__(self, client):
        super().__init__(client)
        self.native = bool(getattr(client, "guid", None))
        self._first_activation = True
        self.draft = DraftBuffer()
        self.translation_mode = False
        self.spelling = ""
        self._target = None
        self._down = set()
        self._rime_keys = set()
        self._session = None
        self._language = None
        self._smart = None
        self._mode_hint = ""
        self._selection = ()
        self._chosen = -1
        self._pending = None
        self._command_text = ""
        self._notice = None
        self._keys = _NATIVE if self.native else _PORTABLE
        self._ascii_state = None

    def handleRequest(self, msg):
        reply = super().handleRequest(msg)
        self._theme_buttons(reply)
        return reply

    @staticmethod
    def _theme_buttons(reply):
        # PIME caches HICONs by absolute path. Keep Rime's state selection and
        # click commands, but give the mode button its own Mix resource paths.
        current = {}
        for button in reply.get("changeButton", ()):
            if button["id"] in _MODE_BUTTONS and button.get("icon"):
                button["icon"] = current[button["id"]] = _mode_icon(button["icon"])
        if not current and not reply.get("addButton"):
            return
        # Apply the final state even to the first enable or placeholder add.
        # An add without a matching change must never expose a stock Rime icon.
        for button in reply.get("changeButton", ()):
            if button.get("enable") and button["id"] in current:
                button["icon"] = current[button["id"]]
        for button in reply.get("addButton", ()):
            if button["id"] in _MODE_BUTTONS:
                button["icon"] = current.get(button["id"]) or _mode_icon(button.get("icon") or "")
                button["tooltip"] = "切换中英文"
                if "text" in button:
                    button["text"] = "切换中英文"

    def _ui_settings(self):
        if self.native and not self._offline_fixture:
            try:
                from .mix_control import snapshot
                row = snapshot()
                return (
                    row.get("theme", "ink_jade"),
                    row.get("color_mode", "dark"),
                    row.get("candidate_count", 7),
                    bool(row.get("custom_hud", True)),
                )
            except Exception:
                pass
        return "ink_jade", "dark", 7, False

    def _hide_hud(self, *, keep_flash=False):
        if self.native and not self._offline_fixture and self._target is not None:
            try:
                from .candidate_window import get_hud
                get_hud().hide(keep_flash=keep_flash, editor=self._target)
            except Exception:
                pass

    def _rime_page_flags(self):
        if not self.session_id:
            return False, False
        try:
            from input_methods.rime.librime import RimeContext
            ctx = RimeContext()
            if rime.get_context(self.session_id, ctx):
                try:
                    return ctx.menu.page_no > 0, not bool(ctx.menu.is_last_page)
                finally:
                    rime.free_context(ctx)
        except Exception:
            pass
        return False, False

    def _render_custom_hud(self, *, badge, badge_kind, draft_text=""):
        theme, color_mode, _, custom_hud = self._ui_settings()
        if (not custom_hud or not self.native or self._offline_fixture or self._target is None
                or getattr(self.client, "isUiLess", False) or getattr(self.client, "isConsole", False)):
            return False
        try:
            from .candidate_window import get_hud
            hud = get_hud()
            has_prev, has_next = self._rime_page_flags()
            preedit = self.spelling or self.compositionString
            if preedit.isascii() and preedit.replace(" ", "").isalpha():
                preedit = preedit.replace(" ", "'")
            shown = hud.show_candidates(
                editor=self._target,
                candidates=list(self.candidateList),
                cursor=getattr(self, "candidateCursor", 0),
                preedit=preedit,
                badge=badge,
                badge_kind=badge_kind,
                draft_text=draft_text,
                has_prev=has_prev,
                has_next=has_next,
                theme=theme,
                color_mode=color_mode,
            )
            if shown:
                self.currentReply["showCandidates"] = False
                # Even an empty list makes PIME construct a native candidate
                # window. Hide the previous list without requesting another.
                self.currentReply.pop("candidateList", None)
                self.currentReply.pop("candidateCursor", None)
                return True
        except Exception:
            pass
        return False

    def _sync_ordinary_hud(self):
        if self.showCandidates and self.candidateList:
            if not self._render_custom_hud(badge="中 · Mix", badge_kind="accent"):
                self._hide_hud()
        else:
            self._hide_hud(keep_flash=True)

    def createSession(self):
        had_session = bool(self.session_id)
        super().createSession()
        if self.session_id and not had_session:
            _, _, count, _ = self._ui_settings()
            if hasattr(self, "customizeUI"):
                self.customizeUI(
                    candFontSize=13,
                    candFontName="Microsoft YaHei UI",
                    candPerRow=count,
                    candUseCursor=True,
                )
            rime.set_option(self.session_id, b"_horizontal", True)

    def _action(self, event, *, refresh=False):
        chord = _chord(event)
        if not chord:
            return None
        if refresh and not self.translation_mode and not self._down:
            # Pin the mapping from the filter through dispatch, repeats,
            # preview and confirmation. Never reinterpret an in-flight chord.
            if self.native and not self._offline_fixture:
                from .mix_control import snapshot
                configured = snapshot().get("hotkeys", _NATIVE)
                self._keys = {name: configured[name] for name in _NATIVE}
            else:
                self._keys = _NATIVE if self.native else _PORTABLE
        return next((name for name, key in self._keys.items() if key == chord), None)

    def _invalidate(self):
        self._selection = ()
        self._chosen = -1
        if self._notice is not None:
            self._notice.set()
            self._notice = None
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None
        self.draft.invalidate()

    def current_target(self):
        """The portable test host overrides this with its own stricter binding."""
        from .focus import current_target
        return current_target() if self.native else None

    def _reset(self):
        private = self.native and self.translation_mode
        self._hide_hud()
        self._invalidate()
        self._session = None
        self._language = None
        self._smart = None
        self._mode_hint = ""
        self._command_text = ""
        self.draft.clear()
        self._target = None
        self.translation_mode = False
        self.spelling = ""
        self._rime_keys.clear()
        self._down.clear()
        if self.session_id:
            super().destroySession()
        if private:
            self.hideMessage()
            # PIME treats an explicit empty compositionString as a write of
            # length zero over the TSF range, including a pre-existing selection.
            # Dismiss our UI only. The host owns this untouched range.
            self.currentReply.update(showCandidates=False, candidateList=[])
            self.currentReply.pop("compositionString", None)
            self.currentReply.pop("compositionCursor", None)
            self.candidateList = []
        self.lastKeyDownCode = self.lastKeyUpCode = None

    def onActivate(self):
        super().onActivate()
        if (self.native and not self._offline_fixture and self._ui_settings()[-1]
                and not getattr(self.client, "isUiLess", False)
                and not getattr(self.client, "isConsole", False)):
            try:
                from .candidate_window import get_hud
                get_hud().prepare()
            except Exception:
                pass  # The native renderer remains available.
        # A fresh TSF client can inherit a closed keyboard at logon. Request
        # opening once per connection and wait for Windows to acknowledge it.
        # Neither reactivation nor a later Ctrl+Space should undo a user choice.
        if self._first_activation:
            self._first_activation = False
            if (self.native and self.client.isWindows8Above and not self.keyboardOpen
                    and not getattr(self.client, "isConsole", False)
                    and not getattr(self.client, "isUiLess", False)):
                self.setKeyboardOpen(True)

    def onDeactivate(self):
        self._reset()
        super().onDeactivate()

    def destroySession(self):
        if self.session_id:
            super().destroySession()

    def onKeyboardStatusChanged(self, opened):
        if not opened:
            self._reset()
        self.keyboardOpen = opened
        super().onKeyboardStatusChanged(opened)
        if opened and self.native and self.session_id:
            # Rime recreates the session but only re-enables the old icon.
            self.updateLangStatus()

    def onCompositionTerminated(self, forced):
        # PIME ends its temporary UI positioning range on every message.
        if forced:
            self._reset()
        super().onCompositionTerminated(forced)

    def onCommand(self, commandId, commandType):
        if self.translation_mode:
            self._reset()
        if not self.session_id:
            self.createSession()
        super().onCommand(commandId, commandType)

    def _can_translate(self):
        return bool(self._target) and (
            not self.native or (
                getattr(self._target, "allow_translation", False)
                and not getattr(self.client, "isUiLess", False)
                and not getattr(self.client, "isConsole", False)))

    def _bound(self, *, new_key=None):
        identity = self.current_target() if self.isActivated and self.keyboardOpen else None
        if self._target is not None and self._target != identity:
            # A fresh syllable may start after a focus change. A candidate
            # selection, preview or in-flight edit must never follow it.
            rebind = new_key is not None and (
                (not self.translation_mode and not self._composing())
                or (97 <= new_key.charCode <= 122 and not any(
                    new_key.isKeyDown(k) for k in (VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN))))
            self._reset()
            if not rebind:
                return False
        if not identity:
            return False
        self._target = identity
        if self.translation_mode and not self._can_translate():
            self._reset()
            return False
        return True

    def processKey(self, keyEvent, isUp=False):
        # Upstream logs every key. Keep keystrokes local and off PIME's RPC stream.
        self.createSession()
        mode_key = keyEvent.keyCode in (VK_SHIFT, 0xA0, 0xA1, 0x14)
        if mode_key and not isUp and self.native and not self._offline_fixture and self.session_id:
            self._ascii_state = bool(rime.get_option(self.session_id, b"ascii_mode"))
        handled = bool(rime.process_key(self.session_id, translateKeyCode(keyEvent),
                                         translateModifiers(keyEvent, isUp)))
        if self.native and isUp and mode_key:
            self.updateLangStatus()
            if not self._offline_fixture and not self.translation_mode and self.session_id:
                try:
                    is_ascii = bool(rime.get_option(self.session_id, b"ascii_mode"))
                    if self._ascii_state is not None and is_ascii != self._ascii_state:
                        theme, color_mode, _, custom_hud = self._ui_settings()
                        if custom_hud:
                            from .candidate_window import get_hud
                            get_hud().flash_mode("EN" if is_ascii else "中", self._target,
                                                 theme=theme, color_mode=color_mode)
                    self._ascii_state = is_ascii
                except Exception:
                    pass
        return handled

    def setCompositionString(self, text):
        self.spelling = text
        if self.native and self.translation_mode:
            return
        super().setCompositionString("" if self.translation_mode else text)

    def setCompositionCursor(self, position):
        if self.native and self.translation_mode:
            return
        super().setCompositionCursor(0 if self.translation_mode else position)

    def setCommitString(self, text):
        # The upstream onKey() calls this for every Rime-selected segment.
        if self.translation_mode:
            self._invalidate()
            try:
                self.draft.append(text)
            except ValueError:
                self.showMessage("仅接受单行文字，请重新选词")
        elif text and not any(category(ch) in ("Cc", "Cs", "Zl", "Zp") for ch in text):
            super().setCommitString(text)

    def _composing(self):
        return bool(self.spelling or self.showCandidates or
                    (self.session_id and rime.get_input(self.session_id)))

    def showMessage(self, message, duration=3):
        if self.native and self.translation_mode:
            self.currentReply["showCandidates"] = False
            if self._target and not self._offline_fixture and not self.showCandidates:
                try:
                    from .candidate_window import get_hud
                    theme, mode, _, enabled = self._ui_settings()
                    if enabled and get_hud().notice(message, self._target, duration,
                                                    theme=theme, color_mode=mode):
                        self.hideMessage()
                        return
                except Exception:
                    pass
        super().showMessage(message, duration)

    def _preview(self):
        if self.native and self.showCandidates:
            if self.candidateList:
                if self._smart:
                    badge, kind = "智能回复 · 自动判断", "smart"
                elif self._language:
                    from .java_preview import target_label
                    badge, kind = target_label({"language": self._language}, quick=True), "quick"
                else:
                    badge, kind = "翻译暂存", "quick"
                if self._render_custom_hud(badge=badge, badge_kind=kind, draft_text=self.draft.text):
                    self.hideMessage()
                    return
            self._hide_hud()
            # PIME creates a temporary range for showMessage and releases
            # it after positioning the candidate list. Hide the helper in
            # the same reply. A persistent composition can capture selected
            # editor text and cause a later keystroke to replace that text.
            super().showMessage("", 1)
            self.hideMessage()
            self.currentReply["showCandidates"] = True
            if self.candidateList:
                words = list(self.candidateList)
                words[0] += "    〔" + self.draft.text[-20:] + " · " + self.spelling + "〕"
                self.currentReply["candidateList"] = words
        else:
            self._hide_hud()
            if self.draft.preview:
                self.showMessage(self.draft.preview + "   30 秒内 " + self._keys["confirm"] + " 确认", 30)
            elif self._language or self._smart:
                from .java_preview import target_label
                mode = "智能回复 · 自动判断" if self._smart else target_label({"language": self._language}, quick=True)
                if self.draft.text or self.spelling:
                    self.showMessage(mode + "  ·  暂存  " + self.draft.text + "  " + self.spelling, 10)
                else:
                    model = "本地 mock" if self._session and self._session.model == "mock" else "DeepSeek"
                    self.showMessage(self._mode_hint + mode + "  ·  " + self._keys["preview"]
                                     + " 发送暂存给 " + model + "  ·  Esc 取消", 6)
                    self._mode_hint = ""
            elif self.draft.text or self.spelling:
                self.showMessage("暂存  " + self.draft.text + "  " + self.spelling, 10)
            elif self._session is not None:
                model = "DeepSeek" if self._session.model == "deepseek" else "本地 mock"
                self.showMessage("翻译模式  ·  " + self._keys["preview"] + " 发送暂存给 " + model + "  ·  Esc 取消", 5)
            else:
                self.showMessage("翻译模式  ·  选词后按 " + self._keys["preview"] + "  ·  Esc 取消", 5)

    def _begin_sentence(self):
        # The portable E2 worker has no native client or network path.
        if not self.native or self._offline_fixture:
            return
        from .java_preview import current_binding, managed, prewarm, smart_id
        self._session = current_binding()
        if managed(self._session):
            from .mix_control import snapshot
            state = snapshot()
            smart = smart_id(state, self._target)
            if smart and self._session and self._session.instance_id == state["instance_id"]:
                self._smart = smart
            else:
                self._language = state.get("target", "en")
                info = state.get("smart")
                if (isinstance(info, dict) and info.get("active")
                        and info.get("hwnd") == self._target.hwnd and info.get("pid") == self._target.pid):
                    self._mode_hint = "公屏被遮挡，已暂停 · " if info.get("state") == "blocked" else "当前公屏不可用 · "
            prewarm()

    def _restore_smart(self):
        from .java_preview import current_binding, managed, smart_id
        from .mix_control import snapshot
        state = snapshot()
        latest = current_binding()
        if not managed(self._session) and latest == self._session:
            self._language = None
            self.showMessage("智能回复 · 自动判断")
            return
        smart = smart_id(state, self._target)
        if not smart or not latest or not managed(latest) or latest.instance_id != state["instance_id"]:
            info = state.get("smart", {})
            if info.get("active") and info.get("paused"):
                self.showMessage(info.get("message") or "公屏已暂停，请检查选区", 6)
            elif info.get("active"):
                self.showMessage("当前输入框不属于所选窗口，请切回聊天窗口", 6)
            else:
                self.showMessage("当前没有可用的智能会话，请在 Mix 托盘启动并手动框选", 6)
            return
        self._session, self._smart, self._language = latest, smart, None
        self._preview()

    def _local_command(self, event):
        if not self.native or self._offline_fixture or self._composing():
            return False
        char = chr(event.charCode) if 32 <= event.charCode <= 126 else ""
        if not char and event.keyCode == 0xBF and not event.isKeyDown(VK_SHIFT):
            char = "/"
        if not self._command_text and char != "/":
            return False
        from .ime_commands import CHOICES, LANGUAGES, feed, send
        from .mix_control import snapshot
        action, value = feed(self._command_text, event.keyCode, char)
        self._command_text = ""
        if action in ("input", "invalid"):
            self._command_text = value
            hint = CHOICES if value == "/u " else "空格确认，Esc 取消"
            if action == "invalid":
                hint = "命令无效，请退格修改或按 Esc 取消"
            self.showMessage(value + "  ·  " + hint, 10)
        elif action == "literal":
            self.setCommitString(value)
            self._preview()
        elif action == "cancel":
            self._preview()
        elif action == "settings":
            if self.draft.text:
                self.showMessage("请先确认或取消本句，再打开设置", 6)
            else:
                editor = self._target
                self._reset()
                self.currentReply.pop("hideMessage", None)
                try:
                    self._notice = send(None, editor)
                    self.showMessage("正在打开 Mix 设置")
                except (RuntimeError, OSError):
                    self.showMessage("无法打开设置，请从开始菜单打开 Mix")
        elif action == "language":
            self._smart = None
            self._language = value
            try:
                self._notice = send(value, self._target)
                self.showMessage("已切换到" + LANGUAGES[value] + "，正在保存默认语言", 3)
            except (RuntimeError, OSError):
                self.showMessage("本句使用" + LANGUAGES[value] + "，默认语言未保存", 6)
        elif action == "quick":
            self._smart = None
            self._language = self._language or snapshot().get("target", "en")
            self._preview()
        elif action == "auto":
            self._restore_smart()
        else:
            self.showMessage("命令无效，请输入 /u 和空格选择语言  ·  " + CHOICES, 6)
        return True

    def _cancel_spelling(self):
        # Clear only the Rime segment. The TSF document and selected words
        # remain untouched until a second Escape cancels the entire sentence.
        if self.session_id:
            super().destroySession()
        self._rime_keys.clear()
        self.spelling = ""
        self.showCandidates = False
        self.candidateList = []
        self.currentReply.update(showCandidates=False, candidateList=[])
        self._preview()

    def _select_reply(self, event):
        code = event.keyCode
        if ((code not in (9, VK_ESCAPE) and not 49 <= code <= 57)
                or self._command_text or self._composing()
                or any(event.isKeyDown(k) for k in (VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN))):
            return False
        pending = self._pending
        if not self._selection:
            if not pending or not pending.choices_visible():
                return False
            self._selection = pending.candidates
        if code == VK_ESCAPE:
            self._invalidate()
            self._preview()
            return True
        if code == 9:
            choice = (self._chosen + 1) % len(self._selection)
        else:
            choice = code - 49
        if choice >= len(self._selection):
            self.showMessage("没有这个候选，请按 Tab 切换")
            return True
        if pending:
            pending.cancel()
            self._pending = None
        self._chosen = choice
        self._down.add(code)
        self.showMessage(f"{choice + 1}/{len(self._selection)} · " + self._selection[choice].label()
                         + "  ·  Tab 切换，" + self._keys["preview"] + " 重新预览", 10)
        return True

    def _java_preview(self):
        from .java_preview import Preview, current_binding, managed, smart_id
        if not self.draft.text.strip():
            self.showMessage("请先选词，输入一行中文")
            return
        try:
            if self._smart:
                from .mix_control import snapshot
                if smart_id(snapshot(), self._target) != self._smart or current_binding() != self._session:
                    self._invalidate()
                    self.showMessage("智能会话已暂停或改变，请用 /u auto 重新关联，或用 /u quick 快译", 7)
                    return
            if self._pending is not None and self._pending.stopped.is_set():
                self._invalidate()
            if self._pending is None:
                # Pin each F8 to the current instance. A later F8 can restart
                # an idle service without moving a draft into a legacy session.
                if self._language and managed(self._session):
                    self._session = current_binding()
                    if not managed(self._session):
                        self._session = None
                        self.showMessage("旧脚本占用翻译服务，请退出脚本后重试", 6)
                        return
                choice = self._selection[self._chosen] if self._chosen >= 0 else None
                self._invalidate()
                self._pending = Preview(self._session, self.draft, self._target, language=self._language,
                                        smart=self._smart, choice=choice,
                                        retry_key=self._keys["preview"], confirm_key=self._keys["confirm"])
                if not self._pending.future.done():
                    self.showMessage(("正在翻译" if self._session else "正在启动翻译服务")
                                     + "，完成后自动预览  ·  Esc 取消", 4)
                return
            if not self._pending.poll():
                self.showMessage("正在翻译，完成后自动预览", 2)
                return
            pending = self._pending
            if pending.future.exception():
                self._invalidate()
                self.showMessage(pending.error + "，请按 " + self._keys["preview"] + " 重试", 6)
            elif pending.choices_visible():
                self.showMessage("回复对象不明确，请按 Tab 或数字选人后再预览", 6)
            elif pending.result() is None:
                self.showMessage("回复对象不明确，请补充上下文，或输入 /u 后按空格选择快译语言", 6)
            elif pending.display_failed or not pending.valid_session():
                self._invalidate()
                self.showMessage("未显示有效译文，请按 " + self._keys["preview"] + " 重新预览", 6)
        except (ValueError, RuntimeError, OSError):
            self._invalidate()
            self.showMessage("翻译失败或服务忙，未上屏。请检查翻译核心后重试", 6)

    def _command(self, action, code):
        if not self._can_translate():
            return
        if action == "toggle" and self.translation_mode:
            self._reset()
            self._down.add(code)
            self.currentReply.pop("hideMessage", None)
            self.showMessage("普通拼音模式")
        elif self._command_text:
            self.showMessage("请先按空格确认命令，或按 Esc 取消命令")
        elif self._composing():
            self._invalidate()
            if self.native and self.showCandidates:
                self._preview()
            else:
                self.showMessage("请先完成拼音选词")
        elif action == "toggle":
            self._begin_sentence()
            self.translation_mode = True
            if self.native:
                self.createSession()
                rime.set_option(self.session_id, b"ascii_mode", False)
                self.updateLangStatus()
            self.draft.clear()
            self._preview()
        elif not self.translation_mode:
            self.showMessage("先按 " + self._keys["toggle"] + " 开启翻译模式")
        elif self.native and not self._offline_fixture and action == "preview":
            self._java_preview()
        elif action == "preview":
            try:
                self.draft.translate()
            except ValueError:
                self.showMessage("请先选词，输入一行中文")
            else:
                self._preview()
        elif action == "confirm" and self._bound():
            if self._selection:
                self.showMessage("选人后请按 " + self._keys["preview"] + " 重新预览", 5)
                return
            try:
                if self._pending is not None:
                    pending = self._pending
                    if not pending.visible():
                        if pending.stopped.is_set() or pending.display_failed or pending.shown_until:
                            self._invalidate()
                            self.showMessage("未显示有效译文，请按 " + self._keys["preview"] + " 重新预览")
                        elif not pending.future.done():
                            self.showMessage("正在翻译，请等待预览", 2)
                        return
                    # Never call TSF or mutate the draft from the worker.
                    text = pending.result()
                    if (not text or not pending.visible() or pending.language != self._language
                            or pending.smart != self._smart):
                        return
                    self.draft.accept_preview(text, version=pending.version, digest=pending.digest)
                    pending.cancel()
                    self._pending = None
                translation = self.draft.confirm()
            except ValueError:
                self._invalidate()
                self.showMessage("请先按 " + self._keys["preview"] + " 生成新译文")
            else:
                if self._bound():
                    if self.native:
                        # One opted-in sentence per explicit activation.
                        self.translation_mode = False
                        self._session = None
                        self._language = None
                        self._smart = None
                        self.candidateList = []
                        self.currentReply.update(showCandidates=False, candidateList=[])
                    self.hideMessage()
                    super().setCommitString(translation)

    def filterKeyDown(self, event):
        private = self.translation_mode
        if not self._bound(new_key=event):
            if private and (event.keyCode == VK_RETURN or self._action(event)):
                self._down.add(event.keyCode)
                return True
            return False
        if event.keyCode in self._down:
            return True
        action = self._action(event, refresh=True)
        if action:
            return self._can_translate() and (action == "toggle" or self.translation_mode or not self.native)
        if self.translation_mode:
            if (event.keyCode == 9 and event.isKeyDown(VK_MENU)) or event.isKeyDown(VK_LWIN) or event.isKeyDown(VK_RWIN):
                self._reset()
                return False
            return event.keyCode not in _MODIFIERS
        if self.native and _chord(event):
            return False
        if event.keyCode == VK_RETURN and self._composing():
            # Never pass a physical Return through to a chat form while
            # composing. Leave candidate selection to Space or number keys.
            self._down.add(VK_RETURN)
            return True
        return super().filterKeyDown(event)

    def onKeyDown(self, event):
        if not self._bound():
            return True
        code = event.keyCode
        if code in self._down:
            return True
        action = self._action(event)
        if action:
            if not self._can_translate() or (self.native and not self.translation_mode and action != "toggle"):
                return False
            self._down.add(code)
            self._command(action, code)
            return True
        if not self.translation_mode:
            if self.native and _chord(event):
                return False
            result = super().onKeyDown(event)
            self._sync_ordinary_hud()
            return result
        if code in _MODIFIERS:
            return False
        if code == VK_ESCAPE:
            self._down.add(code)  # A held Escape may dismiss only one layer.
        if self._select_reply(event):
            return True
        self._invalidate()
        if code == VK_ESCAPE and self._command_text:
            self._command_text = ""
            self._preview()
        elif code == VK_ESCAPE and self.native and self._composing():
            self._cancel_spelling()
        elif code == VK_ESCAPE:
            self._reset()
            self._down.add(code)
            self.hideMessage()
        elif code == VK_RETURN:
            self.showMessage("翻译模式不使用回车，请按 " + self._keys["preview"] + " 预览")
        elif any(event.isKeyDown(k) for k in (VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN)):
            self.showMessage("快捷键已拦截，Esc 可退出翻译模式")
        elif self._local_command(event):
            return True
        elif code == VK_BACK and not self._composing():
            self.draft.backspace()
            self._preview()
        else:
            self._rime_keys.add(code)
            handled = self.processKey(event)
            if handled:
                super().onKeyDown(event)
            elif (event.isPrintableChar() and not self._composing()
                  and category(chr(event.charCode)).startswith("P")):
                self.setCommitString(chr(event.charCode))
            self._preview()
        return True

    def filterKeyUp(self, event):
        if not self._bound():
            return False
        if event.keyCode in self._down or event.keyCode in self._rime_keys:
            return True
        if self.translation_mode:
            return event.keyCode not in _MODIFIERS
        return super().filterKeyUp(event)

    def onKeyUp(self, event):
        if not self._bound():
            return True
        if event.keyCode in self._down:
            self._down.discard(event.keyCode)
            return True
        if not self.translation_mode:
            result = super().onKeyUp(event)
            self._sync_ordinary_hud()
            return result
        if event.keyCode in self._rime_keys:
            self._rime_keys.discard(event.keyCode)
            if self.processKey(event, True):
                super().onKeyUp(event)
                self._preview()
        return True
