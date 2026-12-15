"""Choose a whole-line OCR candidate; profile names are not language detection.

Scores from different recognizers are uncalibrated. Native-script evidence and a
base-model tie preference reduce substitutions, but cannot prove correctness.
All nonblank candidates remain in debug metadata, including low-score results.
"""
from __future__ import annotations

import math


def confidence(value):
    if value is None:
        return None
    result = float(value)
    return max(0.0, min(1.0, result)) if math.isfinite(result) else None


def _hangul(char):
    return ("\u1100" <= char <= "\u11ff" or "\u3130" <= char <= "\u318f"
            or "\ua960" <= char <= "\ua97f" or "\uac00" <= char <= "\ud7ff")


def _cyrillic(char):
    return ("\u0400" <= char <= "\u052f" or "\u2de0" <= char <= "\u2dff"
            or "\ua640" <= char <= "\ua69f")


def _native(item):
    return ((item["profile"] == "ko" and any(map(_hangul, item["text"])))
            or (item["profile"] == "ru" and any(map(_cyrillic, item["text"]))))


def _score(item):
    return item["confidence"] if item["confidence"] is not None else -1.0


def _content_length(item):
    # Ignore whitespace/punctuation so a line of separators cannot look like
    # good character coverage. This counts observed code points, not words or
    # an inferred source language.
    return sum(char.isalnum() for char in item["text"])


def _complete_candidate(candidates, eligible, winner):
    """Prefer a credible whole-line result over a near-score tiny fragment.

    CTC mean confidence describes only the emitted characters: one correct
    character may score higher than a complete sentence. A high-score candidate
    with at least six content characters can therefore veto a result containing
    at most 35% as many, when its score is within 0.05. This is deliberately
    limited to severe collapse, not a general preference for longer text.
    """
    fragment = _content_length(candidates[winner])
    complete = [i for i in eligible if i != winner
                and (candidates[i]["profile"] == "base" or _native(candidates[i]))
                and _score(candidates[i]) >= 0.90
                and _score(candidates[winner]) - _score(candidates[i]) <= 0.05 + 1e-9
                and _content_length(candidates[i]) >= 6
                and _content_length(candidates[i]) - fragment >= 5
                and fragment <= _content_length(candidates[i]) * 0.35]
    if complete:
        return max(complete, key=lambda i: _score(candidates[i]))
    return winner


# Only visually close glyphs, not transliteration. In particular Д/Я/т do not
# become D/R/t. Extending this to arbitrary ASCII would hide real short replies.
_LOOKALIKES = str.maketrans({
    "А": "A", "В": "B", "С": "C", "Е": "E", "Н": "H", "К": "K",
    "М": "M", "О": "O", "Р": "P", "Т": "T", "Х": "X",
    "а": "a", "с": "c", "е": "e", "о": "o", "р": "p", "х": "x", "у": "y",
})


def select_candidate(candidates):
    """Return (index, reason), preserving a low-score result rather than deleting it."""
    nonblank = [i for i, item in enumerate(candidates) if item["text"].strip()]
    if not nonblank:
        return 0, "all_candidates_blank"
    base = next((i for i in nonblank if candidates[i]["profile"] == "base"), None)
    eligible = nonblank
    if base is not None:
        eligible = [base] + [i for i in nonblank if i != base and _native(candidates[i])]
    score = lambda i: _score(candidates[i])
    winner = max(eligible, key=score)
    if base is None:
        native = [i for i in nonblank if _native(candidates[i])]
        if native:
            supported = max(native, key=score)
            # A wrong recognizer may emit Latin lookalikes with a slightly
            # higher mean score, e.g. Korean npnBeT versus Russian привет.
            if score(supported) >= score(winner) - 0.05:
                complete = _complete_candidate(candidates, eligible, supported)
                if complete != supported:
                    return complete, "complete_candidate_over_truncated_result"
                return supported, "native_script_near_best_score"
    complete = _complete_candidate(candidates, eligible, winner)
    if complete != winner:
        return complete, "complete_candidate_over_truncated_result"
    if base is not None and winner != base:
        text = candidates[base]["text"]
        letters = [char for char in text if char.isalpha()]
        ascii_letters = letters and all(char.isascii() for char in letters)
        # Short Latin strings have many Cyrillic lookalikes: OK / ОК, A / А.
        lookalike = (ascii_letters and candidates[winner]["profile"] == "ru"
                     and candidates[winner]["text"].translate(_LOOKALIKES) == text)
        if lookalike and score(base) >= 0 and score(winner) <= score(base) + 0.12:
            return base, "base_tie_or_latin_lookalike_guard"
    return winner, "best_supported_script_score" if base is not None else "best_available_score"
