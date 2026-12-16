"""Short-lived Win32 GDI+ glassmorphic preview HUD owned by the worker.

No keystrokes, clipboard or editor access. Uses WS_EX_LAYERED | WS_EX_NOACTIVATE
| WS_EX_TOPMOST | WS_EX_TRANSPARENT so it never steals keyboard focus and blends
smoothly over both dark games and light chat windows with a live countdown bar.
"""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
import re
from time import monotonic

from .gdiplus_hud import (
    FontSet,
    LayeredSurface,
    caret_cache,
    editor_anchor,
    measure_text,
    monitor_metrics,
    place_near_caret,
)
from .mix_theme import argb, palette

# WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT
_PREVIEW_EX_STYLE = 0x080800A8
_PREVIEW_STYLE = 0x80000000  # WS_POPUP
_SW_SHOWNOACTIVATE = 4

_KEYCAP_RE = re.compile(r"(Ctrl\+(?:Alt\+)?(?:Shift\+)?(?:F(?:1[01]|[1-9])|[A-Z])|Esc|Tab)")


def _detect_kind(header: str, body: str) -> str:
    combined = header + " " + body
    if any(word in combined for word in ("失败", "无法", "错误", "超时", "无效", "未保存", "不可用", "占用")):
        return "danger"
    if "快捷翻译" in (header or body) or "已保存默认快译语言" in combined:
        return "quick"
    if "回复" in (header or body) or "智能" in (header or body):
        return "smart"
    return "accent"


def _parse_footer_segments(footer: str) -> list[tuple[bool, str]]:
    """Split footer hints into (is_keycap, text) tokens for physical keycap styling."""
    tokens = []
    pos = 0
    for match in _KEYCAP_RE.finditer(footer):
        if match.start() > pos:
            tokens.append((False, footer[pos:match.start()]))
        tokens.append((True, match.group(1)))
        pos = match.end()
    if pos < len(footer):
        tokens.append((False, footer[pos:]))
    return tokens


