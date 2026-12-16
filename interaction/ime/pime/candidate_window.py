"""Custom GDI+ glassmorphic horizontal candidate HUD for Mix Translation IME.

Runs on one dedicated lightweight Win32 thread so TSF keystroke callbacks stay
sub-millisecond and never block. When a foreground window does not report a
usable Win32 caret (e.g. certain fullscreen games or UWP apps), callers fall
back seamlessly to PIME's native horizontal candidate bar.
"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import os
import threading
from time import monotonic

from .gdiplus_hud import (
    FontSet,
    LayeredSurface,
    caret_anchor,
    measure_text,
    monitor_metrics,
    place_near_caret,
)
from .mix_theme import argb, palette

_WM_APP_UPDATE = 0x8001
_WM_TIMER = 0x0113
_TIMER_FLASH = 1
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
        inner_w = min(inner_w, max(round(240 * s), max_width - 2 * (margin + pad_x)))

        top_row_h = max(badge_pill_h, head_h)
        cand_row_h = max((item[6] for item in cand_items), default=round(28 * s))
        divider_gap = round(7 * s)

        card_w = inner_w + 2 * pad_x
        card_h = pad_y + top_row_h + divider_gap + 1 + divider_gap + cand_row_h + pad_y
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
        y_top = margin + pad_y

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
        div_y = y_top + top_row_h + divider_gap
        surface.draw_line(x0, div_y, x0 + inner_w, div_y, argb(pal["border"], 150), 1.0)

        # Bottom row: horizontal candidates.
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


class CandidateHud:
    """Non-blocking singleton HUD thread managing one reusable Win32 layered window."""

    def __init__(self):
        self._lock = threading.Lock()
        self._state = None
        self._flash = None
        self._hwnd = None
        self._tid = None
        self._ready = threading.Event()
        self._started = False
        self._anchor_cache = None  # (key, monotonic_ts, anchor)

    def _ensure_started(self) -> bool:
        if os.name != "nt":
            return False
        if self._started:
            return bool(self._hwnd)
        with self._lock:
            if not self._started:
                self._started = True
                t = threading.Thread(target=self._run, name="MixCandidateHud", daemon=True)
                t.start()
        self._ready.wait(0.35)
        return bool(self._hwnd)

    def can_anchor(self, editor) -> tuple[int, int, int] | None:
        """Return caret anchor if the foreground editor supports custom HUD placement."""
        if os.name != "nt" or editor is None or not getattr(editor, "hwnd", None):
            return None
        hwnd = editor.hwnd
        focus_hwnd = getattr(editor, "focus", None)
        key = (hwnd, focus_hwnd)
        now = monotonic()
        cached = self._anchor_cache
        if cached is not None and cached[0] == key and now - cached[1] < 0.15:
            return cached[2]
        try:
            pos = caret_anchor(hwnd, focus_hwnd=focus_hwnd)
            self._anchor_cache = (key, now, pos)
            return pos
        except OSError:
            return None

    def show_candidates(
        self,
        *,
        editor,
        anchor: tuple[int, int, int],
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
        if not self._ensure_started():
            return False
        with self._lock:
            self._flash = None
            self._state = (
                editor.hwnd,
                getattr(editor, "focus", None),
                anchor,
                tuple(candidates[:9]),
                int(cursor),
                preedit,
                badge,
                badge_kind,
                draft_text,
                bool(has_prev),
                bool(has_next),
                theme,
                color_mode,
            )
        self._poke()
        return True

    def flash_mode(self, label: str, editor, *, theme: str = "ink_jade", color_mode: str = "dark"):
        anchor = self.can_anchor(editor)
        if not anchor or not self._ensure_started():
            return
        with self._lock:
            if self._state is not None:
                return  # Don't interrupt an active candidate bar.
            self._flash = (editor.hwnd, anchor, label, theme, color_mode, monotonic() + 0.65)
        self._poke()

    def hide(self):
        if not self._started:
            return
        with self._lock:
            changed = self._state is not None or self._flash is not None
            self._state = None
            self._flash = None
        if changed:
            self._poke()

    def _poke(self):
        tid = self._tid
        if tid:
            try:
                ct.windll.user32.PostThreadMessageW(tid, _WM_APP_UPDATE, 0, 0)
            except OSError:
                pass

    def _run(self):
        user = ct.WinDLL("user32", use_last_error=True)
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        user.CreateWindowExW.restype = wt.HWND
        if hasattr(user, "SetThreadDpiAwarenessContext"):
            user.SetThreadDpiAwarenessContext(ct.c_void_p(-4))
        self._tid = kernel.GetCurrentThreadId()
        # Force message queue creation before signaling ready.
        msg = wt.MSG()
        user.PeekMessageW(ct.byref(msg), None, 0, 0, 0)
        hwnd = user.CreateWindowExW(
            _HUD_EX_STYLE, "STATIC", "Mix · 候选栏", _HUD_STYLE,
            0, 0, 1, 1, None, None, None, None,
        )
        self._hwnd = hwnd
        self._ready.set()
        if not hwnd:
            return
        parent = wt.HWND(hwnd)
        try:
            while user.GetMessageW(ct.byref(msg), None, 0, 0) > 0:
                if msg.message == _WM_APP_UPDATE:
                    self._render(user, parent)
                elif msg.message == _WM_TIMER:
                    user.KillTimer(parent, _TIMER_FLASH)
                    with self._lock:
                        if self._flash and monotonic() >= self._flash[5]:
                            self._flash = None
                    self._render(user, parent)
                else:
                    user.TranslateMessage(ct.byref(msg))
                    user.DispatchMessageW(ct.byref(msg))
        finally:
            user.DestroyWindow(parent)
            self._hwnd = None

    def _render(self, user, parent):
        with self._lock:
            state = self._state
            flash = self._flash
        if state is None and flash is None:
            user.ShowWindow(parent, _SW_HIDE)
            return
        try:
            if state is not None:
                (
                    editor_hwnd, focus_hwnd, anchor, candidates, cursor, preedit, badge,
                    badge_kind, draft_text, has_prev, has_next, theme, color_mode,
                ) = state
                fresh = caret_anchor(editor_hwnd, focus_hwnd=focus_hwnd)
                if fresh is not None:
                    anchor = fresh
                    self._anchor_cache = ((editor_hwnd, focus_hwnd), monotonic(), fresh)
                area, scale = monitor_metrics(editor_hwnd)
                max_w = max(280, area.right - area.left - 32)
                with render_candidate_surface(
                    candidates=candidates,
                    cursor=cursor,
                    preedit=preedit,
                    badge=badge,
                    badge_kind=badge_kind,
                    draft_text=draft_text,
                    has_prev=has_prev,
                    has_next=has_next,
                    theme=theme,
                    color_mode=color_mode,
                    scale=scale,
                    max_width=max_w,
                ) as surface:
                    x, y = place_near_caret(
                        editor_hwnd, surface.width, surface.height,
                        anchor=anchor, gap=round(8 * scale), shadow_margin=round(8 * scale),
                    )
                    surface.present(parent.value, x, y)
                    user.ShowWindow(parent, _SW_SHOWNOACTIVATE)
            elif flash is not None:
                editor_hwnd, anchor, label, theme, color_mode, until = flash
                remaining = int((until - monotonic()) * 1000)
                if remaining <= 0:
                    with self._lock:
                        self._flash = None
                    user.ShowWindow(parent, _SW_HIDE)
                    return
                _, scale = monitor_metrics(editor_hwnd)
                with render_mode_flash_surface(label, theme=theme, color_mode=color_mode, scale=scale) as surface:
                    x, y = place_near_caret(
                        editor_hwnd, surface.width, surface.height,
                        anchor=anchor, gap=round(6 * scale), shadow_margin=round(6 * scale),
                    )
                    surface.present(parent.value, x, y)
                    user.ShowWindow(parent, _SW_SHOWNOACTIVATE)
                user.SetTimer(parent, _TIMER_FLASH, max(80, remaining), None)
        except Exception:
            user.ShowWindow(parent, _SW_HIDE)


_hud = CandidateHud()


def get_hud() -> CandidateHud:
    return _hud
