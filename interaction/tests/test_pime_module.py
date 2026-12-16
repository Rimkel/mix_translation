"""PIME request/reply boundary tests. These doubles do not validate a Rime DLL or TSF."""
import importlib.util
import json
from pathlib import Path
import sys
from threading import Event
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from desktop_interaction import ime_draft, protocol


PLUGIN = Path(__file__).resolve().parents[1] / "ime" / "pime"
KEYS = dict(VK_BACK=8, VK_RETURN=13, VK_CONTROL=17, VK_MENU=18, VK_SHIFT=16,
            VK_SPACE=32, VK_ESCAPE=27, VK_LWIN=91, VK_RWIN=92, VK_F7=118,
            VK_F8=119, VK_F10=121)
CHORD = (17, 18)
ENGLISH = "Let's play together after dinner."


class RimeCallbacks:
    """Act as a Rime frontend producing preedit and selected-word callbacks."""
    def __init__(self, client):
        self.client = client
        self.session_id = object()
        self.compositionString = ""
        self.showCandidates = False
        self.candidateList = []
        self.commitString = ""
        self.currentReply = {}
        self.isActivated = self.keyboardOpen = True

    def setCommitString(self, text):
        self.currentReply["commitString"] = self.commitString = text

    def setCompositionString(self, text):
        self.currentReply["compositionString"] = self.compositionString = text

    def setCompositionCursor(self, pos):
        self.currentReply["compositionCursor"] = pos

    def showMessage(self, text, duration=3):
        self.currentReply["showMessage"] = {"message": text, "duration": duration}

    def hideMessage(self):
        self.currentReply["hideMessage"] = True

    def createSession(self):
        if self.session_id is None:
            self.session_id = object()

    def updateLangStatus(self):
        pass

    def destroySession(self):
        self.session_id = None
        self.setCompositionString("")
        self.showCandidates = False

    def onActivate(self):
        self.createSession()

    def setKeyboardOpen(self, opened):
        self.currentReply["openKeyboard"] = opened

    def onDeactivate(self):
        self.destroySession()

    def onKeyboardStatusChanged(self, opened):
        if not opened:
            self.destroySession()

    def onCompositionTerminated(self, forced):
        # PIME also emits forced=False after an ordinary composition ends.
        if forced:
            self.destroySession()

    def filterKeyDown(self, event):
        return self.processKey(event)

    def onKeyDown(self, event):
        if event.selection:
            self.setCommitString(event.selection)
        self.setCompositionString(event.preedit)
        self.setCompositionCursor(len(event.preedit))
        self.showCandidates = bool(event.preedit)
        return True

    def filterKeyUp(self, event):
        return False

    def onKeyUp(self, event):
        return True


@pytest.fixture
def service(monkeypatch):
    manifest = json.loads((PLUGIN / "ime.json").read_text(encoding="utf-8"))
    package = "input_methods.mix_translation"
    for name in ("input_methods", "input_methods.rime", package):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    rime = SimpleNamespace(get_input=lambda session: b"", set_option=lambda *args: None,
                           process_key=lambda session, code, flags: code != ord("?"))
    monkeypatch.setitem(sys.modules, "input_methods.rime.rime_ime",
                        SimpleNamespace(RimeTextService=RimeCallbacks, rime=rime))
    monkeypatch.setitem(sys.modules, "input_methods.rime.rime_keyevent",
                        SimpleNamespace(translateKeyCode=lambda event: event.keyCode,
                                        translateModifiers=lambda event, up: int(up)))
    monkeypatch.setitem(sys.modules, "keycodes", SimpleNamespace(**KEYS))
    monkeypatch.setitem(sys.modules, package + ".ime_draft", ime_draft)
    monkeypatch.setitem(sys.modules, package + ".mix_control", SimpleNamespace(snapshot=dict))
    spec = importlib.util.spec_from_file_location(package + "." + manifest["moduleName"],
                                                PLUGIN / (manifest["moduleName"] + ".py"))
    plugin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin)
    instance = getattr(plugin, manifest["serviceName"])(SimpleNamespace(isWindows8Above=True))
    instance.current_target = lambda: (100, 200, 300)
    return instance


def event(code, *, modifiers=(), preedit="", selection=""):
    return SimpleNamespace(keyCode=code, charCode=code if code < 118 else 0,
                           isKeyDown=lambda vk: vk in modifiers,
                           isPrintableChar=lambda: 32 <= code < 118,
                           preedit=preedit, selection=selection)


def dispatch(service, key, release=True):
    # filterKeyDown has no edit session. A commit must occur in onKeyDown.
    service.currentReply = {}
    if service.filterKeyDown(key):
        assert "commitString" not in service.currentReply
        assert service.onKeyDown(key)
    result, service.currentReply = service.currentReply, {}
    if release and service.filterKeyUp(key):
        assert service.onKeyUp(key)
        assert "commitString" not in service.currentReply
    return result


def command(service, number, **kwargs):
    modifiers = (17,) if service.native else CHORD
    return dispatch(service, event(KEYS[f"VK_F{number}"], modifiers=modifiers), **kwargs)


def preview(service):
    command(service, 7)
    dispatch(service, event(32, selection="吃饭"))
    command(service, 8)
    assert service.draft.pending


def test_ordinary_input_keeps_native_preedit_and_commits_chinese(service):
    assert dispatch(service, event(78, preedit="ni"))["compositionString"] == "ni"
    assert dispatch(service, event(32, selection="你好"))["commitString"] == "你好"
    assert not service.draft.text


@pytest.mark.parametrize("text", ["坏\n行", "坏\u2029行", "坏\r行", "坏\x00行"])
def test_ordinary_mode_rejects_non_single_line_rime_results(service, text):
    assert "commitString" not in dispatch(service, event(32, selection=text))


def test_translation_accumulates_words_without_exposing_preedit_or_commits(service):
    assert "commitString" not in command(service, 7)
    for word in ("吃完", "饭", "，", "一起", "玩", "。"):
        spelling = dispatch(service, event(67, preedit="chi"))
        assert spelling["compositionString"] == "" and spelling["compositionCursor"] == 0
        assert service.spelling == "chi"
        reply = dispatch(service, event(32, selection=word))
        assert "commitString" not in reply and not reply["compositionString"]
        service.onCompositionTerminated(False)
    assert service.draft.text == "吃完饭，一起玩。"
    assert "commitString" not in command(service, 8)
    assert service.draft.preview == ENGLISH
    assert command(service, 10)["commitString"] == ENGLISH
    assert not service.draft.text and service.translation_mode
    assert "commitString" not in command(service, 10)


def test_foreign_target_cannot_consume_preview_or_reactivate_it_on_return(service):
    preview(service)
    service.current_target = lambda: (100, 200, 301)
    assert "commitString" not in command(service, 10)
    service.current_target = lambda: (100, 200, 300)
    assert "commitString" not in command(service, 10)
    assert not service.draft.pending and not service.draft.text


def test_target_change_between_filter_and_dispatch_clears_preview(service):
    preview(service)
    key = event(KEYS["VK_F10"], modifiers=CHORD)
    assert service.filterKeyDown(key)
    service.current_target = lambda: None
    service.currentReply = {}
    assert service.onKeyDown(key)
    assert "commitString" not in service.currentReply and not service.draft.pending


@pytest.mark.parametrize("action,args", [
    ("onDeactivate", ()), ("onKeyboardStatusChanged", (False,)),
    ("onCompositionTerminated", (True,)),
])
def test_deactivation_or_forced_termination_erases_private_text(service, action, args):
    preview(service)
    getattr(service, action)(*args)
    assert not service.translation_mode and not service.draft.text
    assert "commitString" not in command(service, 10)


