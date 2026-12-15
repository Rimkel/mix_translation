"""PIME/E3 service. In translation mode only a confirmed preview reaches TSF.

Install this package beside PIME's input_methods.rime. Keep all preedit and
segments out of TSF document text in translation mode, even on focus loss.
"""
from unicodedata import category

from input_methods.rime.rime_ime import RimeTextService, rime
from input_methods.rime.rime_keyevent import translateKeyCode, translateModifiers
from keycodes import (VK_BACK, VK_CONTROL, VK_ESCAPE, VK_F7, VK_F8, VK_F10,
                      VK_LWIN, VK_MENU, VK_RETURN, VK_RWIN, VK_SHIFT)

from .ime_draft import DraftBuffer


_HOTKEYS = (VK_F7, VK_F8, VK_F10)
_MODIFIERS = (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN, *range(0xA0, 0xA6))


def _shortcut(event, native=False):
    return (event.keyCode in _HOTKEYS and event.isKeyDown(VK_CONTROL)
            and (native or event.isKeyDown(VK_MENU))
            and not any(event.isKeyDown(code) for code in (VK_SHIFT, VK_LWIN, VK_RWIN)))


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
        self._pending = None
        self._command_text = ""
        self._notice = None

    def _invalidate(self):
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
        self._invalidate()
        self._session = None
        self._language = None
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
        handled = bool(rime.process_key(self.session_id, translateKeyCode(keyEvent),
                                         translateModifiers(keyEvent, isUp)))
        if self.native and isUp and keyEvent.keyCode in (VK_SHIFT, 0xA0, 0xA1, 0x14):
            self.updateLangStatus()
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
        if self.native:
            message = message.replace("Ctrl+Alt+", "Ctrl+")
            if self.translation_mode:
                self.currentReply["showCandidates"] = False
        super().showMessage(message, duration)

    def _preview(self):
        if self.native and self.showCandidates:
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
        elif self.draft.preview:
            # showMessage() rewrites shortcut labels. Never transform a literal
            # keyboard chord inside the proposed translation itself.
            if self.native:
                self.currentReply["showCandidates"] = False
                super().showMessage(self.draft.preview + "   30 秒内 Ctrl+F10 确认", 30)
            else:
                self.showMessage(self.draft.preview + "   30 秒内 Ctrl+Alt+F10 确认", 30)
        elif self._language:
            from .java_preview import target_label
            mode = target_label({"language": self._language}, quick=True)
            if self.draft.text or self.spelling:
                self.showMessage(mode + "  ·  暂存  " + self.draft.text + "  " + self.spelling, 10)
            else:
                model = "本地 mock" if self._session and self._session.model == "mock" else "DeepSeek"
                self.showMessage(mode + "  ·  Ctrl+F8 发送暂存给 " + model + "  ·  Esc 取消", 6)
        elif self.draft.text or self.spelling:
            self.showMessage("暂存  " + self.draft.text + "  " + self.spelling, 10)
        elif self._session is not None:
            model = "DeepSeek" if self._session.model == "deepseek" else "本地 mock"
            self.showMessage("翻译模式  ·  Ctrl+F8 发送暂存给 " + model + "  ·  Esc 取消", 5)
        else:
            self.showMessage("翻译模式  ·  选词后按 Ctrl+Alt+F8  ·  Esc 取消", 5)

    def _begin_sentence(self):
        # The portable E2 worker has no native client or network path.
        if not self.native or self._offline_fixture:
            return
        from .java_preview import current_binding, managed, prewarm
        self._session = current_binding()
        if managed(self._session):
            from .mix_control import snapshot
            self._language = snapshot().get("target", "en")
            prewarm()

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
            self._language = value
            try:
                self._notice = send(value, self._target)
                self.showMessage("已切换到" + LANGUAGES[value] + "，正在保存默认语言", 3)
            except (RuntimeError, OSError):
                self.showMessage("本句使用" + LANGUAGES[value] + "，默认语言未保存", 6)
        elif action == "quick":
            self._language = self._language or snapshot().get("target", "en")
            self._preview()
        elif action == "auto":
            from .java_preview import managed
            if managed(self._session):
                self.showMessage("当前没有可用的智能会话，请在 Mix 托盘启动并手动框选", 6)
            else:
                self._language = None
                self.showMessage("智能回复 · 自动判断")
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

    def _java_preview(self):
        from .java_preview import Preview, current_binding, managed
        if not self.draft.text.strip():
            self.showMessage("请先选词，输入一行中文")
            return
        try:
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
                self._pending = Preview(self._session, self.draft, self._target, language=self._language)
                self.showMessage(("正在翻译" if self._session else "正在启动翻译服务")
                                 + "，完成后自动预览  ·  Esc 取消", 4)
                return
            if not self._pending.poll():
                self.showMessage("正在翻译，完成后自动预览", 2)
                return
            pending = self._pending
            if pending.future.exception():
                self._invalidate()
                self.showMessage(pending.error + "，请按 Ctrl+F8 重试", 6)
            elif pending.result() is None:
                self.showMessage("回复对象不明确，请补充上下文，或输入 /u 后按空格选择快译语言", 6)
            elif pending.display_failed or not pending.valid_session():
                self._invalidate()
                self.showMessage("未显示有效译文，请按 Ctrl+F8 重新预览", 6)
        except (ValueError, RuntimeError, OSError):
            self._invalidate()
            self.showMessage("翻译失败或服务忙，未上屏。请检查翻译核心后重试", 6)

    def _command(self, code):
        if not self._can_translate():
            return
        if code == VK_F7 and self.translation_mode:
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
        elif code == VK_F7:
            self._begin_sentence()
            self.translation_mode = True
            if self.native:
                self.createSession()
                rime.set_option(self.session_id, b"ascii_mode", False)
                self.updateLangStatus()
            self.draft.clear()
            self._preview()
        elif not self.translation_mode:
            self.showMessage("先按 Ctrl+Alt+F7 开启翻译模式")
        elif self.native and not self._offline_fixture and code == VK_F8:
            self._java_preview()
        elif code == VK_F8:
            try:
                self.draft.translate()
            except ValueError:
                self.showMessage("请先选词，输入一行中文")
            else:
                self._preview()
        elif code == VK_F10 and self._bound():
            try:
                if self._pending is not None:
                    pending = self._pending
                    if not pending.visible():
                        if pending.stopped.is_set() or pending.display_failed or pending.shown_until:
                            self._invalidate()
                            self.showMessage("未显示有效译文，请按 Ctrl+F8 重新预览")
                        elif not pending.future.done():
                            self.showMessage("正在翻译，请等待预览", 2)
                        return
                    # Never call TSF or mutate the draft from the worker.
                    text = pending.result()
                    if not text or not pending.visible() or pending.language != self._language:
                        return
                    self.draft.accept_preview(text, version=pending.version, digest=pending.digest)
                    pending.cancel()
                    self._pending = None
                translation = self.draft.confirm()
            except ValueError:
                self._invalidate()
                self.showMessage("请先按 Ctrl+Alt+F8 生成新译文")
            else:
                if self._bound():
                    if self.native:
                        # One opted-in sentence per explicit activation.
                        self.translation_mode = False
                        self._session = None
                        self._language = None
                        self.candidateList = []
                        self.currentReply.update(showCandidates=False, candidateList=[])
                    self.hideMessage()
                    super().setCommitString(translation)

    def filterKeyDown(self, event):
        private = self.translation_mode
        if not self._bound(new_key=event):
            if private and (event.keyCode == VK_RETURN or _shortcut(event, self.native)):
                self._down.add(event.keyCode)
                return True
            return False
        if _shortcut(event, self.native):
            return self._can_translate()
        if event.keyCode in self._down:
            return True
        if self.translation_mode:
            if (event.keyCode == 9 and event.isKeyDown(VK_MENU)) or event.isKeyDown(VK_LWIN) or event.isKeyDown(VK_RWIN):
                self._reset()
                return False
            return event.keyCode not in _MODIFIERS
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
        if _shortcut(event, self.native):
            if not self._can_translate():
                return False
            self._down.add(code)
            self._command(code)
            return True
        if not self.translation_mode:
            return super().onKeyDown(event)
        if code in _MODIFIERS:
            return False
        self._invalidate()
        if code == VK_ESCAPE and self._command_text:
            self._command_text = ""
            self._preview()
        elif code == VK_ESCAPE and self.native and self._composing():
            self._cancel_spelling()
        elif code == VK_ESCAPE:
            self._reset()
            self.hideMessage()
        elif code == VK_RETURN:
            self.showMessage("翻译模式不使用回车，请按 Ctrl+Alt+F8 预览")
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
            return super().onKeyUp(event)
        if event.keyCode in self._rime_keys:
            self._rime_keys.discard(event.keyCode)
            if self.processKey(event, True):
                super().onKeyUp(event)
                self._preview()
        return True
