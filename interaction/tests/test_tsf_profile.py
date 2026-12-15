"""Exercise the native installer without executing any registration API."""
from contextlib import nullcontext
import ctypes
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest


IME = Path(__file__).resolve().parents[1] / "ime"
spec = importlib.util.spec_from_file_location("tsf", IME / "native/tsf.py")
tsf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tsf)


@pytest.fixture(autouse=True)
def api(monkeypatch):
    fake = Mock(spec=tsf._Tsf)
    fake.list_profiles.return_value = []
    fake.list_categories.return_value = []
    fake.user_enabled.return_value = True
    monkeypatch.setattr(tsf, "_api", lambda: nullcontext(fake))
    monkeypatch.setattr(tsf, "_machine_profiles", set)
    monkeypatch.setattr(tsf, "machine_enabled", lambda: False)
    monkeypatch.setattr(tsf, "_system_dll", lambda name: pytest.fail(f"unexpected DLL {name}"))
    return fake


def profile(lang=tsf.LANGID, guid=tsf.PROFILE, flags=0):
    return SimpleNamespace(langid=lang, guid=guid, flags=flags)


def test_tsf_profile_identity_and_abi_match_manifest():
    info = json.loads((IME / "pime/ime.json").read_text(encoding="utf-8"))
    assert info["guid"] == tsf.PROFILE and info["name"] == tsf.NAME
    assert info["locale"] == "zh-Hans-CN" and tsf.TIP == "0804:" + tsf.CLSID + info["guid"]
    assert str(tsf._Guid.parse(tsf.PROFILE)) == tsf.PROFILE
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert ctypes.sizeof(tsf._Profile) == 88
        assert tsf._Profile.flags.offset == 80


def test_registration_enables_mix_without_selecting_default_keyboard(monkeypatch):
    invoke = Mock(return_value=0)
    monkeypatch.setattr(tsf, "_call", invoke)
    native = tsf._Tsf("profiles", "categories")
    path = "C:\\输入法\\图标🎨.ico"
    native.register_profile(path)
    args = invoke.call_args.args
    assert args[:2] == ("profiles", 8)
    assert str(args[2].contents) == tsf.CLSID and args[3].value == tsf.LANGID
    assert str(args[4].contents) == tsf.PROFILE
    assert [x.value for x in args[5:]] == [
        tsf.NAME, len(tsf.NAME), path, len(path) + 1, 0, None, 0, 1, 0,
    ]
    native.unregister_profile()
    args = invoke.call_args.args
    assert args[:2] == ("profiles", 9)
    assert str(args[4].contents) == tsf.PROFILE and args[-1].value == 0


def test_repair_only_enables_single_machine_profile(monkeypatch):
    invoke = Mock(return_value=0)
    monkeypatch.setattr(tsf, "_call", invoke)
    monkeypatch.setattr(tsf, "_system_dll", lambda _: "ole")
    monkeypatch.setattr(tsf, "_create", lambda *args: nullcontext("language"))
    native = tsf._Tsf("profiles", "categories")
    native.enable_machine_profile()
    invoke.assert_called_once()
    args = invoke.call_args.args
    assert args[:2] == ("language", 19)
    assert str(args[2].contents) == tsf.CLSID and args[3].value == 0x804
    assert str(args[4].contents) == tsf.PROFILE and args[5].value == 1


def test_profile_status_keeps_registration_enablement_and_activation_separate(api):
    assert not tsf.status()["registered"]
    api.list_profiles.return_value = [profile(flags=2), profile(lang=0x0404)]
    api.list_categories.return_value = [tsf.KEYBOARD]
    state = json.loads(json.dumps(tsf.status()))
    assert state["registered"] and state["enabled"] and state["keyboard"]
    assert not state["active"]
    assert state["foreign_profiles"] == ["0404:" + tsf.CLSID + tsf.PROFILE]
    api.list_profiles.return_value = [profile(flags=3)]
    assert tsf.status()["active"]


def test_shared_service_is_protected_even_on_a_restricted_desktop(api, monkeypatch):
    monkeypatch.setattr(tsf, "_machine_profiles", lambda: {tsf.TIP, "0404:" + tsf.CLSID + tsf.PROFILE})
    state = tsf.status()
    assert state["registered"] and not state["enumerated"]
    with pytest.raises(RuntimeError):
        tsf.register(str(IME / "pime/ime.json"))
    with pytest.raises(RuntimeError):
        tsf.unregister()
    api.register_profile.assert_not_called()
    api.category.assert_not_called()
    api.unregister_profile.assert_not_called()


def test_categories_lifecycle_and_idempotent_removal(api):
    icon = str(IME / "pime/ime.json")
    tsf.register(icon)
    api.register_profile.assert_called_once_with(icon)
    assert api.category.call_args_list == [call(g, True) for g in tsf.CATEGORIES]
    api.reset_mock()
    api.list_profiles.return_value = [profile()]
    api.list_categories.return_value = tsf.CATEGORIES
    tsf.unregister()
    assert api.category.call_args_list == [call(g, False) for g in reversed(tsf.CATEGORIES)]
    api.unregister_profile.assert_called_once()
    api.list_profiles.return_value = []
    api.list_categories.return_value = []
    tsf.unregister()
    api.unregister_profile.assert_called_once()


def test_partial_registration_rolls_back_only_successful_steps(api):
    api.category.side_effect = [None, OSError("denied"), None]
    with pytest.raises(OSError, match="denied"):
        tsf.register(str(IME / "pime/ime.json"))
    assert api.category.call_args_list == [
        call(tsf.KEYBOARD, True), call(tsf.CATEGORIES[1], True), call(tsf.KEYBOARD, False),
    ]
    api.unregister_profile.assert_called_once()


def test_user_toggles_never_set_default_or_clear_existing_layouts(api, monkeypatch):
    install = Mock(return_value=1)
    monkeypatch.setattr(tsf, "_system_dll", lambda _: SimpleNamespace(InstallLayoutOrTip=install))
    with pytest.raises(RuntimeError):
        tsf.enable()
    install.assert_not_called()
    api.list_profiles.return_value = [profile()]
    tsf.enable()
    api.refresh_user.assert_called_once_with()
    tsf.disable()
    assert install.call_args_list == [call("0x" + tsf.TIP, 0), call("0x" + tsf.TIP, 1)]
    install.return_value = 0
    with pytest.raises(OSError, match="InstallLayoutOrTip"):
        tsf.enable()
