"""Versioned, single-writer desktop preferences. No key or OCR text is persisted."""
import json
import os
from pathlib import Path
from uuid import uuid4

from interaction.ime.pime.mix_control import defaults, validated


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