def render_preview_surface(
    message: str,
    *,
    theme: str = "ink_jade",
    color_mode: str = "dark",
    scale: float = 1.0,
    max_width: int = 660,
    remaining_seconds: float | None = None,
    total_duration: float = 30.0,
) -> LayeredSurface:
    """Render a Fluent rounded glass preview/toast card into a LayeredSurface."""
    pal = palette(theme, color_mode)
    is_dark = pal["mode"] == "dark"
    s = max(1.0, float(scale))

    margin = round(10 * s)
    pad_x = round(16 * s)
    pad_y = round(14 * s)
    radius = round(14 * s)
    bar_h = round(3.0 * s)

    lines = [line.strip() for line in message.split("\n") if line.strip()] or [message]
    is_card = len(lines) >= 2
    header = lines[0] if is_card else ""
    body = lines[1] if is_card else lines[0]
    footer = lines[2] if len(lines) >= 3 else ""

    kind = _detect_kind(header, body)
    if kind == "quick":
        k_bg, k_fg = pal["quick_soft"], pal["quick"]
    elif kind == "smart":
        k_bg, k_fg = pal["smart_soft"], pal["smart"]
    elif kind == "danger":
        k_bg, k_fg = pal["danger_soft"], pal["danger"]
    else:
        k_bg, k_fg = pal["accent_soft"], pal["accent"]

    header_px = round(12.5 * s)
    body_px = round((19.0 if is_card else 14.5) * s)
    footer_px = round(12.5 * s)
    timer_px = round(12.0 * s)

    content_max_w = max(round(220 * s), max_width - 2 * (margin + pad_x))
    timer_text = (
        f"{max(1, int(remaining_seconds + 0.99))}s"
        if (is_card and remaining_seconds is not None and total_duration >= 10.0)
        else ""
    )

    fonts = FontSet("Microsoft YaHei UI")
    try:
        with LayeredSurface(4, 4) as scratch:
            if header:
                hw, hh = measure_text(scratch.gfx, fonts, header, header_px, bold=True)
                badge_w = min(hw + round(18 * s), content_max_w)
                badge_h = max(hh + round(6 * s), round(24 * s))
            else:
                hw = hh = badge_w = badge_h = 0.0

            tw, th = measure_text(scratch.gfx, fonts, timer_text, timer_px, bold=True) if timer_text else (0.0, 0.0)
            timer_pill_w = (tw + round(14 * s)) if timer_text else 0.0

            bw, bh = measure_text(scratch.gfx, fonts, body, body_px, bold=is_card, max_width=content_max_w)

            footer_tokens = _parse_footer_segments(footer) if footer else []
            footer_w = 0.0
            footer_h = round(22 * s) if footer else 0.0
            measured_tokens = []
            for is_key, text in footer_tokens:
                fw, fh = measure_text(scratch.gfx, fonts, text, footer_px, bold=is_key)
                if is_key:
                    kw = fw + round(12 * s)
                    measured_tokens.append((True, text, kw, fh))
                    footer_w += kw + round(4 * s)
                else:
                    measured_tokens.append((False, text, fw, fh))
                    footer_w += fw

        top_w = badge_w + (round(16 * s) + timer_pill_w if timer_text else 0.0)
        dot_space = 0 if is_card else round(14 * s)
        inner_w = max(top_w, bw + dot_space, min(footer_w, content_max_w), round(220 * s))
        inner_w = min(inner_w, content_max_w)

        # Re-measure body height at exact chosen inner_w if wrapped.
        with LayeredSurface(4, 4) as scratch:
            bw, bh = measure_text(scratch.gfx, fonts, body, body_px, bold=is_card, max_width=inner_w - dot_space)

        gap_top = round(12 * s) if header else 0
        gap_bot = round(12 * s) if footer else 0
        card_w = inner_w + 2 * pad_x
        card_h = pad_y + badge_h + gap_top + bh + gap_bot + footer_h + pad_y + (bar_h if is_card else 0)
        surface = LayeredSurface(int(card_w + 2 * margin), int(card_h + 2 * margin))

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

        x0 = margin + pad_x
        y = margin + pad_y

        # 1. Header pill + live countdown badge.
        if header:
            surface.fill_round_rect(x0, y, badge_w, badge_h, round(7 * s), argb(k_bg, 238))
            surface.stroke_round_rect(x0, y, badge_w, badge_h, round(7 * s), argb(k_fg, 105), 1.0)
            surface.draw_text(
                fonts, header,
                x0 + round(9 * s), y + (badge_h - hh) / 2.0,
                badge_w - round(12 * s), hh + 2, header_px, argb(k_fg, 255), bold=True,
            )
            if timer_text:
                tx = x0 + inner_w - timer_pill_w
                surface.fill_round_rect(tx, y, timer_pill_w, badge_h, round(7 * s), argb(pal["keycap_bg"], 220))
                surface.stroke_round_rect(tx, y, timer_pill_w, badge_h, round(7 * s), argb(pal["keycap_border"], 190), 1.0)
                surface.draw_text(
                    fonts, timer_text,
                    tx + round(7 * s), y + (badge_h - th) / 2.0,
                    tw + 4, th + 2, timer_px, argb(pal["text_secondary"], 245), bold=True,
                )
            y += badge_h + gap_top

        # 2. Main translated text (or single-line toast with left accent dot).
        if is_card:
            surface.draw_text(
                fonts, body, x0, y, inner_w + 2, bh + 4, body_px, argb(pal["text"], 255), bold=True, wrap=True,
            )
        else:
            dot_r = round(3.5 * s)
            surface.fill_round_rect(x0, y + (bh - dot_r * 2) / 2.0, dot_r * 2, dot_r * 2, dot_r, argb(k_fg, 255))
            surface.draw_text(
                fonts, body, x0 + round(14 * s), y, inner_w - round(12 * s), bh + 4,
                body_px, argb(pal["text"], 250), wrap=True,
            )
        y += bh + gap_bot

        # 3. Footer with physical keycap chips.
        if footer:
            fx = x0
            for is_key, text, tok_w, tok_h in measured_tokens:
                if fx + tok_w > x0 + inner_w + 4:
                    break
                if is_key:
                    kh = max(tok_h + round(4 * s), round(20 * s))
                    ky = y + (footer_h - kh) / 2.0
                    surface.fill_round_rect(fx, ky, tok_w, kh, round(5 * s), argb(pal["keycap_bg"], 245))
                    surface.stroke_round_rect(fx, ky, tok_w, kh, round(5 * s), argb(pal["keycap_border"], 220), 1.0)
                    surface.draw_text(
                        fonts, text, fx + round(6 * s), ky + (kh - tok_h) / 2.0,
                        tok_w, tok_h + 2, footer_px, argb(pal["text"], 245), bold=True,
                    )
                    fx += tok_w + round(4 * s)
                else:
                    surface.draw_text(
                        fonts, text, fx, y + (footer_h - tok_h) / 2.0,
                        tok_w + 4, tok_h + 2, footer_px, argb(pal["text_secondary"], 235),
                    )
                    fx += tok_w

        # 4. Luminous bottom countdown bar clipped neatly to card corners.
        if is_card:
            ratio = 1.0
            if remaining_seconds is not None and total_duration > 0:
                ratio = max(0.0, min(1.0, remaining_seconds / total_duration))
            surface.draw_clipped_bottom_bar(
                margin, margin, card_w, card_h, radius,
                progress=ratio, bar_h=bar_h,
                color_argb=argb(k_fg, 245),
                track_argb=argb(pal["border"], 90),
            )

        return surface
    finally:
        fonts.close()


