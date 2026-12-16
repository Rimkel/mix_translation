"""Local Win32 candidate display must never prevent native TSF fallback."""
import ctypes as ct
from ctypes import wintypes as wt
import os
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from interaction.ime.pime import candidate_window as windows, caret_geometry, focus, gdiplus_hud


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
    hud._tid = 123
    user, surface = MagicMock(), MagicMock()
    surface.width, surface.height = 540, 90
    surface.__enter__.return_value = surface
    surface.present.return_value = True
    parent = wt.HWND(18)
    editor = focus.InputTarget(10, 20, 30, True, 4)
    monkeypatch.setattr(windows, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(focus, "current_target", lambda: editor)
    monkeypatch.setattr(windows, "editor_anchor", lambda editor: ((1, 2, 3), False))
    monkeypatch.setattr(windows, "monitor_metrics", lambda hwnd, anchor: (wt.RECT(0, 0, 900, 720), 1))
    monkeypatch.setattr(windows, "place_near_caret", lambda *args, **kw: (12, 34))
    monkeypatch.setattr(windows, "render_candidate_surface", lambda **kw: surface)
    monkeypatch.setattr(hud, "_poke", lambda: hud._render(user, parent) or True)

    def show():
        return hud.show_candidates(editor=editor, candidates=["你", "呢"],
                                   cursor=0, preedit="ni", badge="Mix")

    return SimpleNamespace(hud=hud, editor=editor, surface=surface, user=user, parent=parent, show=show)


def test_key_during_prepare_waits_for_first_paint_without_posting_to_missing_queue(renderer, monkeypatch):
    r = renderer
    r.hud._tid = None
    poke = MagicMock(return_value=False)
    monkeypatch.setattr(r.hud, "_poke", poke)
    frame = windows._Frame(r.editor, {"candidates": ("你",)})
    # Deterministically finish window creation when _show starts waiting.
    def complete_startup(timeout):
        assert not frame.visible and timeout <= 0.012
        r.hud._tid = 123
        r.hud._render(r.user, r.parent)
        return frame.done.is_set()

    monkeypatch.setattr(frame.done, "wait", complete_startup)
    assert r.hud._show(frame)
    poke.assert_not_called()
    r.surface.present.assert_called_once()


def test_failed_window_start_releases_waiter_and_allows_retry(renderer, monkeypatch):
    r = renderer
    r.hud._tid = None
    frame = windows._Frame(r.editor, {"candidates": ("你",)})
    assert r.hud._submit(frame)
    monkeypatch.setattr(r.hud, "_run_window", lambda: None)
    r.hud._run()
    assert frame.done.is_set() and not frame.visible
    assert r.hud._frame is None and not r.hud._started and r.hud._tid is None
    start = MagicMock(return_value=False)
    monkeypatch.setattr(r.hud, "_start", start)
    assert not r.show()
    start.assert_called_once()


def test_duplicate_key_up_reuses_only_same_visible_frame_and_editor(renderer):
    r = renderer
    assert r.show()
    r.hud.hide(editor=r.editor._replace(epoch=99))
    assert r.show()
    r.surface.present.assert_called_once()
    r.user.IsWindowVisible.return_value = False
    assert not r.show()
    assert r.surface.present.call_count == 2
    assert r.hud._frame is None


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


def test_missing_win32_caret_paints_before_refining_position(renderer, monkeypatch):
    r = renderer
    calls = []
    monkeypatch.setattr(windows, "editor_anchor", lambda editor: (None, True))
    monkeypatch.setattr(windows.caret_cache, "request",
                        lambda editor, length: calls.append((editor, length, r.hud._frame.done.is_set())))
    assert r.show()
    assert calls == [(r.editor, 2, True)]
    r.surface.present.assert_called_once()
    monkeypatch.setattr(windows.caret_cache, "read", lambda editor: (109, 110, 135))
    r.hud._check_focus(r.user, r.parent)
    assert r.surface.present.call_count == 2  # Reflow after the first real measurement.
    r.user.SetWindowPos.assert_not_called()
    monkeypatch.setattr(windows.caret_cache, "read", lambda editor: (130, 110, 135))
    r.hud._check_focus(r.user, r.parent)
    r.user.SetWindowPos.assert_called_once_with(r.parent, None, 12, 34, 0, 0, 0x15)
    r.hud._check_focus(r.user, r.parent)
    r.user.SetWindowPos.assert_called_once()
    monkeypatch.setattr(focus, "current_target", lambda: r.editor._replace(epoch=99))
    r.hud._check_focus(r.user, r.parent)
    assert r.hud._frame is None


def test_mode_flash_and_notices_respect_active_composition(renderer, monkeypatch):
    r = renderer
    theme = dict(theme="ink_jade", color_mode="dark")
    from interaction.ime.pime import preview_window
    monkeypatch.setattr(windows, "render_mode_flash_surface", lambda **kw: r.surface)
    monkeypatch.setattr(preview_window, "render_preview_surface", lambda **kw: r.surface)
    r.hud.flash_mode("EN", r.editor, **theme)
    r.hud.hide(keep_flash=True)
    assert r.hud._frame.visible and r.hud._frame.content["label"] == "EN"
    assert r.hud.notice("快捷翻译 · 日语", r.editor, 6, **theme)
    r.hud.dismiss_notice(r.editor._replace(epoch=20))
    assert r.hud._frame.visible
    r.hud.dismiss_notice(r.editor)
    assert r.hud._frame is None
    assert r.show()
    r.hud.flash_mode("中", r.editor, **theme)
    assert "candidates" in r.hud._frame.content


def test_slow_typing_reuses_only_a_still_visible_compositions_position(renderer, monkeypatch):
    r = renderer
    line = (451, 1042, 1076)
    monkeypatch.setattr(windows, "editor_anchor", lambda editor: (None, True))
    monkeypatch.setattr(windows.caret_cache, "request", MagicMock())
    monkeypatch.setattr(windows.caret_cache, "read", lambda editor: line)
    assert r.show()
    r.hud._check_focus(r.user, r.parent)
    assert r.hud._frame.placement[-1] == line
    # Even after the provider cache expires there should be no jump to the
    # screen edge while entering the remaining letters of the same syllable.
    monkeypatch.setattr(windows.caret_cache, "read", lambda editor: None)
    assert r.hud.show_candidates(editor=r.editor, candidates=["您"], cursor=0, preedit="nin", badge="Mix")
    assert r.hud._frame.placement[-1] == line
    next_editor = r.editor._replace(epoch=10)
    monkeypatch.setattr(focus, "current_target", lambda: next_editor)
    assert r.hud.show_candidates(editor=next_editor, candidates=["你"], cursor=0, preedit="n", badge="Mix")
    assert r.hud._frame.placement[-1] is None
    r.hud.hide()
    monkeypatch.setattr(focus, "current_target", lambda: r.editor)
    assert r.show()
    assert r.hud._frame.placement[-1] is None


def test_editor_geometry_is_scoped_to_the_focused_control(renderer, monkeypatch):
    editor = renderer.editor
    monkeypatch.setattr(gdiplus_hud, "caret_anchor", lambda *args: None)
    monkeypatch.setattr(gdiplus_hud, "_editor_rect", lambda hwnd: wt.RECT(50, 60, 560, 100))
    monkeypatch.setattr(gdiplus_hud, "caret_cache", cache := gdiplus_hud._CaretCache())
    assert gdiplus_hud.editor_anchor(editor) == ((58, 60, 100), True)
    from time import monotonic
    cache._last = editor, monotonic(), (80, 65, 90)
    assert gdiplus_hud.editor_anchor(editor) == ((80, 65, 90), True)
    assert gdiplus_hud.editor_anchor(editor._replace(epoch=77)) == ((58, 60, 100), True)
    assert gdiplus_hud.editor_anchor(editor._replace(focus=editor.hwnd)) == (None, True)
    cache._last = editor, monotonic() - 1, (80, 65, 90)
    assert cache.read(editor) is None


@pytest.mark.skipif(os.name != "nt", reason="Win32")
def test_blocked_provider_never_delays_hud_or_publishes_to_another_editor(renderer, monkeypatch):
    r = renderer
    waiting, resume, completed = threading.Event(), threading.Event(), threading.Event()
    lookups = []

    def slow(hwnd):
        lookups.append(hwnd)
        waiting.set()
        resume.wait(2)
        completed.set()
        return 110, 55, 75

    cache = gdiplus_hud._CaretCache()
    current = [r.editor]
    monkeypatch.setattr(focus, "current_target", lambda: current[0])
    monkeypatch.setattr(windows, "caret_cache", cache)
    monkeypatch.setattr(windows, "editor_anchor", lambda editor: (None, True))
    monkeypatch.setattr(gdiplus_hud, "_accessible_caret", slow)
    monkeypatch.setattr(gdiplus_hud, "_editor_rect", lambda hwnd: wt.RECT(50, 10, 560, 160))
    try:
        assert r.show() and waiting.wait(1)
        for _ in range(5):
            assert r.show()
        assert lookups == [r.editor.focus] and not completed.is_set()
        current[0] = r.editor._replace(epoch=44)
        r.hud._check_focus(r.user, r.parent)
        assert r.hud._frame is None
    finally:
        resume.set()
    assert completed.wait(1)
    assert cache.read(r.editor) is None


@pytest.mark.parametrize("box,expected", [
    ([478, 1042, 14, 34], (478, 1042, 1076)),
    ([100.25, 1042.5, 0, 33.75], (100, 1042, 1077)),
    ([-200, 12, 4, 33], (-200, 12, 45)),
    ([100, 1071, 2, 34], None),
    ([10, 25, 1, 0], None),
    ([10, 25, 1, float("inf")], None),
    ([float("nan"), 25, 1, 2], None),
    (None, None),
])
def test_provider_box_only_accepts_visible_lines(box, expected):
    assert caret_geometry._line(box, wt.RECT(-300, 10, 1200, 1080)) == expected


@pytest.mark.parametrize("pid,password,focused,active", [
    (99, 0, 1, True), (20, 1, 1, True), (20, None, 1, True),
    (20, 0, 0, True), (20, 0, 1, False),
])
def test_uia_ignores_other_processes_passwords_and_expired_requests(
        renderer, monkeypatch, pid, password, focused, active):
    provider = object.__new__(caret_geometry.CaretProvider)
    provider._client = object()
    monkeypatch.setattr(caret_geometry, "_interface", lambda *args: object())
    monkeypatch.setattr(caret_geometry, "_property", lambda _, key: {20: pid, 35: password, 26: focused}[key])
    monkeypatch.setattr(caret_geometry, "_range_box", lookup := MagicMock())
    assert provider.locate(renderer.editor, wt.RECT(0, 0, 800, 600), lambda: active) is None
    lookup.assert_not_called()


@pytest.mark.parametrize("pattern", [
    caret_geometry._TEXT_EDIT, caret_geometry._TEXT2, caret_geometry._TEXT,
])
def test_web_composition_then_caret_then_selection_geometry(renderer, monkeypatch, pattern):
    provider = object.__new__(caret_geometry.CaretProvider)
    provider._client = object()
    monkeypatch.setattr(caret_geometry, "_interface", lambda *args: object())
    monkeypatch.setattr(caret_geometry, "_property", lambda _, key: {20: 20, 35: 0, 26: 1}[key])
    seen = []

    def box(_, key):
        seen.append(key)
        return [180, 190, 6, 23] if key == pattern else None

    monkeypatch.setattr(caret_geometry, "_range_box", box)
    assert provider.locate(renderer.editor, wt.RECT(0, 0, 800, 600), lambda: True) == (180, 190, 213)
    order = [caret_geometry._TEXT_EDIT, caret_geometry._TEXT2, caret_geometry._TEXT]
    assert seen == order[:order.index(pattern) + 1]


@pytest.mark.skipif(os.name != "nt", reason="Win32")
def test_worker_requests_composition_bounds_only_after_msaa_misses(renderer, monkeypatch):
    cache = gdiplus_hud._CaretCache()
    editor = renderer.editor
    provider = MagicMock()
    provider.locate.return_value = (145, 203, 232)
    closed = threading.Event()
    provider.close.side_effect = closed.set
    monkeypatch.setattr(caret_geometry, "CaretProvider", lambda: provider)
    monkeypatch.setattr(gdiplus_hud, "_accessible_caret", MagicMock(return_value=None))
    monkeypatch.setattr(gdiplus_hud, "_editor_rect", lambda hwnd: wt.RECT(0, 0, 900, 600))
    # Skip the thread's normal 5s idle grace period.
    monkeypatch.setattr(cache._lock, "wait_for", lambda predicate, **kw: predicate())
    cache.request(editor)
    assert closed.wait(1)
    assert gdiplus_hud._accessible_caret.call_count == 2
    provider.locate.assert_called_once()
    assert cache.read(editor) == (145, 203, 232)
    assert cache.read(editor._replace(epoch=5)) is None


@pytest.mark.parametrize("anchor, expected_left, expected_top", [
    ((289, 292, 318), 289, 323),
    ((530, 460, 485), 450, 490),  # Enough room for the card, not its transparent margin.
    ((0, 545, 560), 0, 440),
    ((-159, 0, 15), -159, 20),
])
def test_visible_card_prefers_below_and_clears_line_even_near_edges(
        monkeypatch, anchor, expected_left, expected_top):
    monkeypatch.setattr(gdiplus_hud, "monitor_metrics", lambda hwnd, anchor: (wt.RECT(-160, -40, 850, 590), 1.75))
    x, y = gdiplus_hud.place_near_caret(12, 428, 128, anchor=anchor, shadow_margin=14)
    assert (x + 14, y + 14) == (expected_left, expected_top)


@pytest.mark.skipif(os.name != "nt", reason="GDI+")
@pytest.mark.parametrize("scale", [1.0, 1.25, 1.75, 2.0])
def test_one_row_fits_below_when_full_candidate_view_does_not(scale, monkeypatch):
    area = wt.RECT(0, 0, 1920, 1080)
    monkeypatch.setattr(gdiplus_hud, "monitor_metrics", lambda hwnd, anchor: (area, scale))
    frame = windows._Frame(None, dict(preedit="yi'xia", badge="中 · Mix", has_next=True,
                                      candidates=["一下", "以下", "依稀", "以西", "乙烯", "仪", "一席"]))
    margin = round(8 * scale)
    sizes = []
    for room in (240, 75, 32):
        bot = area.bottom - round(room * scale)
        anchor = (289, bot - round(21 * scale), bot)
        with windows.CandidateHud._candidates(frame, area, scale, anchor) as surface:
            x, y = gdiplus_hud.place_near_caret(12, surface.width, surface.height,
                                               anchor=anchor, shadow_margin=margin)
            assert x + margin == 289
            if room >= 75:
                assert y + margin == bot + 5
                assert y + surface.height - margin <= area.bottom
            else:
                assert y + surface.height - margin == anchor[1] - 5
            sizes.append(surface.height)
    assert sizes[0] == sizes[2] > sizes[1]


@pytest.mark.parametrize("kind,spelling,expected", [
    ("accent", "da", 2), ("accent", "yi'xia", 6), ("quick", "da", 0),
    ("smart", "da", 0), ("accent", "你hao", 0),
])
def test_position_query_only_counts_inline_pinyin(kind, spelling, expected):
    frame = windows._Frame(None, dict(badge_kind=kind, preedit=spelling, draft_text="draft"))
    assert frame.inline_length == expected


@pytest.fixture
def qq_field(monkeypatch):
    # QQ NT 175%, with no system caret, MSAA caret or UIA text range.
    g = caret_geometry
    provider = object.__new__(g.CaretProvider)
    provider._client = object()
    editor = focus.InputTarget(5, 20, 5, True, 1)
    data = SimpleNamespace(rect=(1160, 1564, 3229, 1759), role=50004, scale=1.75,
                           bounds=wt.RECT(671, 308, 3236, 1863), legacy=None, focused=True)

    def rectangle(_, key, output):
        assert key == 43
        rect = ct.cast(output, ct.POINTER(wt.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = data.rect
        return 0

    monkeypatch.setattr(g, "_interface", lambda *args: object())
    monkeypatch.setattr(g, "_property", lambda _, key: {20: 20, 35: 0, 26: 1, 21: data.role}[key])
    monkeypatch.setattr(g, "_range_box", lambda *args: None)
    monkeypatch.setattr(g, "_call", rectangle)
    monkeypatch.setattr(g, "_legacy_line", lambda *args: data.legacy)
    monkeypatch.setattr(g, "_qq_scale", lambda editor: data.scale)
    data.locate = lambda: provider.locate(editor, data.bounds, lambda: data.focused, 2)
    return data


def test_qq_multiline_edit_anchors_inside_input_area_not_window_or_field_bottom(qq_field, monkeypatch):
    anchor = qq_field.locate()
    assert anchor == (1193, 1579, 1610)
    monkeypatch.setattr(gdiplus_hud, "monitor_metrics", lambda *_: (wt.RECT(0, 0, 3840, 2076), 1.75))
    x, y = gdiplus_hud.place_near_caret(5, 728, 169, anchor=anchor, shadow_margin=14)
    assert (x + 14, y + 14) == (1193, 1615)
    assert y + 169 - 14 <= qq_field.rect[3]
    # A precise caret on a lower line wins over the estimated first line.
    qq_field.legacy = (1620, 1640, 1675)
    assert qq_field.locate() == qq_field.legacy
    qq_field.focused = False
    assert qq_field.locate() is None


@pytest.mark.parametrize("dpi", [96, 120, 144, 168, 192])
def test_qq_edit_insets_follow_dpi_even_under_the_old_180_pixel_limit(qq_field, dpi):
    scale = qq_field.scale = dpi / 96
    qq_field.rect = (1160, 1863 - round(170 * scale), 3229, 1863 - round(59 * scale))
    x, top, bot = qq_field.locate()
    assert x - 1160 == round(19 * scale)
    assert 8 * scale <= top - qq_field.rect[1] <= 10 * scale
    assert 25 * scale <= bot - qq_field.rect[1] <= 27 * scale


@pytest.mark.parametrize("attr,value", [
    ("scale", None), ("role", 50030), ("role", 50033),
    ("rect", (1160, 400, 3229, 670)), ("rect", (1160, 1564, 4000, 1759)),
])
def test_chat_estimate_never_applies_to_other_apps_or_documents(qq_field, attr, value):
    setattr(qq_field, attr, value)
    assert qq_field.locate() is None


@pytest.mark.parametrize("boxes,expected", [
    ({4: (1261, 1580, 1, 29), 2: (1233, 1580, 14, 29)}, (1233, 1580, 1609)),
    ({3: (1247, 1580, 14, 29), 2: (1233, 1580, 14, 29)}, (1233, 1580, 1609)),
    ({4: (1200, 1620, 1, 29), 2: (1233, 1580, 14, 29)}, (1200, 1620, 1649)),
    ({4: (40, 10, 1, 29)}, None),
    ({}, None),
])
def test_ia2_uses_only_character_bounds_and_stays_on_the_active_line(monkeypatch, boxes, expected):
    def call(obj, method, *args):
        if method == 5:
            ct.cast(args[0], ct.POINTER(ct.c_int))[0] = 4
            return 0
        assert method == 6 and args[1] == 0
        if args[0] not in boxes:
            return -1
        for value, output in zip(boxes[args[0]], args[2:]):
            ct.cast(output, ct.POINTER(wt.LONG))[0] = value
        return 0
    monkeypatch.setattr(caret_geometry, "_call", call)
    rect = wt.RECT(1160, 1564, 3229, 1759)
    assert caret_geometry._character_line(123, rect, 2, lambda: True) == expected
    assert caret_geometry._character_line(123, rect, 2, lambda: False) is None


def test_legacy_proxy_without_ia2_releases_all_interfaces(monkeypatch):
    released = []

    def call(obj, method, *args):
        if method == 2:
            released.append(obj.value)
            return 0
        if method == 3:
            return -1
        ct.cast(args[-1], ct.POINTER(ct.c_void_p))[0] = {14: 10, 26: 20, 0: 30}[method]
        return 0
    monkeypatch.setattr(caret_geometry, "_call", call)
    assert caret_geometry._legacy_line(123, wt.RECT(), 2, lambda: True) is None
    assert released == [30, 20, 10]


def test_renderer_caret_is_scoped_to_visible_same_process_child(monkeypatch):
    user = MagicMock()
    user.FindWindowExW.side_effect = [11, 12, 13, 14]
    user.IsWindowVisible.side_effect = lambda hwnd: hwnd.value != 12
    user.IsChild.return_value = True

    def set_pid(hwnd, output):
        ct.cast(output, ct.POINTER(wt.DWORD))[0] = 99 if hwnd.value == 11 else 20

    user.GetWindowThreadProcessId.side_effect = set_pid
    monkeypatch.setattr(gdiplus_hud, "_user32", lambda: user)
    monkeypatch.setattr(gdiplus_hud, "_editor_rect", lambda hwnd: wt.RECT(20, 30, 900, 630))
    probe = MagicMock(side_effect=[(100, 10, 20), (102, 45, 65)])
    monkeypatch.setattr(gdiplus_hud, "_accessible_caret", probe)
    editor = focus.InputTarget(5, 20, 5, True, 1)
    bounds = wt.RECT(0, 0, 800, 720)
    assert gdiplus_hud._renderer_caret(editor, bounds, lambda: False) is None
    assert gdiplus_hud._renderer_caret(editor, bounds, lambda: True) == (102, 45, 65)
    assert [call.args[0] for call in probe.call_args_list] == [13, 14]


def test_collapsed_text_range_expands_a_local_character_without_selecting(monkeypatch):
    g = caret_geometry
    monkeypatch.setattr(g, "_interface", MagicMock(side_effect=[10, 20, 30]))
    monkeypatch.setattr(g, "_property", lambda *args: 1)
    monkeypatch.setattr(g, "_last_box", MagicMock(side_effect=[None, [170, 270, 18, 24]]))
    monkeypatch.setattr(g, "_call", expand := MagicMock(return_value=0))
    assert g._range_box(1, g._TEXT) == [170, 270, 18, 24]
    expand.assert_called_once_with(30, 6, 0)
