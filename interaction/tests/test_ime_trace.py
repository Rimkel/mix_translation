"""Read-only checks of the recorded Notepad runs, not a new desktop/TSF test."""
from datetime import datetime
import json
from pathlib import Path, PureWindowsPath

import pytest


EVIDENCE = Path(__file__).resolve().parents[1] / "verification/e"
ENGLISH = "Let's play together after dinner."


def load(name):
    rows = [json.loads(line) for line in (EVIDENCE / name).read_text("utf-8").splitlines()]
    times = [datetime.fromisoformat(row["time"]) for row in rows]
    assert all(t.utcoffset() is not None for t in times) and times == sorted(times)
    engine = rows[0]
    assert engine["event"] == "engine" and engine["bits"] == 32 and engine["rime"]
    assert engine["schema"] == "pinyin_simp" and engine["service"] == "TranslationTextService"
    assert engine["hwnd"] and all(row["hwnd"] == engine["hwnd"] and
                                  row["sample"] == name[:2] for row in rows)
    assert rows[-1]["event"] == "closed"
    return rows


def verified_steps(name, output):
    rows = load(name)
    engine, bound, *steps, verification, disarmed, closed = rows
    assert bound["event"] == "bound" and bound["document"] == ""
    assert PureWindowsPath(bound["path"]).name.lower() == "notepad.exe"
    assert bound["control"] and bound["pid"] and bound["runtime_id"]
    assert all(s["event"] == "step" and s["document"] == "" for s in steps)
    assert [s["commit"] for s in steps if s["commit"]] == [output]
    assert steps[-1]["commit"] == verification["document"] == output
    assert verification["event"] == "verified" and verification["method"] == "UIA.ValuePattern.SetValue"
    assert disarmed["event"] == "disarmed"
    return steps


def test_e1_ordinary_selection_reached_notepad():
    chosen, = verified_steps("e1-live.jsonl", "你好")
    assert chosen["action"] == "choose" and chosen["commit"] in chosen["candidates"]
    assert chosen["mode"] is False and chosen["draft"] == "" and chosen["preview"] is None


def test_e2_only_confirmation_after_repreview_reached_notepad():
    steps = verified_steps("e2-verified.jsonl", ENGLISH)
    assert all(s["mode"] is True for s in steps)
    assert steps[0]["action"] == "mode" and steps[0]["draft"] == ""
    choices = [s for s in steps if s["action"] == "choose"]
    words = ["吃完", "饭", "再", "一起", "玩"]
    assert len(choices) == len(words)
    original = ""
    for word, choice in zip(words, choices):
        original += word
        assert word in choice["candidates"] and choice["draft"] == original
        assert choice["preview"] is None

    in_progress, first, second = [s for s in steps if s["action"] == "preview"]
    assert steps.index(choices[-2]) < steps.index(in_progress) < steps.index(choices[-1])
    assert "玩" in in_progress["candidates"] and in_progress["preview"] is None
    assert first["draft"] == second["draft"] == original + "。"
    assert first["preview"] == second["preview"] == ENGLISH
    edits = steps[steps.index(first) + 1:steps.index(second)]
    assert [s["draft"] for s in edits] == [original, original + "。"]
    assert all(s["action"] == "edit" and s["preview"] is None for s in edits)
    assert first["version"] < edits[0]["version"] < edits[1]["version"] == second["version"]
    confirm, = [s for s in steps if s["action"] == "confirm"]
    assert steps[-2:] == [second, confirm]
    assert confirm["draft"] == "" and confirm["preview"] is None


@pytest.mark.parametrize("name,reason", [
    ("e1-first.jsonl", "uia_focused_control_not_edit_or_document"),
    ("e2-live.jsonl", "activity_monitor_lost"),
])
def test_rejected_attempts_never_show_a_commit_or_successful_write(name, reason):
    rows = load(name)
    assert rows[-2]["event"] == "disarmed" and rows[-2]["reason"] == reason
    assert not any(r["event"] == "verified" or r.get("commit") or r.get("document") for r in rows)
    if name == "e1-first.jsonl":
        assert not any(r["event"] in ("bound", "step") for r in rows)
    else:
        assert rows[-3]["action"] == "choose" and rows[-3]["draft"] == "吃完"


def test_e3_installed_service_and_desktop_have_separate_evidence():
    record = json.loads((EVIDENCE / "e3-installed.json").read_text("utf-8"))
    assert datetime.fromisoformat(record["at"]).utcoffset() is not None
    assert record["launcher_handshake"] and record["files_verified"] == 155
    for arch in ("x86", "x64"):
        factory = record[arch]
        assert factory["arch"] == arch and factory["authenticode"] and factory["com_registered"]
        assert factory["factory"] and factory["text_input_processor"] and not factory["activated"]
    local = record["local_process"]
    assert local["activate_hr"] == local["foreground_hr"] == local["active_query_hr"] == 0
    assert local["active_matches"] and local["keyboard_matches"] and local["loaded_after"]
    fresh = record["fresh_process"]
    assert fresh["user_enabled"] and fresh["registered"] and fresh["keyboard"]
    assert fresh["tip"] == record["before"]["tip"]
    assert not fresh["enabled"] and not fresh["active"]  # pre-repair baseline


def test_repaired_profile_is_already_active_before_probe_and_in_fresh_process():
    old = json.loads((EVIDENCE / "e3-installed.json").read_text("utf-8"))
    record = json.loads((EVIDENCE / "e3-repaired.json").read_text("utf-8"))
    assert datetime.fromisoformat(record["at"]) > datetime.fromisoformat(old["at"])
    assert record["files_verified"] == old["files_verified"] and record["launcher_handshake"]
    for arch in ("x86", "x64"):
        assert record[arch]["sha256"] == old[arch]["sha256"]
        assert record[arch]["authenticode"] and record[arch]["com_registered"]
    for state in (record["before"], record["fresh_process"]):
        assert state["tip"] == old["fresh_process"]["tip"]
        assert state["machine_enabled"] and state["user_enabled"]
        assert state["enumerated"] and state["enabled"] and state["active"] and state["keyboard"]
        assert not state["foreign_profiles"]
    assert record["before"]["pipe"] and record["before"]["startup"]
    local = record["local_process"]
    assert local["loaded_before"] and local["loaded_after"]
    assert local["active_matches"] and local["keyboard_matches"] and local["flags"] == 3


def test_e3_private_launcher_fixture_is_not_an_editor_write():
    record = json.loads((EVIDENCE / "e3-launcher.json").read_text("utf-8"))
    assert record["channel"] == "PIMELauncher RPC" and record["packets"] == 143
    assert record["words"] == ["吃完", "饭", "再", "一起", "玩"]
    assert record["duplicate_blocked"] and record["stale_confirmation_blocked"]
    assert record["commits"] == [ENGLISH]
    assert not record["inline_composition"] and not record["editor_write_attempted"]
