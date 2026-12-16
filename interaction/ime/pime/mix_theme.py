"""Shared Mix Design System 1.0 tokens (stdlib-only for both PIME x86 and PySide6 x64).

Defines three curated themes, each with dark and light palettes:
- ink_jade:     Fluent Ink-Jade (default)
- cyber_prism:  Cyber Prism (high-contrast gaming HUD)
- studio_paper: Studio Paper (editorial neutral minimalism)
"""
from __future__ import annotations

import os

THEMES = {
    "ink_jade": "墨玉琉璃 · Fluent Ink-Jade",
    "cyber_prism": "霓虹棱镜 · Cyber Prism",
    "studio_paper": "宣纸温灰 · Studio Paper",
}

THEME_DESCRIPTIONS = {
    "ink_jade": "温润墨玉青与琉璃通透层次，兼顾游戏与日常办公",
    "cyber_prism": "深空靛蓝与电光青紫高对比 HUD，跨服游戏更醒目",
    "studio_paper": "极简中性灰阶配钴蓝高亮，全天候舒适无疲劳",
}

COLOR_MODES = {
    "dark": "深色模式",
    "light": "浅色模式",
    "auto": "跟随系统",
}

CANDIDATE_COUNTS = (5, 7, 9)

_PALETTES = {
    ("ink_jade", "dark"): {
        "name": "ink_jade",
        "mode": "dark",
        "canvas": "#0F141B",
        "canvas_alpha": 238,
        "sidebar": "#0C1117",
        "card": "#17202B",
        "card_hover": "#1E2938",
        "input": "#111822",
        "border": "#263242",
        "rim_rgb": (255, 255, 255),
        "rim_alpha": 28,
        "accent": "#14B8A6",
        "accent_hover": "#2DD4BF",
        "accent_soft": "#103536",
        "accent_text": "#041614",
        "quick": "#38BDF8",
        "quick_soft": "#112D3F",
        "smart": "#F59E0B",
        "smart_soft": "#3B2B10",
        "danger": "#F43F5E",
        "danger_soft": "#3D1622",
        "success": "#22C55E",
        "text": "#F1F5F9",
        "text_secondary": "#94A3B8",
        "text_muted": "#64748B",
        "keycap_bg": "#1F2A38",
        "keycap_border": "#334459",
        "swatch": ("#0F141B", "#14B8A6", "#38BDF8", "#F59E0B"),
    },
    ("ink_jade", "light"): {
        "name": "ink_jade",
        "mode": "light",
        "canvas": "#F4F7FA",
        "canvas_alpha": 246,
        "sidebar": "#EBF0F5",
        "card": "#FFFFFF",
        "card_hover": "#F8FAFC",
        "input": "#FFFFFF",
        "border": "#D8E2EC",
        "rim_rgb": (15, 23, 42),
        "rim_alpha": 24,
        "accent": "#0D8A7B",
        "accent_hover": "#0F766E",
        "accent_soft": "#DFF5F1",
        "accent_text": "#FFFFFF",
        "quick": "#0284C7",
        "quick_soft": "#E0F2FE",
        "smart": "#D97706",
        "smart_soft": "#FEF3C7",
        "danger": "#E11D48",
        "danger_soft": "#FFE4E6",
        "success": "#16A34A",
        "text": "#0F172A",
        "text_secondary": "#475569",
        "text_muted": "#64748B",
        "keycap_bg": "#EEF2F6",
        "keycap_border": "#CBD5E1",
        "swatch": ("#F4F7FA", "#0D8A7B", "#0284C7", "#D97706"),
    },
    ("cyber_prism", "dark"): {
        "name": "cyber_prism",
        "mode": "dark",
        "canvas": "#0B0E17",
        "canvas_alpha": 240,
        "sidebar": "#080A12",
        "card": "#141B2D",
        "card_hover": "#1B243B",
        "input": "#0E1422",
        "border": "#263354",
        "rim_rgb": (56, 189, 248),
        "rim_alpha": 64,
        "accent": "#38BDF8",
        "accent_hover": "#60D3FF",
        "accent_soft": "#122B45",
        "accent_text": "#061320",
        "quick": "#818CF8",
        "quick_soft": "#1F2248",
        "smart": "#FBBF24",
        "smart_soft": "#3D2E0F",
        "danger": "#FB7185",
        "danger_soft": "#3F1726",
        "success": "#34D399",
        "text": "#F8FAFC",
        "text_secondary": "#94A3C4",
        "text_muted": "#64749B",
        "keycap_bg": "#1B2540",
        "keycap_border": "#334776",
        "swatch": ("#0B0E17", "#38BDF8", "#818CF8", "#FB7185"),
    },
    ("cyber_prism", "light"): {
        "name": "cyber_prism",
        "mode": "light",
        "canvas": "#F3F6FD",
        "canvas_alpha": 246,
        "sidebar": "#E8EEFA",
        "card": "#FFFFFF",
        "card_hover": "#F8FAFF",
        "input": "#FFFFFF",
        "border": "#D4DDF2",
        "rim_rgb": (79, 70, 229),
        "rim_alpha": 30,
        "accent": "#2563EB",
        "accent_hover": "#1D4ED8",
        "accent_soft": "#E0EAFF",
        "accent_text": "#FFFFFF",
        "quick": "#6366F1",
        "quick_soft": "#E6E8FF",
        "smart": "#D97706",
        "smart_soft": "#FEF3C7",
        "danger": "#E11D48",
        "danger_soft": "#FFE4E6",
        "success": "#16A34A",
        "text": "#0F172A",
        "text_secondary": "#475577",
        "text_muted": "#647496",
        "keycap_bg": "#ECF1FA",
        "keycap_border": "#C4D1EB",
        "swatch": ("#F3F6FD", "#2563EB", "#6366F1", "#E11D48"),
    },
    ("studio_paper", "dark"): {
        "name": "studio_paper",
        "mode": "dark",
        "canvas": "#141416",
        "canvas_alpha": 242,
        "sidebar": "#101012",
        "card": "#1D1D21",
        "card_hover": "#25252B",
        "input": "#17171A",
        "border": "#2E2E35",
        "rim_rgb": (255, 255, 255),
        "rim_alpha": 26,
        "accent": "#3B82F6",
        "accent_hover": "#60A5FA",
        "accent_soft": "#172540",
        "accent_text": "#FFFFFF",
        "quick": "#38BDF8",
        "quick_soft": "#132939",
        "smart": "#F59E0B",
        "smart_soft": "#38290E",
        "danger": "#EF4444",
        "danger_soft": "#3A1618",
        "success": "#22C55E",
        "text": "#F4F4F5",
        "text_secondary": "#A1A1AA",
        "text_muted": "#71717A",
        "keycap_bg": "#27272C",
        "keycap_border": "#3F3F46",
        "swatch": ("#141416", "#3B82F6", "#A1A1AA", "#F59E0B"),
    },
    ("studio_paper", "light"): {
        "name": "studio_paper",
        "mode": "light",
        "canvas": "#FAFAF9",
        "canvas_alpha": 248,
        "sidebar": "#F2F2F0",
        "card": "#FFFFFF",
        "card_hover": "#F7F7F5",
        "input": "#FFFFFF",
        "border": "#E4E4E7",
        "rim_rgb": (24, 24, 27),
        "rim_alpha": 22,
        "accent": "#2563EB",
        "accent_hover": "#1D4ED8",
        "accent_soft": "#DBEAFE",
        "accent_text": "#FFFFFF",
        "quick": "#0284C7",
        "quick_soft": "#E0F2FE",
        "smart": "#D97706",
        "smart_soft": "#FEF3C7",
        "danger": "#DC2626",
        "danger_soft": "#FEE2E2",
        "success": "#16A34A",
        "text": "#18181B",
        "text_secondary": "#52525B",
        "text_muted": "#71717A",
        "keycap_bg": "#F4F4F5",
        "keycap_border": "#D4D4D8",
        "swatch": ("#FAFAF9", "#2563EB", "#52525B", "#D97706"),
    },
}


def windows_prefers_light() -> bool:
    """Detect Windows 10/11 app light theme preference without external packages."""
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return bool(value)
    except OSError:
        return False


def resolve_mode(color_mode: str | None) -> str:
    if color_mode == "light":
        return "light"
    if color_mode == "auto":
        return "light" if windows_prefers_light() else "dark"
    return "dark"


def palette(theme: str | None = "ink_jade", color_mode: str | None = "dark") -> dict:
    name = theme if theme in THEMES else "ink_jade"
    mode = resolve_mode(color_mode)
    return dict(_PALETTES[(name, mode)])


def hex_to_rgb(color: str) -> tuple[int, int, int]:
    raw = color.lstrip("#")
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def argb(color: str | tuple[int, int, int], alpha: int = 255) -> int:
    """Pack alpha + RGB into 32-bit GDI+ ARGB integer."""
    r, g, b = hex_to_rgb(color) if isinstance(color, str) else color
    return ((alpha & 0xFF) << 24) | ((r & 0xFF) << 16) | ((g & 0xFF) << 8) | (b & 0xFF)
