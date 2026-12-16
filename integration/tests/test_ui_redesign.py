"""Tests for Mix Design System 1.0 themes, Icon A branding, horizontal layout, and GDI+ HUDs."""
from __future__ import annotations

import json
import os
from pathlib import Path
import struct
from unittest.mock import Mock

import pytest

from integration import manager
from integration.desktop_settings import Settings, defaults, validated
from interaction.ime.pime.mix_theme import THEMES, COLOR_MODES, palette


def test_legacy_v1_settings_migrates_cleanly_with_ui_defaults(tmp_path):
    legacy = {
        "version": 1,
        "target": "ja",
        "hotkeys": dict(defaults()["hotkeys"]),
        "login": True,
        "self_authors": "我,Alice",
        "ocr_languages": "base",
        "opacity": 88,
    }
    (tmp_path / "settings.json").write_text(json.dumps(legacy), encoding="utf-8")
    store = Settings(tmp_path)
    assert not store.warning
    assert store.data["target"] == "ja"
    assert store.data["theme"] == "ink_jade"
    assert store.data["color_mode"] == "dark"
    assert store.data["candidate_count"] == 7
    assert store.data["custom_hud"] is True
    assert store.data["user_dict"] is True


@pytest.mark.parametrize("bad", [
    {"theme": "neon_unknown"},
    {"color_mode": "sepia"},
    {"candidate_count": 6},
    {"candidate_count": True},
    {"custom_hud": "yes"},
    {"user_dict": 1},
])
def test_invalid_ui_preferences_are_rejected(bad):
    with pytest.raises(ValueError):
        validated(dict(defaults(), **bad))


def test_brand_ico_contains_all_required_sizes():
    ico_path = Path(__file__).resolve().parents[2] / "interaction/ime/pime/icon.ico"
    raw = ico_path.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", raw, 0)
    assert reserved == 0 and kind == 1 and count == 6
    sizes = []
    for i in range(count):
        w, h = struct.unpack_from("<BB", raw, 6 + i * 16)
        sizes.append(256 if w == 0 else w)
    assert sizes == [16, 24, 32, 48, 64, 256]


def test_settings_navigation_preserves_unsaved_changes_and_routes_session_actions(monkeypatch):
    from PySide6.QtWidgets import QApplication, QPushButton
    from integration.settings_window import SettingsWindow

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    desktop = Mock(warning="")
    desktop.settings.data = defaults()
    desktop.status.return_value = dict(target="en", message="待机", smart={})
    window = SettingsWindow(desktop)
    window.show()
    try:
        nav = {button.text(): button for button in window._nav_buttons}
        assert nav["翻译与热键"].isChecked() and window.target.isVisible()
        assert {name: field.text() for name, field in window.fields.items()} == defaults()["hotkeys"]
        window.set_target("ja")
        window.fields["toggle"].setText("Ctrl+Shift+F7")

        nav["高级与隐私"].click()
        assert window.login.isVisible() and not window.target.isVisible()
        nav["输入与外观"].click()
        assert window.color_mode.isVisible() and not window.login.isVisible()
        nav["智能会话"].click()
        assert window.switch.isVisible() and not window.color_mode.isVisible()
        desktop.action.assert_not_called()
        controls = {button.text(): button for button in window.findChildren(QPushButton) if button.isVisible()}
        controls["隐藏或显示"].click()
        desktop.action.assert_called_once_with("hide")
        controls["找回悬浮窗"].click()
        desktop.restore.assert_called_once_with()

        nav["翻译与热键"].click()
        assert window.target.isVisible() and not window.switch.isVisible()
        assert window.target.currentData() == "ja"
        assert window.fields["toggle"].text() == "Ctrl+Shift+F7"
        assert desktop.settings.data == defaults()
        desktop.settings.save.assert_not_called()
    finally:
        window.close()
        app.processEvents()


def test_settings_window_switches_themes_and_saves_typing_prefs(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from integration.tray import Desktop
    from integration.tests.test_desktop import Registry

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("integration.settings_window.ROOT", tmp_path)
    app = QApplication.instance() or QApplication([])
    engine, store = manager.Engine(tmp_path), Settings(tmp_path)
    ui = Desktop(app, Mock(), engine, store, True)
    ui.keys.user = Registry()
    ui.show_settings()
    window = ui.window
    try:
        for theme_code in THEMES:
            for mode in COLOR_MODES:
                window._select_theme(theme_code)
                window.color_mode.setCurrentIndex(window.color_mode.findData(mode))
                assert palette(theme_code, mode)["name"] == theme_code
        window._select_theme("cyber_prism")
        window.color_mode.setCurrentIndex(window.color_mode.findData("light"))
        window.candidate_count.setCurrentIndex(window.candidate_count.findData(9))
        window.custom_hud.setChecked(False)
        window.user_dict.setChecked(False)
        window.save()

        reloaded = Settings(tmp_path).data
        assert reloaded["theme"] == "cyber_prism"
        assert reloaded["color_mode"] == "light"
        assert reloaded["candidate_count"] == 9
        assert reloaded["custom_hud"] is False
        assert reloaded["user_dict"] is False
        status = ui.status()
        assert status["theme"] == "cyber_prism"
        assert status["candidate_count"] == 9
    finally:
        window.close()
        ui.close()
        engine.close()


@pytest.mark.skipif(os.name != "nt", reason="GDI+ requires Windows")
def test_gdiplus_candidate_and_preview_surfaces_render_nonzero_pixels():
    from interaction.ime.pime.candidate_window import render_candidate_surface, render_mode_flash_surface
    from interaction.ime.pime.preview_window import render_preview_surface

    for theme in THEMES:
        for mode in ("dark", "light"):
            with render_candidate_surface(
                candidates=["晚安", "晚按", "弯岸", "宛安", "万安", "玩安", "婉安"],
                cursor=0,
                preedit="wan'an",
                badge="中 · Mix",
                theme=theme,
                color_mode=mode,
                scale=1.0,
            ) as surf:
                assert surf.width > 200 and surf.height > 50
                assert any(surf.bgra_bytes())

            with render_preview_surface(
                "快捷翻译 · 英语\nGood night!\nCtrl+F10 确认上屏 · Esc 取消",
                theme=theme,
                color_mode=mode,
                scale=1.0,
                remaining_seconds=15.0,
                total_duration=30.0,
            ) as surf:
                assert surf.width > 180 and surf.height > 70
                assert any(surf.bgra_bytes())

    with render_mode_flash_surface("EN", theme="ink_jade", color_mode="dark") as surf:
        assert surf.width > 30 and surf.height > 20
        assert any(surf.bgra_bytes())
