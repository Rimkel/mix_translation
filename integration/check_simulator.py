"""Check one complete playback of the bundled 20-line simulator against a local run.

python -m integration.check_simulator <run-directory> [--details]
The optional details include actual OCR and translation text. Use only on test data.
"""
from __future__ import annotations

import argparse
from collections import Counter
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import sys
import unicodedata


REFERENCE = Path(__file__).resolve().parents[1] / "capture/samples/simulator/chat_zh_ja_ko.json"


def compact(text):
    return "".join(c for c in text if not c.isspace() and not unicodedata.category(c).startswith("P"))


def author(text):
    match = re.match(r"^\s*([^:：\n]{1,16})[:：]", text)
    return match[1].strip() if match else None


def align(expected, actual):
    """Maximize order-preserving text similarity, keeping repeated OKs separate."""
    scores = [[0.0] * (len(actual) + 1) for _ in range(len(expected) + 1)]
    pairs = set()
    for i, left in enumerate(expected, 1):
        for j, right in enumerate(actual, 1):
            best = max(scores[i - 1][j], scores[i][j - 1])
            ratio = SequenceMatcher(None, compact(left), compact(right), autojunk=False).ratio()
            value = scores[i - 1][j - 1] + ratio + 0.05 * (left == right)
            if ratio >= 0.45 and value > best:
                best = value
                pairs.add((i, j))
            scores[i][j] = best
    i, j = len(expected), len(actual)
    result = []
    while i or j:
        if (i, j) in pairs:
            i, j = i - 1, j - 1
            result.append((i, j))
        elif j and (not i or scores[i][j] == scores[i][j - 1]):
            j -= 1
            result.append((None, j))
        else:
            i -= 1
            result.append((i, None))
    return reversed(result)


def journal(path, kind):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            event = json.loads(line)
            if event["type"] != kind or event["schema_version"] != "1.0":
                raise ValueError(f"Unexpected event in {path.name}")
            yield event["session_id"], event["payload"]


def check(folder, details=False):
    references = json.loads(REFERENCE.read_text(encoding="utf-8"))["messages"]
    expected = [r["text"] for r in references]
    revisions, outputs = {}, {}
    duplicates = 0
    for session, p in journal(folder / "observed.jsonl", "chat.observed"):
        history = revisions.setdefault((session, p["message_id"]), {})
        duplicates += p["revision"] in history
        history.setdefault(p["revision"], p)
    if len({session for session, _ in revisions}) > 1:
        raise ValueError("Expected a single session")
    translated = folder / "translated.jsonl"
    if translated.exists():
        for session, p in journal(translated, "chat.translated"):
            outputs.setdefault((session, p["source_message_id"], p["source_revision"]), p)
    # Keep first-seen message order, but compare the latest revision of each message.
    latest = [(history[max(history)], outputs.get((*key, max(history)), {}))
              for key, history in revisions.items()]
    actual = [p["raw_text"] for p, _ in latest]
    counts = Counter(dict.fromkeys(("exact", "whitespace_only", "punctuation_or_space",
                                    "review", "missing", "extra"), 0))
    rows, correct_authors, matched_ok = [], 0, 0
    for i, j in align(expected, actual):
        left = expected[i] if i is not None else None
        right = actual[j] if j is not None else None
        if left is None:
            kind = "extra"
        elif right is None:
            kind = "missing"
        elif left == right:
            kind = "exact"
        elif "".join(left.split()) == "".join(right.split()):
            kind = "whitespace_only"
        elif compact(left) == compact(right):
            kind = "punctuation_or_space"
        else:
            kind = "review"
        counts[kind] += 1
        correct_authors += bool(author(left or "") and author(left) == author(right or ""))
        matched_ok += left == "OK" and compact(right or "") == "OK"
        row = {"ref": references[i]["id"] if i is not None else None, "match": kind}
        if j is not None:
            p, out = latest[j]
            row.update(position=j + 1, revision=p["revision"], status=out.get("status", "missing"))
            if details:
                row.update(author_hint=p.get("author_hint"), translation=out.get("translated_text"))
        if details:
            row.update(expected=left, observed=right)
        rows.append(row)
    return {
        "scope": "One full simulator playback. Approximate ordered alignment for review. "
                 "Ready counts are Java responses, not proof of translation quality or UI display.",
        "reference_messages": len(expected), "observed_ids": len(latest),
        "additional_revisions": sum(len(h) - 1 for h in revisions.values()),
        "duplicate_observations": duplicates, "alignment": counts,
        "normalized_matches": sum(counts[k] for k in ("exact", "whitespace_only", "punctuation_or_space")),
        "named_references": sum(bool(author(x)) for x in expected),
        "matching_name_before_colon": correct_authors,
        "nonempty_author_hints": sum(bool(p.get("author_hint")) for p, _ in latest),
        "expected_OK": expected.count("OK"), "observed_OK": sum(compact(t) == "OK" for t in actual),
        "aligned_OK": matched_ok, "translated_file": translated.exists(),
        "latest_translation_status": Counter(out.get("status", "missing") for _, out in latest),
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--details", action="store_true", help="Print actual text for manual review")
    args = parser.parse_args()
    try:
        report = check(args.run_dir, args.details)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(f"Cannot read a complete v1 simulator run ({type(exc).__name__})")
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
