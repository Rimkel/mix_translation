"""Confirm weak, unlabelled OCR fragments before they become chat events.

This is a one-frame observation filter, not a message tracker. Two identical
rows are independent. The tracker still owns scroll alignment and message IDs.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
import unicodedata

from .models import Observation
from .protocol import validate_timestamp


# Protect common short replies even if their confidence is low and they vanish
# before another capture. Unlisted replies are delayed only when *also* weak.
_REPLIES = frozenset(unicodedata.normalize("NFKC",
    "ok okay kk k yes no y n go gogo help wait stop hi hey ty thx np gg ggs wp "
    "ggwp glhf gj gl hf lol brb afk omw rdy pls run back "
    "好 好的 行 在 嗯 对 是 不 不行 来 走 等 等等 收到 谢谢 哈哈 冲 快 救命 "
    "はい いいえ 了解 おけ うん ありがとう 네 응 ㅇㅋ ㄱㄱ ㅋㅋ да нет ок"
).split())
_NUMBER = re.compile(r"[+-]?\d+(?:[./:\-]\d+)?%?")
_LABEL = re.compile(r"^(?:\[[^\]]+\]|[^:]+:|@\S)")


def _protected(text: str) -> bool:
    word = text.strip("!?.。！？").casefold()
    return (text in {"?", "!", "?!", "!!", "??", "..."} or word in _REPLIES or bool(_NUMBER.fullmatch(word))
            or bool(_LABEL.match(text)))


@dataclass(frozen=True)
class _Row:
    key: str
    bbox: tuple[float, float, float, float]
    accepted: bool


def _distance(before, after):
    # Keep consecutive reads in the same visual slot. A matching string in a
    # different row cannot confirm this one. Do not infer scroll from noise.
    x, y, r, b = before
    x2, y2, r2, b2 = after
    tolerance = max(2.0, min(b-y, b2-y2) * 0.45)
    deltas = (abs(x-x2), abs(y-y2), abs(r-r2), abs(b-b2))
    return sum(deltas) if max(deltas) <= tolerance else None


class ObservationGate:
    """Per-session, ordered input. Store at most one bounded frame of short rows.

    A single weak read may disappear, so this trades some recall of transient
    low-confidence text for fewer spurious translations. A second read requires
    a new capture timestamp, not a repeated call on the same frame.
    """

    MAX_ROWS = 128
    MAX_GAP_SECONDS = 3.0

    def __init__(self, continuity_seconds=10.0):
        self._rows: list[_Row] = []
        self._time: datetime | None = None
        self._continuity_seconds = continuity_seconds
        self.stats = dict.fromkeys(("deferred", "confirmed", "discarded", "overflow"), 0)

    @property
    def pending(self) -> bool:
        return any(not row.accepted for row in self._rows)

    def clear(self):
        """Forget the last frame. Never emit unconfirmed text at shutdown."""
        self.stats["discarded"] += sum(not row.accepted for row in self._rows)
        self._rows = []
        self._time = None

    def filter(self, observations, captured_at: str) -> list[Observation]:
        now = datetime.fromisoformat(validate_timestamp(captured_at).replace("Z", "+00:00"))
        if self._time is not None:
            gap = (now-self._time).total_seconds()
            if not 0 <= gap <= self._continuity_seconds:
                self.clear()
            elif gap > self.MAX_GAP_SECONDS:
                # Expire only unconfirmed reads. An already accepted row stays
                # visible across periodic checks for the life of its track.
                self.stats["discarded"] += sum(not row.accepted for row in self._rows)
                self._rows = [row for row in self._rows if row.accepted]
        previous = self._rows.copy()
        current = []
        output = []
        for item in observations:
            compact = "".join(item.raw_text.split())
            if item.author_hint or not 1 <= len(compact) <= 4:
                output.append(item)
                continue
            key = unicodedata.normalize("NFKC", compact)
            if _protected(key):
                output.append(item)
                continue

            # Match only the previous frame, once per row. Newly accepted
            # observations never rewrite strings, coordinates or confidence.
            matches = ((distance, i) for i, row in enumerate(previous) if row.key == key
                       and (distance := _distance(row.bbox, item.bbox)) is not None)
            best = min(matches, default=None)
            prior = previous.pop(best[1]) if best is not None else None
            weak = item.ocr_confidence is not None and item.ocr_confidence < 0.4
            accepted = not weak or (prior is not None and (prior.accepted or now > self._time))
            if accepted:
                output.append(item)
                if prior is not None and not prior.accepted:
                    self.stats["confirmed"] += 1
            elif prior is None:
                self.stats["deferred"] += 1
            if len(current) < self.MAX_ROWS:
                current.append(_Row(key, tuple(item.bbox), accepted))
            elif not accepted:
                self.stats["overflow"] += 1
                self.stats["discarded"] += 1

        self.stats["discarded"] += sum(not row.accepted for row in previous)
        self._rows, self._time = current, now
        return output
