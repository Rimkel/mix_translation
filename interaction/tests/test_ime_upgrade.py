"""Isolated x86 Rime upgrades. All input is synthetic, with no TSF or user profile."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from test_ime_server import embedded, server


PROBE = """
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd()))
import server

manager = server.configure(Path(sys.argv[1]))
from input_methods.mix_translation.focus import InputTarget
from input_methods.mix_translation.translation_ime import TranslationTextService
TranslationTextService.current_target = lambda self: InputTarget(12, 34, 56, True)
TranslationTextService._offline_fixture = True
client = server.SimpleNamespace(guid=server.GUID, isWindows8Above=True,
                                isMetroApp=False, isUiLess=False, isConsole=False)
service = manager.createService(client, server.GUID)
service.handleRequest(dict(method="onActivate", isKeyboardOpen=True))
assert server.check_schema(service)["bits"] == 32
commits = []
for char in "nihao ":
    vk = ord(char.upper())
    states = [0] * 256
    key = dict(keyCode=vk, charCode=ord(char), repeatCount=1, scanCode=0,
               keyStates=states, isExtended=False)
    for direction, mask in (("Down", 128), ("Up", 0)):
        states[vk] = mask
        handled = service.handleRequest(dict(method="filterKey" + direction, **key))["return"]
        assert handled or direction == "Up"
        if handled:
            row = service.handleRequest(dict(method="onKey" + direction, **key))
            if char == "o" and direction == "Down":
                assert len(row["candidateList"]) == int(sys.argv[2])
                assert row["candidateList"][0] == "你好"
            if row.get("commitString"):
                commits.append(row["commitString"])
assert commits == ["你好"]
service.handleRequest(dict(method="onDeactivate"))
"""


@pytest.fixture
def restart(embedded):
    package, args = embedded
    profile = Path(args[-1])
    env = dict(os.environ)
    env.pop("DEEPSEEK_API_KEY", None)

    def run(count=7, user_dict=True):
        settings = dict(candidate_count=count, user_dict=user_dict)
        (profile / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        subprocess.run([args[0], "-B", "-X", "utf8", "-c", PROBE, str(profile), str(count)],
                       cwd=package, env=env, timeout=45, check=True)

    return profile / "PIME/Rime", run


def test_legacy_patches_and_changes_to_page_size_preserve_customizations(restart):
    directory, run = restart
    (directory / "default.custom.yaml").write_text(
        "patch:\n  schema_list:\n    - schema: pinyin_simp\n", encoding="utf-8")
    (directory / "pinyin_simp.custom.yaml").write_text(
        'patch:\n  "translator/enable_user_dict": false\n', encoding="utf-8")
    customized = directory / "PIME.custom.yaml"
    edited = customized.read_bytes() + b"  style/inline_preedit: composition\n"
    customized.write_bytes(edited)
    try:
        run()
        marker = directory / "pinyin_simp.userdb" / "keep.txt"
        marker.write_bytes(b"test")
        for count, learning in ((5, False), (9, True), (7, True)):
            run(count, learning)
            assert marker.read_bytes() == b"test"
            assert customized.read_bytes() == edited
            schema = (directory / "pinyin_simp.schema.yaml").read_text("utf-8")
            assert f"enable_user_dict: {str(learning).lower()}" in schema
    finally:
        customized.unlink()
    run()


@pytest.mark.parametrize("filename", ["pinyin_simp.prism.bin", "pinyin_simp.schema.yaml",
                                      "pinyin_simp.table.bin"])
def test_incomplete_deployment_repairs_before_first_key(restart, filename):
    directory, run = restart
    broken = directory / filename
    # With another .bin still present, the upstream Rime wrapper may report
    # pinyin_simp while returning no candidates or rejecting every key.
    broken.unlink()
    run()
    assert broken.stat().st_size > 0
    broken.write_bytes(b"")
    run()
    assert broken.stat().st_size > 0
    run()


def test_bad_settings_and_non_utf8_user_patch_do_not_break_startup(tmp_path):
    (tmp_path / "settings.json").write_bytes(b"[" * 4000 + b"]" * 4000)
    assert server._ui_prefs(tmp_path) == (7, True)
    custom = tmp_path / "default.custom.yaml"
    custom.write_bytes(b"\xff")
    assert not server._write_managed_yaml(custom, "patch:\n  menu/page_size: {}\n", 7)
    assert custom.read_bytes() == b"\xff"
