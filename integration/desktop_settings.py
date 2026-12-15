"""Versioned, single-writer desktop preferences. No key or OCR text is persisted."""
import json
import os
from pathlib import Path
from uuid import uuid4

from interaction.ime.pime.mix_control import KEYS, VERSION, preferences


def defaults():
    return dict(version=VERSION, target="en", hotkeys=dict(KEYS), login=True, self_authors="我",
                ocr_languages="base", opacity=90)


def validated(data):
    if (not isinstance(data, dict) or data.keys() != defaults().keys()
            or type(data["version"]) is not int or data["version"] != VERSION
            or type(data["login"]) is not bool or type(data["opacity"]) is not int
            or not 40 <= data["opacity"] <= 100 or data["ocr_languages"] not in ("base", "base,ko")
            or not isinstance(data["self_authors"], str) or len(data["self_authors"]) > 200
            or not data["self_authors"].isprintable()
            or not isinstance(data["hotkeys"], dict)
            or any(type(value) is not str for value in data["hotkeys"].values())
            or not isinstance(data["target"], str)):
        raise ValueError("设置无效，请检查昵称、透明度和快捷键")
    names = [n.strip() for n in data["self_authors"].replace("，", ",").split(",") if n.strip()]
    names = list(dict.fromkeys(["我", *names]))
    if len(",".join(names)) > 200:
        raise ValueError("昵称列表过长")
    return {**data, **preferences(data), "self_authors": ",".join(names)}


class Settings:
    def __init__(self, profile: Path):
        self.path = profile / "settings.json"
        self.warning = ""
        self.data = defaults()
        try:
            with self.path.open("rb") as f:
                raw = f.read(8193)
            if len(raw) > 8192:
                raise ValueError()
            self.data = validated(json.loads(raw))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, RecursionError):
            self.warning = "设置损坏或版本不兼容，已恢复安全默认值，请检查后保存"
            self.data["login"] = False

    def save(self, data):
        new = validated(data)
        temp = self.path.with_name(f".settings-{uuid4().hex}.tmp")
        try:
            with temp.open("x", encoding="utf-8") as f:
                json.dump(new, f, ensure_ascii=False, indent=2, allow_nan=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)
        self.data, self.warning = new, ""