def test_unconfirmed_syllable_blocks_translation_and_confirmation(service):
    preview(service)
    dispatch(service, event(87, preedit="wan"))
    assert not service.draft.pending
    assert "commitString" not in command(service, 8)
    assert not service.draft.pending
    assert "commitString" not in command(service, 10)
    assert service.draft.text == "吃饭" and service.spelling == "wan"


@pytest.mark.parametrize("key", [
    event(8), event(13), event(13, modifiers=(17,)), event(13, modifiers=(16,)),
    event(86, modifiers=(17,)), event(32, selection="错\n行"),
    event(32, selection="错\u2028行"), event(121, modifiers=(17, 18, 16)),
    event(121, modifiers=(17, 18, 91)), event(121),
])
def test_edit_or_invalid_confirm_revokes_without_committing(service, key):
    preview(service)
    assert "commitString" not in dispatch(service, key)
    assert not service.draft.pending
    assert "commitString" not in command(service, 10)


def test_escape_discards_both_selected_words_and_preedit(service):
    preview(service)
    dispatch(service, event(87, preedit="wan"))
    assert "commitString" not in dispatch(service, event(27))
    assert not service.translation_mode and not service.draft.text and not service.spelling
    assert "commitString" not in command(service, 10)


def test_autorepeat_cannot_toggle_twice_or_commit_twice(service):
    command(service, 7, release=False)
    command(service, 7)
    assert service.translation_mode
    dispatch(service, event(32, selection="吃饭"))
    command(service, 8)
    assert command(service, 10, release=False)["commitString"] == ENGLISH
    assert "commitString" not in command(service, 10)


def test_unhandled_punctuation_stays_private(service):
    command(service, 7)
    assert "commitString" not in dispatch(service, event(ord("?")))
    assert service.draft.text == "?"


def test_unhandled_roman_letter_is_not_an_accepted_chinese_word(service):
    command(service, 7)
    service.processKey = lambda *args: False
    assert "commitString" not in dispatch(service, event(65))
    assert not service.draft.text
    assert "commitString" not in command(service, 8)
    assert not service.draft.pending


def test_missing_focus_does_not_process_even_ordinary_typing(service):
    service.current_target = lambda: None
    assert not service.filterKeyDown(event(32, selection="测试"))
    assert not service.filterKeyDown(event(118, modifiers=CHORD))
    assert not service.translation_mode


def test_ineligible_target_only_accepts_ordinary_pinyin(service):
    service.native = True
    service.current_target = lambda: SimpleNamespace(allow_translation=False)
    assert dispatch(service, event(78, preedit="ni"))["compositionString"] == "ni"
    assert dispatch(service, event(32, selection="你"))["commitString"] == "你"
    for code in (118, 119, 121):
        for modifiers in ((17,), CHORD):
            key = event(code, modifiers=modifiers)
            assert not service.filterKeyDown(key)
            assert not service.onKeyDown(key)
    assert not service.translation_mode and not service.draft.pending


def test_reentering_idle_editor_does_not_leak_first_letter(service):
    dispatch(service, event(32, selection="你好"))
    service.current_target = lambda: (100, 200, 300, 1)
    assert dispatch(service, event(78, preedit="n"))["compositionString"] == "n"
    service.current_target = lambda: (100, 200, 300, 2)
    assert "commitString" not in dispatch(service, event(32, selection="你"))
    assert not service.spelling


def test_ineligible_target_cannot_confirm_an_editor_preview_after_focus_change(service):
    preview(service)
    service.native = True
    service.current_target = lambda: SimpleNamespace(allow_translation=False)
    assert "commitString" not in command(service, 10)
    assert not service.translation_mode and not service.draft.pending
    assert dispatch(service, event(78, preedit="n"))["compositionString"] == "n"


def test_ordinary_filter_cannot_commit_into_new_target(service):
    key = event(32, selection="错")
    assert service.filterKeyDown(key)
    service.current_target = lambda: (11, 22, 33)
    service.onKeyDown(key)
    assert "commitString" not in service.currentReply


@pytest.mark.parametrize("attribute", ["keyboardOpen", "isActivated"])
def test_ordinary_pinyin_respects_disabled_tsf_input(service, attribute):
    service.native = True
    service.current_target = lambda: SimpleNamespace(allow_translation=False)
    setattr(service, attribute, False)
    assert not service.filterKeyDown(event(78, preedit="n"))
    assert not service.filterKeyUp(event(78))


def test_new_syllable_after_leaving_translation_does_not_leak_old_draft(service):
    preview(service)
    service.native = True
    service.current_target = lambda: SimpleNamespace(allow_translation=False)
    letter = event(78, preedit="n")
    letter.charCode = ord("n")
    result = dispatch(service, letter)
    assert result["compositionString"] == "n" and not result.get("commitString")
    assert not service.translation_mode and not service.draft.text and not service.draft.pending
    assert not service.filterKeyDown(event(121, modifiers=(17,)))


@pytest.mark.parametrize("modifiers", [(), (17,), (16,)])
def test_return_during_ordinary_composition_cannot_submit_a_form(service, modifiers):
    service.native = True
    service.current_target = lambda: SimpleNamespace(allow_translation=False)
    dispatch(service, event(78, preedit="ni"))
    service.processKey = lambda *args: False
    key = event(13, modifiers=modifiers)
    assert service.filterKeyDown(key) and service.onKeyDown(key)
    assert service.filterKeyUp(key) and service.onKeyUp(key)
    assert service.spelling == "ni" and not service.commitString
    service.onCompositionTerminated(True)
    assert not service.filterKeyDown(key)


@pytest.fixture
def native(service):
    service.native = True
    # Explicitly isolate the legacy RPC assertions from the Java-backed path.
    service._offline_fixture = True
    target = SimpleNamespace(hwnd=1, focus=1, pid=123, epoch=5, allow_translation=True)
    service.current_target = lambda: target
    return service


@pytest.mark.parametrize("translation", [False, True])
@pytest.mark.parametrize("display", ["disabled", "failed", "visible"])
def test_only_a_visible_custom_window_can_suppress_the_native_list(native, monkeypatch, translation, display):
    native._offline_fixture = False
    native.translation_mode = translation
    native._target = native.current_target()
    hud = Mock()
    native._ui_settings = lambda: ("ink_jade", "dark", 7, display != "disabled")
    hud.show_candidates.return_value = display == "visible"
    monkeypatch.setitem(sys.modules, "input_methods.mix_translation.candidate_window",
                        SimpleNamespace(get_hud=lambda: hud))
    native.showCandidates = True
    native.candidateList = ["你", "呢"]
    native.currentReply.update(showCandidates=True, candidateList=list(native.candidateList))
    native.setCompositionString("ni")
    if translation:
        native._preview()
        assert "compositionString" not in native.currentReply
    else:
        native._sync_ordinary_hud()
        assert native.currentReply["compositionString"] == "ni"
    assert "commitString" not in native.currentReply
    assert native.currentReply["showCandidates"] is (display != "visible")
    if display == "visible":
        assert "candidateList" not in native.currentReply
    else:
        assert native.currentReply["candidateList"][0].startswith("你")
    if display == "disabled":
        hud.show_candidates.assert_not_called()


