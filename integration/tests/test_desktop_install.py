"""Filesystem-only upgrade and rollback. Never touch a real startup item or TIP."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from integration.desktop_install import MANIFEST, inventory, replace_desktop, verify
from integration.desktop_settings import Settings, defaults
from integration.startup import save_preferences


def package(path, java):
    for relative in ("integration/manager.py", "runtime/pythonw.exe", "agent.jar", "jre/bin/java.exe"):
        source = path / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(java)
    (path / MANIFEST).write_text(json.dumps(inventory(path)))
    return path


def test_upgrade_rollback_and_unknown_file_protection(tmp_path):
    profile = tmp_path / "用户目录" / "MixTranslationIME"
    first = package(tmp_path / "1.0", b"first")
    second = package(tmp_path / "1.1", b"second")
    root = replace_desktop(profile, first)
    settings = Settings(profile)
    settings.save(dict(defaults(), target="ko", login=False))
    assert replace_desktop(profile, second) == root
    assert (root / "agent.jar").read_bytes() == b"second"
    replace_desktop(profile, second, rollback=True)
    assert (root / "agent.jar").read_bytes() == b"first"
    assert Settings(profile).data == settings.data
    foreign = (root / "user-file")
    foreign.write_bytes(b"keep")
    with pytest.raises(RuntimeError):
        replace_desktop(profile, second)
    assert foreign.read_bytes() == b"keep"


def test_corrupt_kit_cannot_replace_previous_install(tmp_path):
    profile = tmp_path / "MixTranslationIME"
    source = package(tmp_path / "source", b"first")
    installed = replace_desktop(profile, source)
    (source / "agent.jar").write_bytes(b"modified")
    with pytest.raises(RuntimeError):
        replace_desktop(profile, source)
    verify(installed)


def test_login_changed_back_if_disk_unwritable(tmp_path):
    settings = Settings(tmp_path)
    with patch("integration.startup.set_login", return_value=True) as login, \
            patch.object(settings, "save", side_effect=PermissionError()):
        with pytest.raises(PermissionError):
            save_preferences(tmp_path, settings, dict(defaults(), login=False))
    assert [args.args[1] for args in login.call_args_list] == [False, True]
