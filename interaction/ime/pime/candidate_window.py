"""Custom GDI+ glassmorphic horizontal candidate HUD for Mix Translation IME.

The renderer runs on its own Win32 thread. Apps without a system caret get
the same HUD docked to the editor until a more precise location is available.
Only a failed or late render leaves the native PIME candidate bar enabled.
"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import os
import threading
from time import monotonic

from .gdiplus_hud import (
    CARET_GAP,
    FontSet,
    LayeredSurface,
    caret_cache,
    editor_anchor,
    measure_text,
    monitor_metrics,
    place_near_caret,
)
from .mix_theme import argb, palette

_WM_APP_UPDATE = 0x8001
_WM_TIMER = 0x0113
_TIMER_FOCUS = 1
_SW_HIDE = 0
_SW_SHOWNOACTIVATE = 4
# WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT
_HUD_EX_STYLE = 0x080800A8
_HUD_STYLE = 0x80000000  # WS_POPUP


def render_candidate_surface(
    *,
    candidates: list[str] | tuple[str, ...],
    cursor: int = 0,
    preedit: str = "",
    badge: str = "中 · Mix",
    badge_kind: str = "accent",
    draft_text: str = "",
    has_prev: bool = False,
    has_next: bool = False,
    theme: str = "ink_jade",
    color_mode: str = "dark",
    scale: float = 1.0,
    max_width: int = 860,
    space_below: int | None = None,
) -> LayeredSurface:
    """Render a horizontal glassmorphic candidate bar into a LayeredSurface."""
    pal = palette(theme, color_mode)
    is_dark = pal["mode"] == "dark"
    s = max(1.0, float(scale))
    margin = round(8 * s)
    pad_x = round(12 * s)
    pad_y = round(9 * s)
    radius = round(12 * s)
    pill_r = round(7 * s)

    badge_px = round(11.5 * s)
    preedit_px = round(13.5 * s)
    cand_px = round(15.0 * s)
    idx_px = round(12.5 * s)
    arrow_px = round(15.0 * s)

    fonts = FontSet("Microsoft YaHei UI")
    try:
        # Measure pass on a tiny scratch surface.
        with LayeredSurface(4, 4) as scratch:
            badge_w, badge_h = measure_text(scratch.gfx, fonts, badge, badge_px, bold=True)
            badge_pill_w = badge_w + round(14 * s)
            badge_pill_h = max(badge_h + round(4 * s), round(20 * s))

            header_text = preedit or ""
            if draft_text:
                clipped = ("…" + draft_text[-18:]) if len(draft_text) > 18 else draft_text
                header_text = f"{clipped}  {preedit}".strip() if preedit else clipped
            head_w, head_h = measure_text(scratch.gfx, fonts, header_text, preedit_px) if header_text else (0.0, 0.0)

            cand_items = []
            for idx, word in enumerate(candidates[:9]):
                num = str(idx + 1)
                nw, _ = measure_text(scratch.gfx, fonts, num, idx_px, bold=(idx == cursor))
                ww, wh = measure_text(scratch.gfx, fonts, word, cand_px, bold=(idx == cursor))
                item_w = round(9 * s) + nw + round(5 * s) + ww + round(9 * s)
                item_h = max(wh + round(8 * s), round(28 * s))
                cand_items.append((idx, num, word, nw, ww, item_w, item_h))

            arrow_text = "‹  ›"
            arrow_w, _ = measure_text(scratch.gfx, fonts, arrow_text, arrow_px)

        item_gap = round(4 * s)
        show_arrows = bool(has_prev or has_next)
        cands_total_w = sum(item[5] for item in cand_items) + max(0, len(cand_items) - 1) * item_gap
        if show_arrows:
            cands_total_w += round(12 * s) + arrow_w

        top_row_w = badge_pill_w + (round(10 * s) + head_w if header_text else 0)
        inner_w = max(top_row_w, cands_total_w, round(180 * s))
        width_limit = max(round(240 * s), max_width - 2 * (margin + pad_x))
        inner_w = min(inner_w, width_limit)

        top_row_h = max(badge_pill_h, head_h)
        cand_row_h = max((item[6] for item in cand_items), default=round(28 * s))
        divider_gap = round(7 * s)

        card_h = pad_y + top_row_h + divider_gap + 1 + divider_gap + cand_row_h + pad_y
        # Near the taskbar keep the same badge, spelling, and candidate
        # numbers in one row. Never shorten the draft or drop words to fit.
        inline_offset = top_row_w + 2 * divider_gap + 1
        inline_h = max(top_row_h, cand_row_h) + round(10 * s)
        inline = (space_below is not None and inline_h <= space_below < card_h
                  and inline_offset + cands_total_w <= width_limit)
        if inline:
            inner_w = inline_offset + cands_total_w
            card_h = inline_h
        card_w = inner_w + 2 * pad_x
        surf_w = int(card_w + 2 * margin)
        surf_h = int(card_h + 2 * margin)

        surface = LayeredSurface(surf_w, surf_h)
        surface.draw_card(
            margin=margin,
            radius=radius,
            bg_hex=pal["canvas"],
            bg_alpha=pal["canvas_alpha"],
            rim_rgb=pal["rim_rgb"],
            rim_alpha=pal["rim_alpha"],
            border_hex=pal["border"],
            is_dark=is_dark,
        )

        # Resolve semantic badge colors.
        if badge_kind == "quick":
            b_bg, b_fg = pal["quick_soft"], pal["quick"]
        elif badge_kind == "smart":
            b_bg, b_fg = pal["smart_soft"], pal["smart"]
        elif badge_kind == "danger":
            b_bg, b_fg = pal["danger_soft"], pal["danger"]
        else:
            b_bg, b_fg = pal["accent_soft"], pal["accent"]

        x0 = margin + pad_x
        y_top = margin + ((card_h - top_row_h) / 2 if inline else pad_y)

        # Top row: mode badge pill + preedit/draft text.
        badge_y = y_top + (top_row_h - badge_pill_h) / 2.0
        surface.fill_round_rect(x0, badge_y, badge_pill_w, badge_pill_h, round(6 * s), argb(b_bg, 235))
        surface.stroke_round_rect(x0, badge_y, badge_pill_w, badge_pill_h, round(6 * s), argb(b_fg, 95), 1.0)
        surface.draw_text(
            fonts, badge,
            x0 + round(7 * s), badge_y + (badge_pill_h - badge_h) / 2.0,
            badge_w + 4, badge_h + 2, badge_px, argb(b_fg, 255), bold=True,
        )

        if header_text:
            hx = x0 + badge_pill_w + round(10 * s)
            hy = y_top + (top_row_h - head_h) / 2.0
            avail_w = max(40.0, inner_w - (hx - x0))
            surface.draw_text(
                fonts, header_text, hx, hy, avail_w, head_h + 2, preedit_px, argb(pal["text"], 235),
            )

        # Hairline divider.
        if inline:
            div_x = x0 + top_row_w + divider_gap
            surface.draw_line(div_x, y_top, div_x, y_top + top_row_h, argb(pal["border"], 150), 1.0)
            cy = margin + (card_h - cand_row_h) / 2
            cx = x0 + inline_offset
        else:
            div_y = y_top + top_row_h + divider_gap
            surface.draw_line(x0, div_y, x0 + inner_w, div_y, argb(pal["border"], 150), 1.0)
            cy = div_y + 1 + divider_gap
            cx = x0
        right_limit = x0 + inner_w - (arrow_w + round(8 * s) if show_arrows else 0)
        for idx, num, word, nw, ww, item_w, item_h in cand_items:
            if cx + item_w > right_limit + 2 and idx > 0:
                break
            selected = idx == cursor
            if selected:
                surface.fill_round_rect(cx, cy, item_w, item_h, pill_r, argb(pal["accent"], 248))
                num_color = argb(pal["accent_text"], 210)
                word_color = argb(pal["accent_text"], 255)
            else:
                num_color = argb(pal["text_muted"], 240)
                word_color = argb(pal["text"], 250)

            tx = cx + round(9 * s)
            surface.draw_text(
                fonts, num, tx, cy + (item_h - idx_px * 1.25) / 2.0,
                nw + 4, item_h, idx_px, num_color, bold=selected,
            )
            surface.draw_text(
                fonts, word, tx + nw + round(5 * s), cy + (item_h - cand_px * 1.28) / 2.0,
                ww + 6, item_h, cand_px, word_color, bold=selected,
            )
            cx += item_w + item_gap

        # Subtle paging arrows on the right.
        if show_arrows:
            ax = x0 + inner_w - arrow_w
            ay = cy + (cand_row_h - arrow_px * 1.25) / 2.0
            surface.draw_text(
                fonts, "‹", ax, ay, arrow_w / 2 + 4, cand_row_h, arrow_px,
                argb(pal["text_secondary"] if has_prev else pal["text_muted"], 220 if has_prev else 100),
            )
            surface.draw_text(
                fonts, "›", ax + arrow_w * 0.55, ay, arrow_w / 2 + 4, cand_row_h, arrow_px,
                argb(pal["text_secondary"] if has_next else pal["text_muted"], 220 if has_next else 100),
            )

        return surface
    finally:
        fonts.close()


def render_mode_flash_surface(
    label: str,
    *,
    theme: str = "ink_jade",
    color_mode: str = "dark",
    scale: float = 1.0,
) -> LayeredSurface:
    """Render a compact 600ms floating mode capsule ('中' / 'EN')."""
    pal = palette(theme, color_mode)
    is_dark = pal["mode"] == "dark"
    s = max(1.0, float(scale))
    margin = round(6 * s)
    px = round(13.0 * s)
    fonts = FontSet("Microsoft YaHei UI")
    try:
        with LayeredSurface(4, 4) as scratch:
            tw, th = measure_text(scratch.gfx, fonts, label, px, bold=True)
        card_w = max(round(36 * s), tw + round(22 * s))
        card_h = max(round(26 * s), th + round(10 * s))
        surf = LayeredSurface(int(card_w + 2 * margin), int(card_h + 2 * margin))
        surf.draw_card(
            margin=margin,
            radius=round(9 * s),
            bg_hex=pal["canvas"],
            bg_alpha=240,
            rim_rgb=pal["rim_rgb"],
            rim_alpha=pal["rim_alpha"],
            border_hex=pal["accent"],
            is_dark=is_dark,
        )
        surf.draw_text(
            fonts, label,
            margin + (card_w - tw) / 2.0,
            margin + (card_h - th) / 2.0,
            tw + 6, th + 2, px, argb(pal["accent"], 255), bold=True,
        )
        return surf
    finally:
        fonts.close()


class _Frame:
    """One exact candidate list (or a short mode flash) owned by one editor."""

    def __init__(self, editor, content, until=None):
        self.editor = editor
        self.content = content
        self.until = until
        self.done = threading.Event()
        self.visible = False
        self.window = None
        self.placement = None
        self.continuation = None
        self.retry_at = None
        # The worker needs only a length to align IA2 with the start of the
        # composition. Translation drafts never enter the editor's document.
        spelling = content.get("preedit", "")
        self.inline_length = (len(spelling) if content.get("badge_kind") == "accent"
                              and spelling.isascii() else 0)

    def active(self):
        from .focus import current_target
        return (self.until is None or monotonic() < self.until) and current_target() == self.editor

    def still_visible(self):
        if not self.visible or not self.window or not self.active():
            return False
        user, hwnd = self.window
        return bool(user.IsWindowVisible(hwnd))


class CandidateHud:
    """A single local renderer. PIME remains the fallback until a frame is visible."""

    def __init__(self):
        self._lock = threading.Lock()
        self._frame = None
        self._tid = None
        self._started = False

    def prepare(self):
        """Create the hidden renderer outside the first key's time budget."""
        if os.name != "nt":
            return
        with self._lock:
            if self._started:
                return
            self._started = True
        self._start()

    def _start(self):
        try:
            threading.Thread(target=self._run, name="MixCandidateHud", daemon=True).start()
            return True
        except (RuntimeError, OSError):
            self._retire()
            return False

    def _retire(self):
        with self._lock:
            self._started = False
            self._tid = None
            if self._frame:
                self._frame.done.set()
                self._frame = None

    def show_candidates(
        self,
        *,
        editor,
        candidates: list[str],
        cursor: int,
        preedit: str,
        badge: str,
        badge_kind: str = "accent",
        draft_text: str = "",
        has_prev: bool = False,
        has_next: bool = False,
        theme: str = "ink_jade",
        color_mode: str = "dark",
    ) -> bool:
        content = dict(
            candidates=tuple(candidates[:9]), cursor=cursor, preedit=preedit,
            badge=badge, badge_kind=badge_kind, draft_text=draft_text,
            has_prev=has_prev, has_next=has_next, theme=theme, color_mode=color_mode,
        )
        # Rime often repeats the entire list on key-up. Don't put an already
        # visible, identical frame through another timed paint.
        previous = self._frame
        if (previous and previous.editor == editor and previous.content == content
                and previous.still_visible()):
            with self._lock:
                if self._frame is previous:
                    return True
        return self._show(_Frame(editor, content))

    def notice(self, message, editor, duration, *, theme, color_mode):
        content = dict(message=message, theme=theme, color_mode=color_mode)
        return self._show(_Frame(editor, content, until=monotonic() + duration))

    def dismiss_notice(self, editor):
        frame = self._frame
        if frame and frame.editor == editor and "message" in frame.content:
            self.hide(frame)

    def _show(self, frame):
        # Posting a message does not prove that a layered window was painted.
        # Bound the local render acknowledgement to less than one 60 Hz frame,
        # including startup. Never wait for another process or the editor.
        deadline = monotonic() + 0.012
        if self._submit(frame) and frame.done.wait(max(0, deadline - monotonic())):
            with self._lock:
                if self._frame is frame and frame.visible:
                    return True
        self.hide(frame)
        return False

    def flash_mode(self, label: str, editor, *, theme: str = "ink_jade", color_mode: str = "dark"):
        if editor:
            content = dict(label=label, theme=theme, color_mode=color_mode)
            self._submit(_Frame(editor, content, until=monotonic() + 0.65))

    def _submit(self, frame):
        if os.name != "nt" or not getattr(frame.editor, "hwnd", None):
            return False
        with self._lock:
            previous = self._frame
            if previous is not None:
                if previous.until is None and "label" in frame.content:
                    return False
                # A slow typist can outlive the short accessibility cache.
                # Reuse only the visible composition's geometry, never carry
                # it past a hide, a notice or an editor/focus change.
                if (previous.visible and previous.placement and previous.until is None
                        and frame.until is None and frame.editor == previous.editor):
                    frame.continuation = previous.placement[3]
                previous.done.set()
            self._frame = frame
            start = not self._started
            self._started = True
            starting = self._tid is None
        if start:
            return self._start()
        if starting:
            # prepare() already started the worker. It reads the latest frame
            # after publishing its queue. _show still requires a visible paint.
            return True
        return self._poke()

    def hide(self, expected=None, *, keep_flash=False, editor=None):
        with self._lock:
            frame = self._frame
            if (frame is None or (expected is not None and frame is not expected)
                    or (editor is not None and frame.editor != editor)
                    or (keep_flash and "label" in frame.content)):
                return
            self._frame = None
            frame.done.set()
        self._poke()

    def _poke(self):
        try:
            return bool(self._tid and ct.windll.user32.PostThreadMessageW(self._tid, _WM_APP_UPDATE, 0, 0))
        except OSError:
            return False

    def _run(self):
        try:
            self._run_window()
        finally:
            # A failed CreateWindowEx or an exited message loop must not
            # permanently pin the backend to the fallback renderer.
            self._retire()

    def _run_window(self):
        user = ct.WinDLL("user32", use_last_error=True)
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        user.CreateWindowExW.restype = wt.HWND
        if hasattr(user, "SetThreadDpiAwarenessContext"):
            user.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
        msg = wt.MSG()
        hwnd = user.CreateWindowExW(
            _HUD_EX_STYLE, "STATIC", "Mix · 候选栏", _HUD_STYLE,
            0, 0, 1, 1, None, None, None, None,
        )
        if not hwnd:
            return
        parent = wt.HWND(hwnd)
        try:
            with self._lock:
                self._tid = kernel.GetCurrentThreadId()
                idle = self._frame is None
            if idle:
                # Warm the same fonts and drawing path as a real first key.
                try:
                    with render_candidate_surface(candidates=("中",), preedit="zhong"):
                        pass
                except Exception:
                    pass  # The actual paint can still succeed.
            self._render(user, parent)
            while user.GetMessageW(ct.byref(msg), None, 0, 0) > 0:
                if msg.message == _WM_APP_UPDATE:
                    self._render(user, parent)
                elif msg.message == _WM_TIMER:
                    self._check_focus(user, parent)
                else:
                    user.TranslateMessage(ct.byref(msg))
                    user.DispatchMessageW(ct.byref(msg))
        finally:
            user.DestroyWindow(parent)

    def _check_focus(self, user, parent):
        with self._lock:
            frame = self._frame
        if frame is None or not frame.active():
            if frame is not None:
                self.hide(frame)
            user.KillTimer(parent, _TIMER_FOCUS)
            user.ShowWindow(parent, _SW_HIDE)
        elif frame.placement:
            width, height, margin, before = frame.placement
            anchor = caret_cache.read(frame.editor)
            if frame.retry_at and monotonic() >= frame.retry_at:
                # Some Chromium providers publish layout only after a second
                # frame. Retry once after typing stops, never poll the app.
                frame.retry_at = None
                user.SetTimer(parent, _TIMER_FOCUS, 80, None)
                caret_cache.request(frame.editor, frame.inline_length)
            if anchor and anchor != before:
                try:
                    hwnd = frame.editor.hwnd
                    if frame.until is None and (not before or anchor[2] != before[2]):
                        # A resolved line may need a different row count than
                        # the provisional position. Keep the old paint on error.
                        area, scale = monitor_metrics(hwnd, anchor)
                        with self._candidates(frame, area, scale, anchor) as surface:
                            x, y = place_near_caret(hwnd, surface.width, surface.height,
                                                    anchor=anchor, shadow_margin=margin)
                            if (frame is self._frame and frame.active()
                                    and surface.present(parent.value, x, y)):
                                frame.placement = (surface.width, surface.height, margin, anchor)
                        return
                    x, y = place_near_caret(hwnd, width, height, anchor=anchor, shadow_margin=margin)
                    if (frame is self._frame and frame.active()
                            and user.SetWindowPos(parent, None, x, y, 0, 0, 0x0015)):
                        frame.placement = (width, height, margin, anchor)
                except Exception:
                    # Keep this confirmed frame and the focus watchdog alive.
                    pass

    @staticmethod
    def _candidates(frame, area, scale, anchor):
        return render_candidate_surface(
            **frame.content, scale=scale, max_width=area.right - area.left - 32,
            space_below=area.bottom - anchor[2] - CARET_GAP if anchor else None,
        )

    def _render(self, user, parent):
        with self._lock:
            frame = self._frame
        if frame is None:
            user.KillTimer(parent, _TIMER_FOCUS)
            user.ShowWindow(parent, _SW_HIDE)
            return
        if frame.done.is_set():
            return
        shown = False
        refine = False
        try:
            if not frame.active():
                return
            hwnd = frame.editor.hwnd
            # All geometry is in the renderer's per-monitor DPI context.
            anchor, refine = editor_anchor(frame.editor)
            if refine and not anchor:
                anchor = frame.continuation
            area, scale = monitor_metrics(hwnd, anchor)
            if frame.until is None:
                margin = round(8 * scale)
                surface = self._candidates(frame, area, scale, anchor)
            elif "message" in frame.content:
                from .preview_window import render_preview_surface
                margin = round(10 * scale)
                surface = render_preview_surface(
                    **frame.content, scale=scale, max_width=min(round(720 * scale), area.right - area.left - 32),
                )
            else:
                margin = round(6 * scale)
                surface = render_mode_flash_surface(**frame.content, scale=scale)
            with surface:
                if surface.width > area.right - area.left or surface.height > area.bottom - area.top:
                    return
                x, y = place_near_caret(hwnd, surface.width, surface.height,
                                        anchor=anchor, shadow_margin=margin)
                if refine:
                    frame.placement = (surface.width, surface.height, margin, anchor)
                    frame.retry_at = monotonic() + 0.12
                if frame.done.is_set() or not frame.active() or not surface.present(parent.value, x, y):
                    return
                user.ShowWindow(parent, _SW_SHOWNOACTIVATE)
                if not user.IsWindowVisible(parent) or not user.SetTimer(parent, _TIMER_FOCUS, 30 if refine else 80, None):
                    return
                with self._lock:
                    frame.window = (user, parent)
                    shown = frame.visible = self._frame is frame
        except Exception:
            # Never lose the original TSF candidate list to a display failure.
            shown = False
        finally:
            if not shown:
                with self._lock:
                    if self._frame is frame:
                        self._frame = None
                user.KillTimer(parent, _TIMER_FOCUS)
                user.ShowWindow(parent, _SW_HIDE)
            frame.done.set()
        if shown and refine:
            # A slow editor never holds the first paint, TSF or the next key.
            caret_cache.request(frame.editor, frame.inline_length)


_hud = CandidateHud()


def get_hud() -> CandidateHud:
    return _hud