def test_mode_button_without_matching_change_never_uses_stock_icons(native):
    reply = {"addButton": [
        dict(id="windows-mode-icon", icon="rime/icons/chi_full_capson.ico", commandId=1),
        dict(id="switch-lang", icon="rime/icons/eng.ico", text="切換"),
        dict(id="settings", icon="rime/icons/config.ico"),
    ]}
    native._theme_buttons(reply)
    mode, lang, settings = reply["addButton"]
    assert Path(mode["icon"]) == PLUGIN / "mode_chi_full_capson.ico" and mode["commandId"] == 1
    assert Path(lang["icon"]) == PLUGIN / "mode_eng_half_capsoff.ico"
    assert lang["text"] == mode["tooltip"] == "切换中英文"
    assert settings["icon"] == "rime/icons/config.ico"


def test_initial_open_request_waits_for_windows_and_respects_manual_close(native):
    native.keyboardOpen = False
    native.onActivate()
    assert native.currentReply == {"openKeyboard": True}
    native.currentReply = {}
    assert not native.keyboardOpen and not native.filterKeyDown(event(78))
    native.onKeyboardStatusChanged(True)
    assert dispatch(native, event(78, preedit="n"))["compositionString"] == "n"
    native.onKeyboardStatusChanged(False)
    assert not native.filterKeyDown(event(78))
    native.onDeactivate()
    native.onActivate()
    assert "openKeyboard" not in native.currentReply and not native.keyboardOpen


@pytest.mark.parametrize("native_mode,win8,opened", [
    (False, True, False), (True, False, False), (True, True, True),
])
def test_only_initially_closed_native_windows8_clients_request_opening(service, native_mode, win8, opened):
    service.native = native_mode
    service.client.isWindows8Above = win8
    service.keyboardOpen = opened
    service.onActivate()
    assert "openKeyboard" not in service.currentReply
    service.onKeyboardStatusChanged(False)
    service.onActivate()
    assert "openKeyboard" not in service.currentReply


@pytest.fixture
def fake_focus():
    # Isolate the monitor singleton from other tests. No Win32 hooks or threads.
    spec = importlib.util.spec_from_file_location("test_mix_focus", PLUGIN / "focus.py")
    focus = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(focus)
    focus.os = SimpleNamespace(name="nt")
    focus.threading = Mock()
    focus.monotonic = Mock(return_value=10.0)
    focus.focused_editor = Mock(return_value=focus.InputTarget(1, 2, 3, True))
    return focus


@pytest.mark.parametrize("failure", ["thread", "hook"])
def test_focus_listener_retries_are_throttled_and_do_not_duplicate_a_live_thread(fake_focus, failure):
    focus = fake_focus
    stopped, pending = Mock(), Mock()
    if failure == "thread":
        stopped.start.side_effect = RuntimeError("failed to start thread")
    stopped.is_alive.return_value = False
    pending.is_alive.return_value = True
    focus.threading.Thread.side_effect = [stopped, pending]
    ready = focus.threading.Event.return_value
    ready.is_set.return_value = False
    assert focus.current_target() is None
    focus.monotonic.return_value += .99
    assert focus.current_target() is None
    assert focus.threading.Thread.call_count == 1
    focus.monotonic.return_value = 11.0
    assert focus.current_target() is None
    focus.monotonic.return_value = 15.0
    assert focus.current_target() is None
    assert focus.threading.Thread.call_count == 2
    focus.focused_editor.assert_not_called()
    ready.is_set.return_value = True
    assert focus.current_target().epoch == 1


def test_focus_monitor_restart_invalidates_same_control_preview_and_restores_pinyin(native, fake_focus):
    focus = fake_focus
    old, new = Mock(), Mock()
    focus.threading.Thread.side_effect = [old, new]
    native.current_target = focus.current_target
    focus.current_target()
    focus._history.epoch = 17
    preview(native)
    old.is_alive.return_value = False
    focus.monotonic.return_value += 2
    assert "commitString" not in command(native, 10)
    assert not native.draft.pending and not native.translation_mode
    assert focus.current_target().epoch == 18
    assert dispatch(native, event(78, preedit="n"))["compositionString"] == "n"


def test_listener_loss_during_lookup_cannot_authorize_commit(fake_focus):
    focus = fake_focus
    focus.threading.Thread.return_value.is_alive.side_effect = [True, False]
    assert focus.current_target() is None
    focus.focused_editor.assert_called_once()


def test_native_opt_in_keeps_words_private_until_one_explicit_commit(native):
    for code in (119, 121):
        assert "commitString" not in dispatch(native, event(code, modifiers=(17,)))
        assert not native.translation_mode
    start = dispatch(native, event(118, modifiers=(17,)))
    assert "翻译模式" in start["showMessage"]["message"]
    selection = dispatch(native, event(32, selection="你好"))
    assert "你好" in selection["showMessage"]["message"]
    proposal = command(native, 8)
    for result in (start, selection, proposal):
        assert not result["showCandidates"]
        assert not {"compositionString", "compositionCursor", "commitString"} & result.keys()
    assert ENGLISH in proposal["showMessage"]["message"]
    assert not native.showCandidates  # a status line is never selectable as a Rime word
    sent = dispatch(native, event(121, modifiers=(17,)))
    assert not sent["showCandidates"] and sent["commitString"] == ENGLISH
    assert not native.translation_mode and not native.draft.text
    assert "commitString" not in command(native, 10)
    assert dispatch(native, event(32, selection="普通"))["commitString"] == "普通"


def test_native_forced_termination_revokes_preview_but_positioning_does_not(native):
    preview(native)
    native.onCompositionTerminated(False)
    assert native.draft.pending
    native.onCompositionTerminated(True)
    assert not native.translation_mode and not native.draft.text
    assert "commitString" not in command(native, 10)


def test_native_timeout_requires_fresh_preview_and_preserves_words(native):
    now = 50.0
    native.draft = ime_draft.DraftBuffer(clock=lambda: now)
    preview(native)
    now += 30.0
    assert "commitString" not in command(native, 10)
    assert native.draft.text == "吃饭" and not native.draft.pending
    assert ENGLISH in command(native, 8)["showMessage"]["message"]
    assert command(native, 10)["commitString"] == ENGLISH


def test_native_selection_is_never_given_empty_text_during_translation_or_cancel(native):
    native.candidateList = ["你", "泥"]
    replies = [command(native, 7)]
    spelling = dispatch(native, event(78, preedit="ni"))
    assert spelling["showCandidates"] and spelling["candidateList"][0].startswith("你")
    assert spelling["showMessage"]["message"] == "" and spelling["hideMessage"]
    replies.append(spelling)
    native.onCompositionTerminated(False)
    replies.append(dispatch(native, event(50, selection="泥")))
    native.onCompositionTerminated(False)
    replies.append(command(native, 8))
    native.onCompositionTerminated(False)
    assert native.draft.text == "泥" and native.draft.pending
    replies.append(dispatch(native, event(27)))
    for result in replies:
        assert not {"compositionString", "compositionCursor", "commitString"} & result.keys()
    assert dispatch(native, event(78, preedit="n"))["compositionString"] == "n"


@pytest.mark.parametrize("mods", [(), (17,), (16,), (18,)])
def test_native_physical_return_does_not_confirm_or_pass_to_host(native, mods):
    preview(native)
    key = event(13, modifiers=mods)
    assert native.filterKeyDown(key) and native.filterKeyDown(key)
    assert native.onKeyDown(key)
    assert native.filterKeyUp(key) and native.onKeyUp(key)
    assert native.draft.text == "吃饭" and not native.draft.pending
    assert "commitString" not in command(native, 10)


def test_native_focus_lost_at_last_check_prevents_commit(native):
    preview(native)
    original = native.current_target()
    snapshots = iter([original, original, original, None])
    native.current_target = lambda: next(snapshots, None)
    assert "commitString" not in command(native, 10)
    assert not native.translation_mode and not native.draft.text


