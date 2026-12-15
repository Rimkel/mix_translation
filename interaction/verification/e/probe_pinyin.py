"""Offline PIME/Rime check. Synthetic focus and key packets, no desktop I/O.

Run with the installed embedded python.exe and an isolated profile. Tests can
also pass the path to a temporary copy of the Python runtime as argument two.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from uuid import uuid4


CASES = (
    ("qq.exe", "Chrome_WidgetWin_1", False),
    ("weixin.exe", "Qt51514QWindowIcon", False),
    ("chrome.exe", "Chrome_RenderWidgetHostHWND", True),
    ("msedge.exe", "Chrome_WidgetWin_1", False),
    ("Codex.exe", "Chrome_WidgetWin_1", False),
    ("unregistered.exe", "CustomDocument", True),
    ("unregistered.exe", "Edit", True),
)


def exercise(manager, image, control, child):
    import server
    from input_methods.mix_translation import focus
    from input_methods.mix_translation.translation_ime import TranslationTextService

    target = focus.input_target(100, 200, 101 if child else 100, control, 0, 200)
    if not target or not target.allow_translation:
        raise RuntimeError("Unexpected permissions for TSF composition")
    original = TranslationTextService.current_target
    TranslationTextService.current_target = lambda self: target
    # This process only drives synthetic input packets with an isolated profile.
    TranslationTextService._offline_fixture = True
    try:
        with server.sessions(manager) as dispatch:
            cid = str(uuid4())
            seq = 0
            commits = []
            private = False

            def rpc(method, **args):
                nonlocal seq
                seq += 1
                reply = dispatch(cid, json.dumps(dict(method=method, seqNum=seq, **args)))
                if not reply["success"] or reply["seqNum"] != seq:
                    raise RuntimeError(f"Failed {method} at {seq}")
                if reply.get("commitString"):
                    commits.append(reply["commitString"])
                if private and (reply.get("compositionString") or reply.get("compositionCursor")):
                    raise RuntimeError("Translation preedit leaked")
                return reply

            def press(vk, char=0, ctrl=False):
                states = [0] * 256
                states[17] = 128 if ctrl else 0
                key = dict(keyCode=vk, charCode=char, repeatCount=1, scanCode=0,
                           keyStates=states, isExtended=False)
                for value, direction in ((128, "Down"), (0, "Up")):
                    states[vk] = value
                    result = rpc("filterKey" + direction, **key)
                    reply = rpc("onKey" + direction, **key) if result.get("return") else None
                    if direction == "Down":
                        down = reply
                return down

            rpc("init", id=server.GUID, isWindows8Above=True, isConsole=False,
                isMetroApp=False, isUiLess=False)
            rpc("onActivate", isKeyboardOpen=True)
            for code in b"NIHAO":
                result = press(code, code + 32)
                if not result or not result.get("compositionString") or commits:
                    raise RuntimeError("Letter leaked or committed prematurely")
            if result["candidateList"][0] != "你好":
                raise RuntimeError("Missing first candidate")
            press(32, 32)
            target = target._replace(epoch=1)
            if not press(78, 110) or not press(73, 105):
                raise RuntimeError("First syllable after refocus rejected")
            press(49, 49)
            private = True
            english = "Let's play together after dinner."
            for n in range(3):
                if "翻译模式" not in press(118, ctrl=True)["showMessage"]["message"]:
                    raise RuntimeError("Translation opt-in failed")
                for word in (b"NI", b"HAO"):
                    for code in word:
                        press(code, code + 32)
                    selected = press(32, 32)
                if "你好" not in selected["showMessage"]["message"]:
                    raise RuntimeError("Missing private draft")
                if english not in press(119, ctrl=True)["showMessage"]["message"]:
                    raise RuntimeError("Missing preview")
                if n == 0:
                    target = target._replace(epoch=target.epoch + 2)
                elif n == 1:
                    rpc("onCompositionTerminated", forced=True)
                if commits != ["你好", "你"]:
                    raise RuntimeError("Early commit")
                confirmation = press(121, ctrl=True)
                if n == 2 and confirmation.get("commitString") != english:
                    raise RuntimeError("No confirmed commit")
                press(121, ctrl=True)
            rpc("onDeactivate")
            if commits != ["你好", "你", english]:
                raise RuntimeError("Unexpected commit")
            return dict(client=image, control=control, commits=commits,
                        focus_round_trip_blocked=True, forced_end_blocked=True,
                        duplicate_blocked=True, packets=seq)
    finally:
        TranslationTextService.current_target = original
        TranslationTextService._offline_fixture = False


if __name__ == "__main__":
    base = Path(sys.argv[2]) if len(sys.argv) == 3 else Path(sys.executable).parents[1]
    sys.path.insert(0, str(base))
    import server
    profile = Path(sys.argv[1]).resolve()
    if profile.exists():
        raise RuntimeError("Use a fresh test profile")
    output = sys.stdout
    with open(os.devnull, "w") as quiet, redirect_stdout(quiet), redirect_stderr(quiet):
        manager = server.configure(profile)
        records = [exercise(manager, *case) for case in CASES]
    print(json.dumps(dict(at=datetime.now(timezone.utc).isoformat(), synthetic_focus=True,
                          editor_write_attempted=False, clients=records), indent=2), file=output)
