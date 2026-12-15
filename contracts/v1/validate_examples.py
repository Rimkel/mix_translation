"""Validate checked-in contract examples. Requires: pip install jsonschema."""
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

root = Path(__file__).resolve().parent
schema = json.loads((root / "event.schema.json").read_text(encoding="utf-8"))
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema, format_checker=FormatChecker())
count = 0
for path in sorted((root / "examples").glob("*.jsonl")):
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{path}: UTF-8 BOM forbidden"
    for lineno, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        assert line.strip(), f"{path}:{lineno}: blank JSONL line"
        row = json.loads(line)
        errors = sorted(validator.iter_errors(row), key=lambda e: list(map(str, e.path)))
        assert not errors, f"{path}:{lineno}: " + "; ".join(e.message for e in errors)
        if row["type"] == "draft.requested":
            payload = row["payload"]
            digest = hashlib.sha256(payload["original_text"].encode("utf-8")).hexdigest()
            assert digest == payload["original_text_sha256"], f"{path}:{lineno}: hash mismatch"
        count += 1
print(f"Validated {count} JSONL events against Draft 2020-12 schema, formats, and request hashes.")