@pytest.mark.parametrize("flag", ["isConsole", "isUiLess"])
def test_native_needs_candidate_ui(native, flag):
    setattr(native.client, flag, True)
    native.keyboardOpen = False
    native.onActivate()
    assert "openKeyboard" not in native.currentReply
    native.onKeyboardStatusChanged(True)
    assert not native.filterKeyDown(event(118, modifiers=(17,)))
    assert not native.translation_mode


@pytest.mark.parametrize("flag", ["isConsole", "isUiLess"])
def test_native_rechecks_ui_support_between_filter_and_toggle(native, flag):
    toggle = event(KEYS["VK_F7"], modifiers=(17,))
    assert native.filterKeyDown(toggle)
    setattr(native.client, flag, True)
    assert not native.onKeyDown(toggle)
    assert not native.translation_mode and not native.currentReply


@pytest.mark.parametrize("key", [event(13), event(13, modifiers=(17,)), event(121, modifiers=(17,))])
def test_epoch_change_on_dangerous_key_consumes_it_without_commit(native, key):
    preview(native)
    target = SimpleNamespace(**vars(native.current_target()))
    target.epoch += 2
    native.current_target = lambda: target
    assert native.filterKeyDown(key) and native.onKeyDown(key)
    assert not native.draft.text and not native.translation_mode and not native.commitString


@pytest.mark.parametrize("key", [event(27), event(118, modifiers=(17,))])
def test_native_escape_first_exits_rime_selection_while_toggle_discards_sentence(native, key):
    preview(native)
    native.candidateList = ["你"]
    dispatch(native, event(78, preedit="ni"))
    reply = dispatch(native, key)
    assert not reply["showCandidates"] and not reply["candidateList"]
    assert not {"compositionString", "compositionCursor", "commitString"} & reply.keys()
    if key.keyCode == KEYS["VK_ESCAPE"]:
        assert not native.spelling and native.translation_mode and native.draft.text == "吃饭"
        reply = dispatch(native, key)
    assert not native.draft.text and not native.spelling and not native.translation_mode
    assert not reply.get("commitString")


@pytest.mark.parametrize("mods", [(17,), CHORD])
@pytest.mark.parametrize("code", [118, 119, 121])
def test_native_shortcuts_preserve_ordinary_pinyin_during_composition(native, code, mods):
    dispatch(native, event(78, preedit="ni"))
    key = event(code, modifiers=mods)
    if code == 118 and mods == (17,):
        assert native.filterKeyDown(key) and native.onKeyDown(key)
        assert native.filterKeyDown(key) and native.onKeyDown(key)
        assert native.filterKeyUp(key) and native.onKeyUp(key)
    else:
        assert not native.filterKeyDown(key)
    assert native.spelling == "ni" and not native.translation_mode
    assert not native.draft.pending and "commitString" not in native.currentReply
    assert dispatch(native, event(32, selection="你"))["commitString"] == "你"


@pytest.mark.parametrize("after_filter", [False, True])
def test_focus_epoch_change_revokes_native_preview_even_on_same_hwnd(native, fake_focus, after_filter):
    target = fake_focus.InputTarget(12, 34, 12, True)
    native.current_target = lambda: target
    preview(native)
    key = event(121, modifiers=(17,))
    if after_filter:
        assert native.filterKeyDown(key)
    target = target._replace(epoch=target.epoch + 1)
    if not after_filter:
        assert native.filterKeyDown(key)
    assert native.onKeyDown(key)
    assert not native.currentReply.get("commitString")
    assert not native.translation_mode and not native.draft.text and not native.draft.pending
    if native.filterKeyUp(key):
        native.onKeyUp(key)
    assert "commitString" not in command(native, 10)
    assert "翻译模式" in command(native, 7)["showMessage"]["message"]


