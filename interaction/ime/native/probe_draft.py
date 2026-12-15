"""Legacy offline-only probe for the fixed-translation PIME installation.

Focus a blank Notepad body first. The installed backend enforces its ordinary
target check. This process consumes all replies, including the commit, itself.
For Java-backed versions use tests/test_ime_server.py with an isolated profile.
"""
from datetime import datetime, timezone
import json
import subprocess
import sys

import manage
import tsf


ENGLISH = "Let's play together after dinner."
WORDS = (("chiwan", "吃完"), ("fan", "饭"), ("zai", "再"), ("yiqi", "一起"), ("wan", "玩"))


def exercise(pipe):
    seq = 0
    commits, words = [], []

    def rpc(method, **packet):
        nonlocal seq
        seq += 1
        request = dict(method=method, seqNum=seq, **packet)
        pipe.write((json.dumps(request) + "\n").encode("ascii"))
        reply = json.loads(pipe.readline(128 * 1024))
        if not reply.get("success") or reply.get("seqNum") != seq:
            raise RuntimeError(f"RPC failed at {method} #{seq}")
        if reply.get("compositionString"):
            raise RuntimeError("Unexpected inline composition")
        if reply.get("commitString"):
            commits.append((seq, reply["commitString"]))
        return reply

    def press(code, ctrl=False):
        states = [0] * 256
        states[17] = 128 if ctrl else 0
        char = code + 32 if 65 <= code <= 90 else code if 48 <= code <= 57 or code == 32 else 0
        key = dict(keyCode=code, charCode=char, repeatCount=1, scanCode=0,
                   keyStates=states, isExtended=False)
        for state, direction in ((128, "Down"), (0, "Up")):
            states[code] = state
            if not rpc("filterKey" + direction, **key).get("return"):
                raise RuntimeError("Key rejected. Keep the blank Notepad body focused.")
            reply = rpc("onKey" + direction, **key)
            if direction == "Down":
                down = reply
        return down

    rpc("init", id=tsf.PROFILE, isWindows8Above=True, isMetroApp=False,
        isUiLess=False, isConsole=False)
    rpc("onActivate", isKeyboardOpen=True)
    # An updated installation must never send this historical test sentence
    # to a live Java session. Only the legacy offline banner permits the probe.
    if "选词后按 Ctrl+F8" not in press(118, True).get("showMessage", {}).get("message", ""):
        rpc("onDeactivate")
        raise RuntimeError("Legacy offline probe only. Run tests/test_ime_server.py instead.")
    for spelling, expected in WORDS:
        for code in spelling.upper().encode("ascii"):
            result = press(code)
        candidates = [word.split("    〔")[0].strip() for word in result["candidateList"]]
        if expected not in candidates:
            raise RuntimeError(f"{spelling}: unexpected candidates {candidates}")
        draft = press(49 + candidates.index(expected))["showMessage"]["message"]
        words.append(expected)
        if "".join(words) not in draft:
            raise RuntimeError("Unexpected retained draft")
    if ENGLISH not in press(119, True)["showMessage"]["message"]:
        raise RuntimeError("Missing preview")
    press(8)
    press(121, True)  # stale after backspace
    if commits:
        raise RuntimeError("Early or stale commit")
    for code in b"WAN":
        press(code)
    press(32)
    press(119, True)
    confirmation = press(121, True)
    press(121, True)  # no second commit
    rpc("onDeactivate")
    if commits != [(confirmation["seqNum"], ENGLISH)]:
        raise RuntimeError("Expected exactly one confirmed English commit")
    return dict(at=datetime.now(timezone.utc).isoformat(), channel="PIMELauncher RPC",
                packets=seq, words=words, inline_composition=False, stale_confirmation_blocked=True,
                commits=[ENGLISH], duplicate_blocked=True, editor_write_attempted=False)


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        installed = manage.machine.check_owner()
        if any(name.endswith(("/mix_control.py", "/java_preview.py")) for name in installed):
            raise SystemExit("当前安装使用 Java，请运行隔离的 test_ime_server.py，禁止在线探测样例正文。")
        with open(manage.PIPE, "r+b", buffering=0) as connection:
            print(json.dumps(exercise(connection), indent=2))
    else:
        raise SystemExit(subprocess.run([sys.executable, "-B", __file__, "--worker"],
                                        timeout=20).returncode)
