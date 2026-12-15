"""Conservative geometry-based message boundaries for one chat column.

OCR boxes describe text, not game-native messages. Same-row boxes are joined in
reading order. Close indented continuations are merged; when the capture's right
edge is known, a full-width line can also continue at the same left edge.
Ambiguous lines remain separate observations, retaining all text.
This deliberately does not infer player identity or replies. Author hints remain
unset: a colon alone is insufficient evidence that a prefix is a player name.
"""

from __future__ import annotations

import re
import math
from numbers import Real
from dataclasses import dataclass, field

from .models import OCRBox, Observation


def _is_cjk(char: str) -> bool:
    return bool(char) and (
        "\u2e80" <= char <= "\u9fff"
        or "\uf900" <= char <= "\ufaff"
        or "\u3040" <= char <= "\u30ff"
        or "\uff00" <= char <= "\uffef"
    )


def _join_text(left: str, right: str) -> str:
    if not left:
        return right
    if not right:
        return left
    if left[-1].isspace() or right[0].isspace():
        return left + right
    if (_is_cjk(left[-1]) and _is_cjk(right[0])) or right[0] in ",.!?;:，。！？；：、)]}」』】":
        return left + right
    if left[-1] in "([{「『【":
        return left + right
    return left + " " + right


def _bounds(boxes: list[OCRBox]) -> tuple[float, float, float, float]:
    return (
        min(box.bbox[0] for box in boxes),
        min(box.bbox[1] for box in boxes),
        max(box.bbox[2] for box in boxes),
        max(box.bbox[3] for box in boxes),
    )


def _confidence(boxes: list[OCRBox]) -> float | None:
    known = [box for box in boxes if box.confidence is not None]
    if not known:
        return None
    weights = [max(1, len(box.text.strip())) for box in known]
    return sum(float(box.confidence) * weight for box, weight in zip(known, weights)) / sum(weights)


@dataclass
class _Row:
    boxes: list[OCRBox] = field(default_factory=list)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return _bounds(self.boxes)

    @property
    def text(self) -> str:
        text = ""
        for box in sorted(self.boxes, key=lambda box: box.bbox[0]):
            text = _join_text(text, box.text.strip())
        return text


def _same_row(row: _Row, box: OCRBox) -> bool:
    _, top, _, bottom = row.bbox
    _, box_top, _, box_bottom = box.bbox
    height = max(1.0, bottom - top)
    box_height = max(1.0, box_bottom - box_top)
    overlap = max(0.0, min(bottom, box_bottom) - max(top, box_top))
    return overlap >= 0.55 * min(height, box_height) and abs((top + bottom) - (box_top + box_bottom)) <= 0.7 * max(height, box_height)


# Used as a visual layout clue only, never as proof of authorship.
_LABEL = re.compile(r"^(?:\[[^\]\n]{1,24}\]\s*)?[^\s:\[\]：]{1,32}[:：]\s*\S")


def _continuation(group: list[_Row], row: _Row, frame_width: float | None = None) -> bool:
    first, previous = group[0], group[-1]
    if not _LABEL.match(first.text) or _LABEL.match(row.text):
        return False
    left, top, right, bottom = row.bbox
    base_left, base_top, base_right, base_bottom = first.bbox
    previous_left, previous_top, previous_right, previous_bottom = previous.bbox
    height = max(1.0, base_bottom - base_top)
    row_height = max(1.0, bottom - top)
    previous_height = max(1.0, previous_bottom - previous_top)
    gap = top - previous_bottom
    # Detectors expand adjacent line boxes; slight overlap is ordinary jitter,
    # not a new message. Keep well below the same-row overlap threshold (0.55).
    if not (-0.25 * min(height, previous_height) <= gap <= 0.65 * min(height, previous_height)):
        return False
    if not (0.55 <= row_height / height <= 1.8):
        return False
    compact = "".join(row.text.split())
    unfinished = not previous.text.rstrip().rstrip('"\'”’」』)]}').endswith((".", "!", "?", "。", "！", "？", ";", "；"))
    # When a question/statement has ended, indentation alone is weak evidence
    # that a short reply belongs to the speaker on the preceding line.
    if not unfinished and len(compact) < 5:
        return False
    indented = 0.65 * height <= left - base_left and left <= base_right - 0.5 * height
    if indented:
        # Subsequent continuation rows must align with the first continuation.
        return len(group) == 1 or abs(left - group[1].bbox[0]) <= 0.5 * height
    # Flush-left wrapping needs an explicit right-edge reference. Inferring it
    # from the widest OCR box would make any long independent line look wrapped.
    if frame_width is None or abs(left-base_left) > 0.25 * min(height, row_height):
        return False
    if len(group) > 1 and abs(left-group[1].bbox[0]) > 0.25 * height:
        return False
    available = frame_width-previous_left
    previous_width = previous_right-previous_left
    near_right = (available > 0 and previous_width >= 0.85 * available
                  and 0 <= frame_width-previous_right <= max(1.25 * previous_height, 0.04 * available))
    # A short bare reply is still a separate message even below a full-width
    # labelled line. Completed sentences do not establish soft wrapping either.
    return (near_right and unfinished and len(compact) >= 5
            and right-left >= 2 * row_height)


def group_messages(boxes: list[OCRBox], *, frame_width: float | None = None) -> list[Observation]:
    """Return observed message candidates without deleting low-confidence text.

    Coordinates stay in original image space. Confidence is a character-weighted
    mean over available OCR scores, not a calibrated message probability. Blank
    OCR boxes contain no message text and are ignored. This supports a single
    left-to-right chat column; RTL/vertical/multi-column layouts need a custom
    boundary policy. frame_width is the known right edge in the same coordinate
    space as the boxes (the crop width when x=0). Without it, flush-left lines
    remain separate. When geometry cannot distinguish two messages from wrapping,
    each row is emitted independently.
    """
    if frame_width is not None and (isinstance(frame_width, bool) or not isinstance(frame_width, Real)
                                    or not math.isfinite(frame_width) or frame_width <= 0):
        raise ValueError("frame_width must be a positive finite right edge or null")
    rows: list[_Row] = []
    for box in sorted((box for box in boxes if box.text.strip()), key=lambda box: (box.bbox[1], box.bbox[0])):
        matches = [row for row in rows if _same_row(row, box)]
        if matches:
            min(matches, key=lambda row: abs(row.bbox[1] - box.bbox[1])).boxes.append(box)
        else:
            rows.append(_Row([box]))
    rows.sort(key=lambda row: (row.bbox[1], row.bbox[0]))

    groups: list[list[_Row]] = []
    for row in rows:
        if groups and _continuation(groups[-1], row, frame_width):
            groups[-1].append(row)
        else:
            groups.append([row])

    observations: list[Observation] = []
    for group in groups:
        group_boxes = [box for row in group for box in row.boxes]
        observations.append(Observation(
            raw_text="\n".join(row.text for row in group),
            bbox=_bounds(group_boxes),
            ocr_confidence=_confidence(group_boxes),
            author_hint=None,
            metadata={
                "layout_strategy": "conservative-wrap-v2",
                "frame_width": frame_width,
                "line_count": len(group),
                "lines": [{
                    "text": row.text,
                    "bbox": list(row.bbox),
                    "ocr_confidence": _confidence(row.boxes),
                    "boxes": [{"text": box.text, "bbox": list(box.bbox), "ocr_confidence": box.confidence,
                               **({"ocr": box.metadata["ocr"]} if "ocr" in box.metadata else {})}
                              for box in row.boxes],
                } for row in group],
            },
        ))
    return observations
