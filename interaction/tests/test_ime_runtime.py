"""Real PIME/Rime RPC checks. No Windows input is injected or sent to a window."""
import json
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest


ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".ime-runtime/python/python3/python.exe"
pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not PYTHON.is_file(),
    reason="Windows with the local PIME runtime staged by ime/prepare.py is required",
)
MODE, TRANSLATE, CONFIRM = 118, 119, 121
ENGLISH = "Let's play together after dinner."


@pytest.fixture(scope="module")
def runtime():
    with subprocess.Popen(
        [str(PYTHON), "-B", "-X", "utf8", "ime/worker.py"], cwd=ROOT,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
    ) as child, ThreadPoolExecutor(max_workers=1) as reader:
        def receive():
            line = reader.submit(child.stdout.readline).result(timeout=30)
            assert line, f"PIME worker exited ({child.poll()})"
            return json.loads(line)

        def send(packet):
            child.stdin.write(json.dumps(packet) + "\n")
            child.stdin.flush()
            return receive()

        try:
            metadata = receive()
            assert metadata["bits"] == 32 and metadata["schema"] == "pinyin_simp"
            assert metadata["service"] == "TranslationTextService" and metadata["rime"]
            yield send
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
            assert child.returncode == 0


@pytest.fixture
def key(runtime):
    assert runtime("reset") == {"reset": True}

    def press(vk, expected_commit=""):
        # Check both key phases via the worker for every key, including letters.
        reply = runtime(vk)
        assert reply["commit"] == expected_commit, (vk, reply)
        return reply

    return press


def spell(key, pinyin):
    for char in pinyin.upper():
        state = key(ord(char))
    assert state["spelling"] and state["candidates"]
    return state


def select(key, pinyin, word):
    candidates = spell(key, pinyin)["candidates"]
    assert word in candidates, (pinyin, candidates)
    selection = key(ord("1") + candidates.index(word))
    assert not selection["spelling"] and not selection["candidates"]
    return selection


def test_native_pinyin_space_commits_chinese_only_in_ordinary_mode(key):
    state = spell(key, "nihao")
    assert not state["mode"] and state["candidates"][0] == "你好"
    assert key(0x20, "你好")["draft"] == ""


def test_native_rime_segments_are_private_until_one_explicit_confirmation(key):
    assert key(MODE)["mode"]
    prefix = ""
    for pinyin, word in [("chiwan", "吃完"), ("fan", "饭"), ("zai", "再"),
                         ("yiqi", "一起"), ("wan", "玩")]:
        prefix += word
        assert select(key, pinyin, word)["draft"] == prefix
    assert key(0xBE)["draft"] == "吃完饭再一起玩。"
    preview = key(TRANSLATE)
    assert preview["preview"] == ENGLISH and preview["draft"] == "吃完饭再一起玩。"
    result = key(CONFIRM, ENGLISH)
    assert not result["draft"] and result["preview"] is None
    key(CONFIRM)


def test_native_active_spelling_and_edited_preview_cannot_commit(key):
    key(MODE)
    select(key, "fan", "饭")
    spell(key, "wan")
    assert key(TRANSLATE)["preview"] is None
    key(CONFIRM)
    selected = key(0x20)
    assert key(TRANSLATE)["preview"] == ENGLISH
    changed = key(0x08)
    assert changed["version"] > selected["version"] and changed["preview"] is None
    assert key(CONFIRM)["draft"] == changed["draft"]


@pytest.mark.parametrize("cancel", [0x0D, 0x1B, "reset"], ids=["enter", "escape", "deactivate"])
def test_native_unconfirmed_english_never_leaks_across_cancellation(key, runtime, cancel):
    key(MODE)
    select(key, "fan", "饭")
    assert key(TRANSLATE)["preview"] == ENGLISH
    if cancel == "reset":
        assert runtime(cancel) == {"reset": True}
    else:
        # VK_RETURN is a protocol-only negative case, never a desktop keystroke.
        key(cancel)
    result = key(CONFIRM)
    assert result["preview"] is None
    assert result["draft"] == ("饭" if cancel == 0x0D else "")