def _active_theme():
    try:
        from .mix_control import snapshot

        row = snapshot()
        return row.get("theme", "ink_jade"), row.get("color_mode", "dark")
    except Exception:
        return "ink_jade", "dark"


def show_preview(message, editor, stopped, active, shown, duration, *, theme=None, color_mode=None):
    user = ct.WinDLL("user32", use_last_error=True)
    user.CreateWindowExW.restype = wt.HWND
    if hasattr(user, "SetThreadDpiAwarenessContext"):
        user.SetThreadDpiAwarenessContext(ct.c_void_p(-4))

    area, scale = monitor_metrics(editor.hwnd)
    max_w = min(round(660 * scale), area.right - area.left - round(32 * scale))
    if max_w < 180:
        raise OSError("no room for preview")

    if theme is None or color_mode is None:
        t_default, m_default = _active_theme()
        theme = theme or t_default
        color_mode = color_mode or m_default

    if not active():
        return
    anchor, refine = editor_anchor(editor)
    if refine:
        caret_cache.request(editor)

    hwnd = None
    try:
        hwnd = user.CreateWindowExW(
            _PREVIEW_EX_STYLE, "STATIC", "Mix · 翻译预览", _PREVIEW_STYLE,
            0, 0, 1, 1, None, None, None, None,
        )
        if not hwnd:
            raise OSError("cannot create preview")
        parent = wt.HWND(hwnd)

        def paint(rem):
            with render_preview_surface(
                message,
                theme=theme,
                color_mode=color_mode,
                scale=scale,
                max_width=max_w,
                remaining_seconds=rem,
                total_duration=float(duration),
            ) as surface:
                if surface.width > area.right - area.left or surface.height > area.bottom - area.top:
                    raise ValueError("preview would be clipped")
                x, y = place_near_caret(
                    editor.hwnd, surface.width, surface.height,
                    anchor=anchor, gap=round(10 * scale) + 5, shadow_margin=round(10 * scale),
                )
                if not surface.present(hwnd, x, y):
                    raise OSError("UpdateLayeredWindow failed")

        paint(float(duration))
        if not active():
            return
        from .candidate_window import get_hud
        get_hud().dismiss_notice(editor)
        user.ShowWindow(parent, _SW_SHOWNOACTIVATE)
        if not user.IsWindowVisible(parent):
            raise OSError("hidden preview")
        shown()

        deadline = monotonic() + duration
        last_paint = monotonic()
        msg = wt.MSG()
        while monotonic() < deadline and not stopped.is_set():
            while user.PeekMessageW(ct.byref(msg), None, 0, 0, 1):
                user.TranslateMessage(ct.byref(msg))
                user.DispatchMessageW(ct.byref(msg))
            if not user.IsWindowVisible(parent) or not active():
                break
            now = monotonic()
            if refine and (new_anchor := caret_cache.read(editor)):
                anchor, refine = new_anchor, False
                paint(deadline - now)
            # Refresh countdown bar & timer badge smoothly every ~0.25s for cards.
            if "\n" in message and now - last_paint >= 0.25:
                rem = max(0.0, deadline - now)
                try:
                    paint(rem)
                except OSError:
                    break
                last_paint = now
            stopped.wait(0.06)
    finally:
        if hwnd:
            user.DestroyWindow(wt.HWND(hwnd))
