"""Native DLL validation gates. No real COM registration or input activation."""
import ctypes as ct
import importlib.util
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


HERE = Path(__file__).resolve().parents[1] / "ime/native"
spec = importlib.util.spec_from_file_location("native_check", HERE / "check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def test_installed_path_uses_native_program_files_for_both_architectures(monkeypatch):
    monkeypatch.setenv("ProgramW6432", "native")
    monkeypatch.setenv("ProgramFiles", "redirected")
    assert check._installed_path() == Path("native/MixTranslationIME") / check.RELATIVE


def test_rejects_arbitrary_paths_and_missing_registration():
    installed = HERE / "unknown.dll"
    with pytest.raises(RuntimeError, match="COM registration"):
        check._choose(None, installed, False)
    with pytest.raises(ValueError, match="original"):
        check._choose(HERE / "rogue.dll", installed, True)


@pytest.mark.parametrize("stage", ["digest", "trust", "factory"])
def test_verification_precedes_loading_even_for_staged_binary(monkeypatch, stage):
    path = check.STAGED
    monkeypatch.setattr(check, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(check, "_installed_path", lambda: HERE / "installed.dll")
    monkeypatch.setattr(check, "_registered_path_matches", lambda _: False)
    monkeypatch.setattr(check, "_choose", lambda *args: path)
    monkeypatch.setattr(check, "_locked_file", lambda _: BytesIO(b"fixture"))
    if stage != "digest":
        monkeypatch.setattr(check, "file_digest", lambda *_: SimpleNamespace(
            hexdigest=lambda: check.HASHES[check.ARCH]))
    trust = Mock(side_effect=OSError("trust failure") if stage == "trust" else None)
    instantiate = Mock()
    monkeypatch.setattr(check, "_authenticode", trust)
    monkeypatch.setattr(check, "_instantiate", instantiate)
    monkeypatch.setattr(check.tsf, "status", lambda: {"registered": False})
    if stage == "factory":
        result = check.check(path)
        trust.assert_called_once()
        instantiate.assert_called_once_with(path)
        assert result["text_input_processor"] and not result["activated"]
        assert not result["com_registered"]
    else:
        with pytest.raises((ValueError, OSError)):
            check.check(path)
        assert trust.call_count == (stage == "trust")
        instantiate.assert_not_called()


def test_only_creates_and_releases_processor_without_calling_activate(monkeypatch):
    ole = Mock()
    ole.CoInitializeEx.return_value = 0
    monkeypatch.setattr(check, "_system_dll", lambda _: ole)

    def factory(clsid, iid, output):
        assert str(clsid._obj) == check.tsf.CLSID and str(iid._obj) == str(check._FACTORY)
        output._obj.value = 1
        return 0

    calls = []

    def invoke(obj, slot, *args):
        calls.append((obj.value, slot))
        if slot == 3:
            assert not args[0] and str(args[1].contents) == str(check._PROCESSOR)
            ct.cast(args[2], ct.POINTER(ct.c_void_p))[0] = 2
        return 0

    module = SimpleNamespace(DllGetClassObject=Mock(side_effect=factory))
    monkeypatch.setattr(ct, "WinDLL", lambda *args, **kwargs: module, raising=False)
    monkeypatch.setattr(check.tsf, "_call", invoke)
    check._instantiate(check.STAGED)
    assert calls == [(1, 3), (2, 2), (1, 2)]
    ole.CoUninitialize.assert_called_once()
