"""Check a relocation, cold activation and cleanup. Only --real-api sends one fixture."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from integration.desktop_install import replace_desktop, stop
from integration.desktop_settings import Settings, defaults


def run(kit, real_api=False):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    env.pop("DEEPSEEK_API_KEY", None)
    with TemporaryDirectory(prefix="Mix 快译 test ") as tmp:
        profile = Path(tmp) / "MixTranslationIME"
        root = replace_desktop(profile, kit / "desktop")
        settings = Settings(profile)
        settings.save(dict(defaults(), login=False, hotkeys=dict(defaults()["hotkeys"],
                                                                 session="", reselect="", hide="")))
        assert root == profile / "desktop" and not (profile / "java-session.json").exists()
        embedded = kit / "interaction/.ime-runtime/python"
        env["LOCALAPPDATA"] = str(profile)
        probe = """
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from input_methods.mix_translation import mix_control as client, java_preview
from input_methods.mix_translation.ime_draft import DraftBuffer
assert client.snapshot()["state"] == "stopped" and java_preview.binding() is None
start = time.monotonic()
client.open_settings()
standby = client.snapshot()
assert standby["state"] == "idle" and not standby["smart"] and java_preview.binding() is None
print("管理器冷启动至待机 ms",round((time.monotonic()-start)*1000),flush=True)
if sys.argv[-1] == "api":
    state = client.prepare()
    assert state["state"] == "ready" and not state["smart"]
    print("Java 启动 ms",state["started_ms"],flush=True)
    draft = DraftBuffer()
    draft.append("晚安")
    start = time.monotonic()
    preview = java_preview.Preview(None,draft,language="en")
    output = preview.future.result(timeout=35)
    assert output and preview.label == "快捷翻译 · 英语"
    print("DeepSeek 单次合成样例预览 ms",round((time.monotonic()-start)*1000),
          "目标",preview.label,"英文结果",output.casefold().strip(" .!") in ("good night","goodnight"))
"""
        try:
            subprocess.run([embedded / "python3/python.exe", "-I", "-B", "-X", "utf8", "-c", probe,
                            "api" if real_api else "standby"], env=env, cwd=embedded, timeout=85, check=True)
        finally:
            stop(profile)
        assert not (profile / "java-session.json").exists()
        assert not list(profile.glob("service-*"))
        assert not list(profile.glob("*.log"))
        print("已退出并撤销绑定，未启动 OCR")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    parser.add_argument("--real-api", action="store_true", help="发送固定样例“晚安”给 DeepSeek")
    args = parser.parse_args()
    run(args.kit.resolve(), args.real_api)
