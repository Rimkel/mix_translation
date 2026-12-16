"""Local Win32 candidate display must never prevent native TSF fallback."""
import ctypes as ct
from ctypes import wintypes as wt
import os
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from interaction.ime.pime import candidate_window as windows, focus, gdiplus_hud


@pytest.mark.skipif(os.name != "nt", reason="Win32")
def test_missing_caret_does_not_call_back_into_waiting_editor(monkeypatch):
    # Model an app whose UI thread is waiting on the synchronous PIME RPC.
    # Its private hidden window is deliberately not pumping messages.
    ready, replied = threading.Event(), threading.Event()
    user = ct.WinDLL("user32", use_last_error=True)
    user.CreateWindowExW.restype = wt.HWND
    owner = SimpleNamespace(hwnd=None, received=False)

    def editor():
        hwnd = user.CreateWindowExW(0, "STATIC", "Mix test", 0x80000000,
                                    0, 0, 1, 1, None, None, None, None)
        owner.hwnd = hwnd
        ready.set()
        owner.received = replied.wait(0.75)
        user.DestroyWindow(wt.HWND(hwnd))

    # Older builds queried the real UIA focused element after MSAA. Never
    # allow an isolated test to do that, even if the old code returns.
    monkeypatch.setattr(gdiplus_hud, "_uia_caret", lambda hwnd: None, raising=False)
    thread = threading.Thread(target=editor)
    thread.start()
    try:
        assert ready.wait(2) and owner.hwnd
        assert gdiplus_hud.caret_anchor(owner.hwnd, owner.hwnd) is None
    finally:
        replied.set()
        thread.join(2)
    assert owner.received


@pytest.fixture
def renderer(monkeypatch):
    hud = windows.CandidateHud()
    hud._started = True
    user, surface = MagicMock(), MagicMock()
    surface.__enter__.return_value = surface
    surface.present.return_value = True
    parent = wt.HWND(18)
    editor = focus.InputTarget(10, 20, 30, True, 4)
    monkeypatch.setattr(windows, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(focus, "current_target", lambda: editor)
    monkeypatch.setattr(hud, "can_anchor", lambda editor: (1, 2, 3))
    monkeypatch.setattr(windows, "monitor_metrics", lambda hwnd: (wt.RECT(0, 0, 900, 720), 1))
    monkeypatch.setattr(windows, "place_near_caret", lambda *args, **kw: (12, 34))
    monkeypatch.setattr(windows, "render_candidate_surface", lambda **kw: surface)
    monkeypatch.setattr(hud, "_poke", lambda: hud._render(user, parent) or True)

    def show():
        return hud.show_candidates(editor=editor, candidates=["你", "呢"],
                                   cursor=0, preedit="ni", badge="Mix")

    return SimpleNamespace(hud=hud, editor=editor, surface=surface, user=user, parent=parent, show=show)


@pytest.mark.parametrize("failure", ["post", "timeout", "paint", "present", "hidden", "focus"])
def test_unconfirmed_render_keeps_pime_enabled(renderer, monkeypatch, failure):
    r = renderer
    if failure in ("post", "timeout"):
        monkeypatch.setattr(r.hud, "_poke", lambda: failure == "timeout")
    elif failure == "paint":
        r.surface.__enter__.side_effect = OSError("GDI unavailable")
    elif failure == "present":
        r.surface.present.return_value = False
    elif failure == "hidden":
        r.user.IsWindowVisible.return_value = False
    else:
        monkeypatch.setattr(focus, "current_target", lambda: r.editor._replace(epoch=5))
    assert not r.show()
    assert r.hud._frame is None
    r.hud._render(r.user, r.parent)
    r.user.ShowWindow.assert_called_with(r.parent, windows._SW_HIDE)
    if failure in ("post", "timeout", "focus"):
        r.surface.present.assert_not_called()


def test_losing_focus_hides_visible_candidates_without_waiting_for_another_key(renderer, monkeypatch):
    r = renderer
    assert r.show()
    r.surface.present.assert_called_once_with(r.parent.value, 12, 34)
    monkeypatch.setattr(focus, "current_target", lambda: None)
    r.hud._check_focus(r.user, r.parent)
    assert r.hud._frame is None
    r.user.ShowWindow.assert_called_with(r.parent, windows._SW_HIDE)