@pytest.fixture
def java_native(native, monkeypatch):
    """Production native code with no real window, registration or model."""
    name = "input_methods.mix_translation.java_preview"
    monkeypatch.setitem(sys.modules, "input_methods.mix_translation.protocol", protocol)
    monkeypatch.setitem(sys.modules, "input_methods.mix_translation.focus",
                        SimpleNamespace(current_target=lambda: native.current_target()))
    settings = dict(state="idle", target="en")
    control = SimpleNamespace(snapshot=lambda: settings.copy(),
                              LANGUAGES={"en": "英语", "ko": "韩语", "ja": "日语"},
                              open_settings=Mock(),
                              prepare=Mock(side_effect=RuntimeError("翻译服务不可用")))
    def save_language(code):
        settings.update(target=code)
        return settings.copy()
    control.save_language = Mock(side_effect=save_language)
    monkeypatch.setitem(sys.modules, "input_methods.mix_translation.mix_control", control)
    command_spec = importlib.util.spec_from_file_location("input_methods.mix_translation.ime_commands",
                                                        PLUGIN / "ime_commands.py")
    commands = importlib.util.module_from_spec(command_spec)
    monkeypatch.setitem(sys.modules, command_spec.name, commands)
    command_spec.loader.exec_module(commands)
    spec = importlib.util.spec_from_file_location(name, PLUGIN / "java_preview.py")
    java = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, java)
    spec.loader.exec_module(java)
    workers, thread = [], java.Thread

    def track(*args, **kwargs):
        worker = thread(*args, **kwargs)
        workers.append(worker)
        return worker

    monkeypatch.setattr(java, "Thread", track)
    tmp_path = PLUGIN.parents[1] / ".test-tmp" / str(uuid4())
    tmp_path.mkdir(parents=True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    native._offline_fixture = False
    data = dict(url="http://127.0.0.1:17655", instance_id="b9c9b93e-974b-4cce-a6c4-90b5ffa2fe62",
                model="deepseek", native_language="zh-CN", session_id="sim-user")
    path = tmp_path / "java-session.json"
    path.write_text(json.dumps(data), "utf-8")
    try:
        yield SimpleNamespace(service=native, java=java, data=data, path=path,
                              control=control, settings=settings, commands=commands)
    finally:
        native._invalidate()
        for worker in workers:
            worker.join(3)
        path.unlink(missing_ok=True)
        tmp_path.rmdir()


@pytest.mark.parametrize("class_name", ["Qt6QWindowIcon", "Edit", "RichEdit20W"])
def test_native_shortcut_starts_the_bound_java_session_in_same_process_editors(java_native, fake_focus, class_name):
    ime = java_native.service
    target = fake_focus.input_target(12, 34, 12, class_name, 0, 34)
    ime.current_target = lambda: target
    assert dispatch(ime, event(32, selection="普通"))["commitString"] == "普通"
    assert "DeepSeek" in dispatch(ime, event(118, modifiers=(17,)))["showMessage"]["message"]
    assert ime.translation_mode and ime._session.session_id == java_native.data["session_id"]
    assert "commitString" not in dispatch(ime, event(32, selection="暂存"))
    assert ime.draft.text == "暂存"
    assert "commitString" not in dispatch(ime, event(27))
    assert not ime.translation_mode and not ime.draft.text


@pytest.mark.parametrize("patch", [
    None, {"url": "http://127.0.0.1:80/path"}, {"url": "http://127.0.0.1:80@other"}, {"url": "file:///x"},
    {"url": "http://localhost:8888"}, {"url": "http://127.0.0.1:0"}, {"url": "http://127.0.0.1:65536"},
    {"instance_id": "not-a-uuid"}, {"session_id": " "}, {"native_language": "und"},
    {"model": "stub"}, {"_offline_fixture": True},
])
def test_java_unbound_never_falls_back_or_issues_a_request(java_native, monkeypatch, patch):
    t = java_native
    if patch is None:
        t.path.unlink()
    else:
        t.path.write_text(json.dumps(dict(t.data, **patch)), "utf-8")
    http = Mock()
    monkeypatch.setattr(t.java, "_http", http)
    assert "快捷翻译 · 英语" in command(t.service, 7)["showMessage"]["message"]
    assert t.service.translation_mode
    assert "commitString" not in dispatch(t.service, event(32, selection="普通"))
    assert "commitString" not in command(t.service, 8)
    with pytest.raises(ValueError):
        t.service._pending.future.result(timeout=2)
    assert "commitString" not in command(t.service, 10)
    assert t.service.draft.text == "普通" and not t.service.draft.pending
    dispatch(t.service, event(27))
    assert dispatch(t.service, event(32, selection="普通"))["commitString"] == "普通"
    http.assert_not_called()


def _proposal(request, text="召し上がれ！"):
    payload = request["payload"]
    return protocol.new_event("draft.proposed", request["session_id"], request["request_id"], {
        "draft_id": payload["draft_id"], "draft_version": payload["draft_version"],
        "original_text_sha256": payload["original_text_sha256"], "status": "ready",
        "translated_text": text, "context_version": 7, "evidence_message_ids": ["message-7"],
        "target": {"author_hint": "Yuki", "message_id": "message-7", "language": "ja"},
    })


@pytest.fixture
def preview_worker(java_native, monkeypatch):
    t = java_native
    t.entered, t.release, t.calls = Event(), Event(), []
    t.reply = _proposal
    t.health = dict(status="ok", schema_version="1.0", instance_id=t.data["instance_id"])

    def http(port, path, timeout, body=None):
        t.calls.append(path)
        if path == "/health":
            return t.health
        assert port == 17655 and path == "/events"
        t.request = protocol.validate_event(json.loads(body))
        t.entered.set()
        if not t.release.wait(3):
            raise RuntimeError
        return t.reply(t.request)

    monkeypatch.setattr(t.java, "_http", http)
    assert "DeepSeek" in command(t.service, 7)["showMessage"]["message"]
    assert "commitString" not in dispatch(t.service, event(32, selection="吃饭愉快！"))
    assert not t.calls
    try:
        yield t
    finally:
        t.release.set()


def _start_preview(t):
    assert "正在翻译" in command(t.service, 8)["showMessage"]["message"]
    assert t.entered.wait(2)
    return t.service._pending


def test_no_manual_bypass_when_native_window_unavailable(preview_worker):
    t = preview_worker
    pending = _start_preview(t)
    assert t.request["session_id"] == "sim-user"
    assert t.request["payload"]["original_text"] == "吃饭愉快！"
    assert "正在翻译" in command(t.service, 8)["showMessage"]["message"]
    assert "commitString" not in command(t.service, 10)
    t.release.set()
    assert pending.future.result(timeout=2) == "召し上がれ！"
    assert not t.service.draft.pending
    assert "commitString" not in command(t.service, 8)
    assert not t.service.draft.pending
    assert "commitString" not in command(t.service, 10)
    assert t.calls == ["/health", "/events"]


@pytest.fixture
def auto_preview(preview_worker, monkeypatch):
    t = preview_worker
    t.shown, t.dismissed, t.render, t.frames = Event(), Event(), Event(), []

    def window(message, editor, stopped, active, shown, duration):
        t.frames.append((message, duration))
        if t.render.wait(2) and active():
            shown()
            t.shown.set()
            stopped.wait(3)
        t.dismissed.set()

    prefix = "input_methods.mix_translation."
    monkeypatch.setitem(sys.modules, prefix + "focus", SimpleNamespace(
        current_target=lambda: t.service.current_target()))
    monkeypatch.setitem(sys.modules, prefix + "preview_window", SimpleNamespace(show_preview=window))
    try:
        yield t
    finally:
        t.render.set()
        t.service._invalidate()


def test_one_f8_auto_displays_target_and_translation_before_one_f10(auto_preview):
    t = auto_preview
    pending = _start_preview(t)
    t.release.set()
    assert pending.future.result(timeout=2) == "召し上がれ！"
    assert "commitString" not in command(t.service, 10)
    t.render.set()
    assert t.shown.wait(2)
    assert "回复 Yuki  ·  日语\n召し上がれ！" in t.frames[0][0]
    assert t.frames[0][1] == 30
    assert not t.service.draft.pending
    assert command(t.service, 10)["commitString"] == "召し上がれ！"
    assert t.dismissed.wait(2)
    assert "commitString" not in command(t.service, 10)
    assert t.calls == ["/health", "/events"]


def test_confirmation_rechecks_visibility_after_reading_worker_result(auto_preview, monkeypatch):
    t = auto_preview
    pending = _start_preview(t)
    t.render.set()
    t.release.set()
    assert t.shown.wait(2)
    original = pending.result

    def close_during_read():
        result = original()
        pending.cancel()
        return result

    monkeypatch.setattr(pending, "result", close_during_read)
    assert "commitString" not in command(t.service, 10)
    assert pending.stopped.is_set() and not t.service.draft.pending
    assert t.service.draft.text == "吃饭愉快！"


@pytest.mark.parametrize("reason", ["edit", "focus", "binding", "esc", "timeout"])
def test_visible_preview_never_survives_invalidations(auto_preview, reason, monkeypatch):
    t = auto_preview
    pending = _start_preview(t)
    t.render.set()
    t.release.set()
    assert t.shown.wait(2)
    if reason == "edit":
        dispatch(t.service, event(8))
    elif reason == "focus":
        t.service.current_target = lambda: None
    elif reason == "binding":
        t.path.unlink()
    elif reason == "esc":
        dispatch(t.service, event(27))
    else:
        monkeypatch.setattr(t.java, "monotonic", lambda: pending.shown_until)
    assert "commitString" not in command(t.service, 10)
    assert not pending.visible()


@pytest.mark.parametrize("empty", [True, False])
def test_auto_preview_ambiguity_and_failure_never_allow_confirmation(auto_preview, empty):
    t = auto_preview
    def ambiguous(request):
        reply = _proposal(request)
        data = reply["payload"]
        data.update(status="needs_selection", candidates=[] if empty else [data["target"]],
                    target=None, translated_text=None)
        return reply
    t.reply = ambiguous
    pending = _start_preview(t)
    t.render.set()
    t.release.set()
    assert t.shown.wait(2)
    assert "对象不明确" in t.frames[0][0]
    if empty:
        assert "选择快译语言" in t.frames[0][0]
    assert not pending.visible() and "commitString" not in command(t.service, 10)
    assert t.service.draft.text == "吃饭愉快！"


@pytest.mark.parametrize("action", ["edit", "preedit", "escape", "focus", "deactivate", "unbind"])
def test_java_revokes_late_response_after_edit_or_focus_loss(preview_worker, action):
    t = preview_worker
    pending = _start_preview(t)
    if action == "edit":
        dispatch(t.service, event(8))
    elif action == "preedit":
        dispatch(t.service, event(78, preedit="ni"))
    elif action == "escape":
        dispatch(t.service, event(27))
    elif action == "focus":
        t.service.current_target = lambda: None
    elif action == "deactivate":
        t.service.onDeactivate()
    else:
        t.path.unlink()
    t.release.set()
    pending.future.result(timeout=2)
    assert "commitString" not in command(t.service, 10)
    assert pending.stopped.is_set() and not t.service.draft.pending


def test_java_wrong_instance_never_posts_draft(preview_worker):
    t = preview_worker
    t.health["instance_id"] = "replaced"
    command(t.service, 8)
    with pytest.raises(ValueError):
        t.service._pending.future.result(timeout=2)
    assert "失败" in command(t.service, 8)["showMessage"]["message"]
    assert "commitString" not in command(t.service, 10)
    assert t.calls == ["/health"] and not t.service.draft.pending


def test_java_overload_rejects_instead_of_waiting_or_queuing(preview_worker):
    t = preview_worker
    first = _start_preview(t)
    second = t.java.Preview(t.service._session, t.service.draft)
    try:
        with pytest.raises(ValueError, match="busy"):
            t.java.Preview(t.service._session, t.service.draft)
    finally:
        t.release.set()
        assert first.future.result(timeout=2) == second.future.result(timeout=2)


def test_java_cancel_while_checking_health_does_not_disclose_draft(preview_worker, monkeypatch):
    t = preview_worker
    def http(port, path, timeout, body=None):
        t.calls.append(path)
        t.entered.set()
        t.release.wait(3)
        return t.health
    monkeypatch.setattr(t.java, "_http", http)
    pending = _start_preview(t)
    dispatch(t.service, event(27))
    t.release.set()
    with pytest.raises(ValueError):
        pending.future.result(timeout=2)
    assert t.calls == ["/health"]


def test_native_displays_the_exact_proposed_text_including_literal_shortcuts(auto_preview):
    t = auto_preview
    text = "Press Ctrl+Alt+F8"
    t.reply = lambda request: _proposal(request, text)
    pending = _start_preview(t)
    t.release.set()
    assert pending.future.result(timeout=2) == text
    t.render.set()
    assert t.shown.wait(2) and text in t.frames[0][0]
    assert command(t.service, 10)["commitString"] == text


@pytest.mark.parametrize("field", ["session_id", "request_id", "draft_id", "draft_version",
                                   "original_text_sha256", "translated_text", "target", "context_version"])
def test_java_foreign_or_malformed_proposal_never_authorizes_confirmation(preview_worker, field):
    t = preview_worker

    def wrong(request):
        reply = _proposal(request)
        where = reply if field in ("session_id", "request_id") else reply["payload"]
        where[field] = {"translated_text": "a\nb", "target": dict(where.get("target", {}), language="und"),
                        "draft_version": 42, "original_text_sha256": "0" * 64,
                        "context_version": -1}.get(field, "different")
        return reply

    t.reply = wrong
    pending = _start_preview(t)
    t.release.set()
    with pytest.raises(ValueError):
        pending.future.result(timeout=2)
    assert "失败" in command(t.service, 8)["showMessage"]["message"]
    assert "commitString" not in command(t.service, 10)


@pytest.mark.parametrize("action", ["clock", "session", "selection", "deadline"])
def test_java_rejects_expired_preview_changed_session_or_ambiguity(auto_preview, monkeypatch, action):
    t, now = auto_preview, 100.0
    monkeypatch.setattr(t.java, "monotonic", lambda: now)
    draft = t.service.draft
    monkeypatch.setattr(draft, "_clock", lambda: now)
    if action == "selection":
        def ambiguous(request):
            reply = _proposal(request)
            data = reply["payload"]
            data.update(status="needs_selection", candidates=[data["target"]], target=None, translated_text=None)
            return reply

        t.reply = ambiguous
    pending = _start_preview(t)
    t.release.set()
    pending.future.result(timeout=2)
    if action == "deadline":
        now += 36
    t.render.set()
    if action != "deadline":
        assert t.shown.wait(2)
        assert ("对象不明确" if action == "selection" else "召し上がれ！") in t.frames[0][0]
    if action == "clock":
        now += 30
    if action == "session":
        t.path.write_text(json.dumps(dict(t.data, session_id="new-session")), "utf-8")
    assert "commitString" not in command(t.service, 10)
    assert not draft.pending and draft.text == "吃饭愉快！"

@pytest.fixture
def cold_ime(java_native, monkeypatch):
    t = java_native
    t.path.unlink()
    t.primed, t.ready, t.shown, t.allow_response = Event(), Event(), Event(), Event()
    t.calls, t.messages, t.requests = [], [], []
    t.data["session_id"] = "quick-" + t.data["instance_id"]

    def prepare():
        t.primed.set()
        if not t.ready.wait(3):
            raise RuntimeError("启动超时")
        return t.control.snapshot()

    def publish():
        t.path.write_text(json.dumps(t.data), "utf-8")
        t.settings.update(state="ready", instance_id=t.data["instance_id"])
        t.ready.set()

    def window(message, editor, stopped, active, shown, duration):
        if active():
            t.messages.append(message)
            shown()
            t.shown.set()
            stopped.wait(3)

    def quick(request):
        reply = _proposal(request, "Good night!")
        reply["payload"].update(context_version=0, evidence_message_ids=[], target=dict(
            message_id=None, author_hint=None, language="en"))
        return reply

    def http(port, path, timeout, body=None):
        t.calls.append(path)
        if path == "/health":
            return dict(status="ok", schema_version="1.0", instance_id=t.data["instance_id"])
        assert path == "/events"
        request = protocol.validate_event(json.loads(body))
        t.requests.append(request)
        return t.reply(request)

    t.control.prepare, t.publish, t.reply = prepare, publish, quick
    monkeypatch.setattr(t.java, "_http", http)
    monkeypatch.setitem(sys.modules, "input_methods.mix_translation.preview_window",
                        SimpleNamespace(show_preview=window))
    try:
        yield t
    finally:
        t.service._invalidate()
        t.ready.set()
        t.allow_response.set()


def start_cold(t):
    assert "commitString" in dispatch(t.service, event(32, selection="普通"))
    assert not t.primed.is_set() and not t.calls
    assert "快捷翻译 · 英语" in command(t.service, 7)["showMessage"]["message"]
    assert t.primed.wait(1) and not t.calls
    assert "commitString" not in dispatch(t.service, event(32, selection="晚安"))
    assert "正在启动" in command(t.service, 8)["showMessage"]["message"]
    pending = t.service._pending
    assert pending and not pending.future.done() and not t.calls
    return pending


def test_cold_prepare_uses_one_explicit_request_and_one_manual_commit(cold_ime):
    t = cold_ime
    pending = start_cold(t)
    command(t.service, 8)
    assert t.service._pending is pending
    assert "commitString" not in command(t.service, 10)
    t.publish()
    assert t.shown.wait(2)
    assert "快捷翻译 · 英语\nGood night!" in t.messages[0]
    assert "回复" not in t.messages[0] and "未知玩家" not in t.messages[0]
    assert len(t.requests) == 1 and t.requests[0]["session_id"] == t.data["session_id"]
    payload = t.requests[0]["payload"]
    assert payload["original_text"] == "晚安"
    assert payload["explicit_target"] == dict(message_id=None, language="en")
    assert command(t.service, 10)["commitString"] == "Good night!"
    assert "commitString" not in command(t.service, 10)
    assert not t.service.translation_mode and not t.service.draft.text


@pytest.mark.parametrize("action", ["escape", "edit", "focus", "reset"])
def test_cold_cancellation_prevents_not_yet_sent_drafts(cold_ime, action):
    t = cold_ime
    pending = start_cold(t)
    if action == "escape":
        dispatch(t.service, event(27))
    elif action == "edit":
        dispatch(t.service, event(8))
    elif action == "focus":
        t.service.current_target = lambda: None
    else:
        t.service.onDeactivate()
    t.publish()
    with pytest.raises(ValueError):
        pending.future.result(timeout=2)
    assert not t.calls and not t.messages
    assert "commitString" not in command(t.service, 10)


@pytest.mark.parametrize("patch", [
    {"context_version": 1}, {"evidence_message_ids": ["chat-1"]},
    {"target": {"author_hint": "Mia", "message_id": None, "language": "en"}},
    {"target": {"author_hint": None, "message_id": "chat-1", "language": "en"}},
    {"target": {"author_hint": None, "message_id": None, "language": "ja"}},
])
def test_quick_context_or_language_mismatch_never_authorizes_confirmation(cold_ime, patch):
    t = cold_ime
    normal = t.reply

    def bad(request):
        reply = normal(request)
        reply["payload"].update(patch)
        return reply

    t.reply = bad
    pending = start_cold(t)
    t.publish()
    with pytest.raises(ValueError):
        pending.future.result(timeout=2)
    assert "commitString" not in command(t.service, 10)
    assert t.service.draft.text == "晚安"

def type_command(service, text):
    for char in text:
        code = 0xBF if char == "/" else ord(char.upper())
        key = event(code, modifiers=(16,) if char.isupper() else ())
        key.charCode = ord(char)
        reply = dispatch(service, key)
        assert "commitString" not in reply
    return reply["showMessage"]["message"]


@pytest.mark.parametrize("alias, language", [
    ("ko", "ko"), ("kor", "ko"), ("Kr", "ko"), ("ja", "ja"),
    ("jan", "ja"), ("JPN", "ja"), ("Jp", "ja"), ("en", "en"), ("eng", "en"),
    ("1", "en"), ("2", "ja"), ("3", "ko"),
])
def test_aliases_are_consumed_before_rime_and_preserve_hash(java_native, alias, language):
    t = java_native
    command(t.service, 7)
    dispatch(t.service, event(32, selection="晚安"))
    draft = t.service.draft
    original = draft.original_text_sha256, draft.version
    t.service.processKey = Mock(side_effect=AssertionError("command reached Rime"))
    result = type_command(t.service, "/U " + alias + ("" if alias.isnumeric() else " "))
    assert "已切换到" + t.control.LANGUAGES[language] in result
    assert draft.text == "晚安" and original == (draft.original_text_sha256, draft.version)
    assert t.service._language == language and not t.service._command_text
    t.commands._actions.join()
    t.control.save_language.assert_called_once_with(language)
    assert t.settings["target"] == language


def test_command_edit_escape_unknown_and_literal_slash(java_native):
    t, ime = java_native, java_native.service
    assert dispatch(ime, event(47, selection="/"))["commitString"] == "/"
    command(ime, 7)
    dispatch(ime, event(32, selection="晚安"))
    assert "3 韩语" in type_command(ime, "/u ")
    type_command(ime, "jx")
    dispatch(ime, event(8))
    assert "日语" in type_command(ime, "an ")
    assert "命令无效" in type_command(ime, "/u de ")
    type_command(ime, "/u ko")
    dispatch(ime, event(27))
    assert ime.translation_mode and not ime._command_text and ime._language == "ja"
    t.commands._actions.join()
    t.control.save_language.assert_called_once_with("ja")
    type_command(ime, "//")
    assert ime.draft.text == "晚安/" and not ime._command_text
    dispatch(ime, event(78, preedit="ni"))
    dispatch(ime, event(47, preedit="ni/"))
    assert ime.spelling == "ni/" and not ime._command_text


def test_only_empty_sentence_can_open_settings(java_native):
    t, ime = java_native, java_native.service
    command(ime, 7)
    dispatch(ime, event(32, selection="晚安"))
    assert "请先确认或取消" in type_command(ime, "/settings ")
    assert ime.translation_mode and ime.draft.text == "晚安"
    t.control.open_settings.assert_not_called()
    dispatch(ime, event(8))
    dispatch(ime, event(8))
    assert "打开 Mix 设置" in type_command(ime, "/settings ")
    assert not ime.translation_mode
    t.commands._actions.join()
    t.control.open_settings.assert_called_once_with()


def test_language_save_failure_never_claims_it_was_persisted(java_native, monkeypatch):
    t = java_native
    t.control.save_language.side_effect = RuntimeError("unavailable")
    notices, done = [], Event()

    def notify(message, editor, stopped):
        notices.append(message)
        done.set()

    monkeypatch.setattr(t.commands, "_toast", notify)
    command(t.service, 7)
    assert "已保存" not in type_command(t.service, "/u jan ")
    assert done.wait(2) and "未保存" in notices[-1]
    assert t.settings["target"] == "en"


def test_old_english_response_cannot_replace_japanese_or_korean(cold_ime, monkeypatch):
    t, ime = cold_ime, cold_ime.service
    monkeypatch.setattr(t.commands, "_toast", lambda *args: None)
    sent = Event()
    normal = t.reply

    def reply(request):
        expected = request["payload"]["explicit_target"]["language"]
        proposal = normal(request)
        if expected == "en":
            sent.set()
            assert t.allow_response.wait(3)
        else:
            proposal["payload"]["target"]["language"] = expected
            proposal["payload"]["translated_text"] = {"ja": "おやすみなさい", "ko": "잘 자요!"}[expected]
        return proposal

    t.reply = reply
    english = start_cold(t)
    t.publish()
    assert sent.wait(2)
    for alias, expected in [("jan", "おやすみなさい"), ("kor", "잘 자요!")]:
        t.shown.clear()
        type_command(ime, "/u " + alias + " ")
        assert "commitString" not in command(ime, 10)
        assert ime.draft.text == "晚安" and english.stopped.is_set()
        command(ime, 8)
        assert t.shown.wait(2) and expected in t.messages[-1]
    t.allow_response.set()
    assert english.future.result(timeout=2) == "Good night!"
    assert all("Good night!" not in frame for frame in t.messages)
    assert command(ime, 10)["commitString"] == "잘 자요!"
    assert [r["payload"]["original_text"] for r in t.requests] == ["晚安"] * 3
    t.commands._actions.join()
    assert t.settings["target"] == "ko"
    assert "快捷翻译 · 韩语" in command(ime, 7)["showMessage"]["message"]

def test_custom_shortcuts_and_visible_labels_use_the_same_sentence_mapping(cold_ime):
    t, ime = cold_ime, cold_ime.service
    t.settings["hotkeys"] = dict(toggle="Ctrl+Alt+P", preview="Ctrl+Alt+F9", confirm="Ctrl+Shift+F11")
    assert not ime.filterKeyDown(event(118, modifiers=(17,)))
    assert not ime.filterKeyDown(event(80, modifiers=(17,)))
    assert not ime.filterKeyDown(event(80, modifiers=(17, 18, 16)))
    assert not ime.filterKeyDown(event(120, modifiers=(17, 18)))
    trigger = event(80, modifiers=(17, 18))
    assert ime.filterKeyDown(trigger)
    # A different client saves new preferences after the filter and before
    # the edit session. This physical key must keep its original meaning.
    t.settings["hotkeys"] = dict(toggle="Ctrl+F7", preview="Ctrl+F8", confirm="Ctrl+F10")
    assert ime.onKeyDown(trigger) and ime.translation_mode
    assert "Ctrl+Alt+F9" in ime.currentReply["showMessage"]["message"]
    assert ime.filterKeyDown(trigger) and ime.onKeyDown(trigger) and ime.translation_mode
    assert ime.filterKeyUp(trigger) and ime.onKeyUp(trigger)
    dispatch(ime, event(32, selection="晚安"))
    assert "Ctrl+Alt+F9" in dispatch(ime, event(13))["showMessage"]["message"]
    command(ime, 8)
    assert not t.requests and not ime._pending
    dispatch(ime, event(120, modifiers=(17, 18)))
    t.publish()
    assert t.shown.wait(2)
    assert "Ctrl+Shift+F11" in t.messages[-1] and "Ctrl+F10" not in t.messages[-1]
    confirm = event(122, modifiers=(17, 16))
    assert dispatch(ime, confirm, release=False)["commitString"] == "Good night!"
    assert "commitString" not in dispatch(ime, confirm)
    assert not ime.filterKeyDown(trigger)
    assert "Ctrl+F8" in command(ime, 7)["showMessage"]["message"]


def test_wrong_modifiers_never_activate_or_confirm_and_raw_chords_are_preserved(native):
    assert not native.filterKeyDown(event(118, modifiers=(17, 18)))
    assert not native.translation_mode
    command(native, 7)
    text = "Ctrl+Alt+O"
    assert text in dispatch(native, event(32, selection=text))["showMessage"]["message"]
    command(native, 8)
    assert native.draft.pending
    assert "commitString" not in dispatch(native, event(121, modifiers=(17, 18)))
    assert not native.draft.pending
    assert "commitString" not in command(native, 10)

@pytest.fixture
def smart_ime(cold_ime):
    t = cold_ime
    t.publish()
    t.smart = dict(active=True, paused=False, selecting=False, hwnd=1, pid=123,
                   instance_id=t.data["instance_id"], session_id="smart-fixture")
    t.settings["smart"] = t.smart
    t.quick = t.reply
    t.reply = _proposal
    return t


@pytest.mark.parametrize("quick, label, kind", [
    (False, "智能回复 · 自动判断", "smart"),
    (True, "快捷翻译 · 英语", "quick"),
])
def test_draft_and_candidates_share_the_sentence_mode(smart_ime, monkeypatch, quick, label, kind):
    t, ime = smart_ime, smart_ime.service
    hud = Mock()
    hud.notice.return_value = False  # Expose draft status via the PIME reply.
    hud.show_candidates.return_value = True
    monkeypatch.setitem(sys.modules, "input_methods.mix_translation.candidate_window",
                        SimpleNamespace(get_hud=lambda: hud))
    command(ime, 7)
    if quick:
        type_command(ime, "/u quick ")
    # A setting changed by another client must not relabel this in-flight draft.
    t.settings["target"] = "ko"
    selected = dispatch(ime, event(32, selection="晚安"))
    assert selected["showMessage"]["message"].startswith(label + "  ·  暂存  晚安")
    ime.candidateList = ["你"]
    spelling = dispatch(ime, event(78, preedit="ni"))
    assert not spelling["showCandidates"] and "compositionString" not in spelling
    row = hud.show_candidates.call_args.kwargs
    assert (row["badge"], row["badge_kind"], row["draft_text"]) == (label, kind, "晚安")
    assert not t.requests


@pytest.mark.parametrize("change", [
    {"hwnd": 2}, {"pid": 321}, {"instance_id": "replaced"}, {"active": False},
    {"selecting": True}, {"paused": True}, {"session_id": "quick-unrelated"},
])
def test_smart_scope_cannot_cross_editor_instance_or_renewed_selection(smart_ime, change):
    t, ime = smart_ime, smart_ime.service
    t.smart.update(change)
    t.reply = t.quick
    assert "快捷翻译 · 英语" in command(ime, 7)["showMessage"]["message"]
    dispatch(ime, event(32, selection="晚安"))
    type_command(ime, "/u auto ")
    assert not ime._smart and not t.requests
    command(ime, 8)
    assert t.shown.wait(2) and "快捷翻译 · 英语" in t.messages[-1]
    assert t.requests[-1]["session_id"] == t.data["session_id"]


@pytest.mark.parametrize("change", [
    {"paused": True}, {"active": False}, {"selecting": True}, {"pid": 500},
    {"instance_id": "replaced"}, {"session_id": "smart-new"},
])
def test_smart_change_revokes_pending_confirmation_and_requires_explicit_mode(smart_ime, change):
    t, ime = smart_ime, smart_ime.service
    assert "智能回复 · 自动判断" in command(ime, 7)["showMessage"]["message"]
    dispatch(ime, event(32, selection="晚安"))
    command(ime, 8)
    assert t.shown.wait(2) and "回复 Yuki" in t.messages[-1]
    assert t.requests[-1]["session_id"] == "smart-fixture"
    assert t.requests[-1]["payload"]["explicit_target"] is None
    t.smart.update(change)
    assert "commitString" not in command(ime, 10)
    assert "暂停或改变" in command(ime, 8)["showMessage"]["message"]
    assert len(t.requests) == 1 and ime.draft.text == "晚安"
    t.shown.clear()
    type_command(ime, "/u quick ")
    t.reply = t.quick
    command(ime, 8)
    assert t.shown.wait(2) and "快捷翻译" in t.messages[-1]
    assert command(ime, 10)["commitString"] == "Good night!"


def test_smart_auto_and_quick_are_sentence_local(smart_ime):
    t, ime = smart_ime, smart_ime.service
    command(ime, 7)
    dispatch(ime, event(32, selection="晚安"))
    type_command(ime, "/u quick ")
    assert not ime._smart and ime._language == "en"
    type_command(ime, "/u auto ")
    assert ime._smart == "smart-fixture" and not ime._language
    type_command(ime, "/u quick ")
    t.reply = t.quick
    command(ime, 8)
    assert t.shown.wait(2)
    assert command(ime, 10)["commitString"] == "Good night!"
    assert "智能回复 · 自动判断" in command(ime, 7)["showMessage"]["message"]
    t.control.save_language.assert_not_called()


def test_ambiguous_reply_needs_a_new_explicit_preview(smart_ime):
    t, ime = smart_ime, smart_ime.service

    def ambiguous(request):
        row = _proposal(request)
        payload = row["payload"]
        payload.update(status="needs_selection", translated_text=None, candidates=[
            dict(message_id="message-1", author_hint="Mia", language="en"), payload["target"]], target=None)
        return row

    t.reply = ambiguous
    command(ime, 7)
    dispatch(ime, event(32, selection="好"))
    command(ime, 8)
    assert t.shown.wait(2)
    assert "Mia" in t.messages[-1] and "Yuki" in t.messages[-1]
    assert "commitString" not in command(ime, 10)
    assert "Mia" in dispatch(ime, event(9))["showMessage"]["message"]
    assert "Yuki" in dispatch(ime, event(50))["showMessage"]["message"]
    assert "commitString" not in command(ime, 10) and ime.draft.text == "好"
    # Confirmation alone cannot discard a choice or authorize its translation.
    assert ime._selection[ime._chosen].message_id == "message-7"
    assert ime.draft.text == "好"
    t.reply = lambda req: _proposal(req, "わかった。")
    t.shown.clear()
    command(ime, 8)
    assert t.shown.wait(2)
    assert t.requests[-1]["payload"]["explicit_target"] == dict(message_id="message-7", language=None)
    assert len(t.requests) == 2 and t.requests[-1]["request_id"] != t.requests[-2]["request_id"]
    assert command(ime, 10)["commitString"] == "わかった。"


def test_blocked_feed_explains_why_this_sentence_is_quick(smart_ime):
    t = smart_ime
    t.smart.update(state="blocked", paused=True)
    banner = command(t.service, 7)["showMessage"]["message"]
    assert "公屏被遮挡，已暂停" in banner and "快捷翻译 · 英语" in banner


def test_held_escape_cannot_cancel_both_an_inner_choice_and_the_draft(java_native):
    ime = java_native.service
    command(ime, 7)
    dispatch(ime, event(32, selection="晚安"))
    type_command(ime, "/u ")
    dispatch(ime, event(27), release=False)
    dispatch(ime, event(27))
    assert not ime._command_text and ime.translation_mode and ime.draft.text == "晚安"
    dispatch(ime, event(27))
    assert not ime.translation_mode and not ime.draft.text
