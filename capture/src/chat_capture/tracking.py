"""Bounded geometric OCR tracking with separate accepted/latest text.

Local IDs never establish player identity. Visible equivalent anchors determine
motion; hidden records follow it for a bounded number of frames/seconds.
Ambiguous movement emits possible duplicates rather than silently losing text.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from difflib import SequenceMatcher
import math
import re
from statistics import median
import unicodedata
from uuid import uuid4

from .models import Observation
from .protocol import validate_timestamp


@dataclass
class _Record:
    accepted: Observation
    bbox: tuple[float, float, float, float]
    message_id: str
    last_seen: datetime
    revision: int = 1
    missed: int = 0
    clipped_key: str | None = None
    clipped_offset: float = 0.0


_FORMAT_SPACE = re.compile(r"(?<![a-zA-Z]{2}) | (?![a-zA-Z]{2})")
_NEGATION = re.compile(r"\b(?:no|not|never|cannot)\b|(?<=[a-z])n['’]t\b", re.IGNORECASE)


def _text_key(text):
    """Association only: tolerate width/spacing jitter, never rewrite raw_text.

    Keys are compared within ordered, geometrically aligned frame observations.
    There is deliberately no global set of seen text keys.
    """
    # A gap between English words can distinguish "now here" from "nowhere".
    # Still tolerate OCR spacing around punctuation, within CJK/Hangul and
    # between isolated letters. Fold runs of spaces before retaining a boundary.
    value = " ".join(unicodedata.normalize("NFKC", text).split())
    return _FORMAT_SPACE.sub("", value)


_DIGIT_GLYPHS = str.maketrans({"l": "1", "I": "1", "O": "0", "o": "0"})


def _compatible_content(before, after, *, clipped=False, ocr_digit_glyph=False):
    """Protect explicit content changes from fuzzy correction/suppression."""
    a, b = _text_key(before), _text_key(after)
    if a != b and a.replace(" ", "") == b.replace(" ", ""):
        return False
    if (len(_NEGATION.findall(unicodedata.normalize("NFKC", before))) !=
            len(_NEGATION.findall(unicodedata.normalize("NFKC", after)))):
        return False
    if ":" in a and ":" in b and a.split(":", 1)[0] != b.split(":", 1)[0]:
        return False
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        # A score-supported l -> 1 or O -> 0 correction is not a conflicting
        # numeric value such as 12 -> 13. This never rewrites either text.
        if ocr_digit_glyph and a.translate(_DIGIT_GLYPHS) == b.translate(_DIGIT_GLYPHS):
            return True
        # An exactly clipped prefix/suffix may simply hide a number. A changed
        # number inside otherwise similar text is not clipping evidence.
        return clipped and (a.startswith(b) or a.endswith(b))
    return True


def _visible_key(record):
    return record.clipped_key if record.clipped_key is not None else _text_key(record.accepted.raw_text)


def _clipped_suffix_offset(record, after, shift, tolerance, frame_top):
    """Confirm a wrapped suffix at the top edge, using stored line geometry."""
    lines = (record.accepted.metadata or {}).get("lines")
    if (record.missed or (record.clipped_key is None and shift >= -tolerance)
            or not isinstance(lines, list) or len(lines) < 2 or len(_text_key(after.raw_text)) < 5):
        return None
    height = after.bbox[3]-after.bbox[1]
    if not frame_top-tolerance <= after.bbox[1] <= frame_top+max(tolerance, height*0.5):
        return None
    for index in range(1, len(lines)):
        if any(not isinstance(line, dict) or not isinstance(line.get("text"), str)
               or not isinstance(line.get("bbox"), (tuple, list)) or len(line["bbox"]) != 4
               or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in line["bbox"])
               for line in lines):
            return None
        if _text_key("\n".join(line["text"] for line in lines[index:])) != _text_key(after.raw_text):
            continue
        offset = lines[index]["bbox"][1]-record.accepted.bbox[1]
        parent_top = record.bbox[1]-record.clipped_offset
        omitted_bottom = parent_top+lines[index-1]["bbox"][3]-record.accepted.bbox[1]+shift
        if (omitted_bottom <= frame_top+tolerance
                and abs(parent_top+offset+shift-after.bbox[1]) <= tolerance):
            return offset
    return None


def _high_similarity_noise(before, after):
    """Only suppress tiny, lower-confidence edits with fresh neighbor anchors.

    Numbers and observed name prefixes stay exact; short acknowledgements and
    high-confidence replacements are never swallowed by this heuristic.
    """
    a, b = _text_key(before.raw_text), _text_key(after.raw_text)
    old_score, new_score = before.ocr_confidence, after.ocr_confidence
    if (min(len(a), len(b)) < 24 or old_score is None or new_score is None
            or new_score >= 0.97 or old_score-new_score < 0.01-1e-9):
        return False
    if not _compatible_content(before.raw_text, after.raw_text):
        return False
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.97


def _similar(before, after):
    a, b = " ".join(before.split()), " ".join(after.split())
    if a == b:
        return True
    return min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.84


def _is_correction(before, after):
    a, b = before.ocr_confidence, after.ocr_confidence
    return (a is not None and b is not None and a < 0.90
            and b-a >= 0.05-1e-9 and _compatible_content(before.raw_text, after.raw_text, ocr_digit_glyph=True)
            and _similar(before.raw_text, after.raw_text))


def _is_degradation(before, after):
    a, b = before.ocr_confidence, after.ocr_confidence
    if a is None or b is None or b >= 0.90 or a-b < 0.05-1e-9:
        return False
    full, part = " ".join(before.raw_text.split()), " ".join(after.raw_text.split())
    clipped = (len(part) >= 5 and len(part) >= len(full)*0.5
               and (full.startswith(part) or full.endswith(part)))
    return _compatible_content(before.raw_text, after.raw_text, clipped=clipped, ocr_digit_glyph=True) and (_similar(full, part) or clipped)


class MessageTracker:
    """Ordered associations with bounded memory and conservative text revisions.

    max_missed_frames counts absent frames; max_gap_seconds independently limits
    time since a record's last sighting. Degraded OCR is retained in trace, while
    accepted text/score remain intact. Identical replacements without visible
    evidence cannot be distinguished from an unchanged message.
    """

    def __init__(self, session_id="demo-001", max_missed_frames=3, max_gap_seconds=10.0):
        if isinstance(max_missed_frames, bool) or not isinstance(max_missed_frames, int) or not 0 <= max_missed_frames <= 120:
            raise ValueError("max_missed_frames must be an integer in [0,120]")
        if isinstance(max_gap_seconds, bool) or not math.isfinite(max_gap_seconds) or max_gap_seconds <= 0:
            raise ValueError("max_gap_seconds must be positive and finite")
        self.session_id = session_id
        self.max_missed_frames = max_missed_frames
        self.max_gap_seconds = max_gap_seconds
        self._records: list[_Record] = []
        self._snapshot: list[dict] = []
        self.current_observations: list[Observation] = []
        self._last_time: datetime | None = None
        self._source: str | None = None
        self.frame_info: dict = {}
        self.stats = dict.fromkeys(("frames", "new_messages", "revisions", "suppressed_observations",
                                   "ambiguous_frames", "recovered_observations", "suppressed_degradations",
                                   "equivalent_observations", "suppressed_similar_observations",
                                   "clipped_observations",
                                   "expired_tracks", "retired_tracks", "empty_frames", "source_resets", "peak_tracks"), 0)

    def snapshot(self):
        """Current visible associations only; returned dictionaries are copies."""
        return [{**r, "bbox": list(r["bbox"])} for r in self._snapshot]

    @staticmethod
    def _matches(old, new, shift, tolerance):
        """Maximum ordered equivalent matching, tie-broken by geometry error."""
        rows, cols = len(old), len(new)
        old_keys = [_visible_key(item) for item in old]
        new_keys = [_text_key(item.raw_text) for item in new]
        scores = [[(0, 0.0)]*(cols+1) for _ in range(rows+1)]
        paths = [[""]*(cols+1) for _ in range(rows+1)]
        for i in range(1, rows+1):
            for j in range(1, cols+1):
                best, step = scores[i-1][j], "up"
                if scores[i][j-1] > best:
                    best, step = scores[i][j-1], "left"
                before, after = old[i-1], new[j-1]
                same = old_keys[i-1] == new_keys[j-1]
                dx, dy = abs(before.bbox[0]-after.bbox[0]), abs(before.bbox[1]+shift-after.bbox[1])
                if same and dx <= 16 and dy <= tolerance:
                    prev = scores[i-1][j-1]
                    candidate = (prev[0]+1, prev[1]-dy-dx*0.05)
                    if candidate > best:
                        best, step = candidate, "match"
                scores[i][j], paths[i][j] = best, step
        pairs, i, j = [], rows, cols
        while i and j:
            step = paths[i][j]
            if step == "match":
                pairs.append((i-1, j-1))
                i, j = i-1, j-1
            elif step == "up":
                i -= 1
            else:
                j -= 1
        return list(reversed(pairs)), -scores[rows][cols][1]

    def _alignment(self, current, tolerance):
        # Hidden records cannot override visible evidence of motion.
        unclipped = [r for r in self._records if r.clipped_key is None]
        old = [r for r in unclipped if r.missed == 0] or unclipped
        old_keys = [_text_key(r.accepted.raw_text) for r in old]
        new_keys = [_text_key(r.raw_text) for r in current]
        shifts = [0.0]
        for i, before in enumerate(old):
            for j, after in enumerate(current):
                if old_keys[i] == new_keys[j]:
                    delta = after.bbox[1]-before.bbox[1]
                    if not any(abs(delta-existing) <= tolerance/2 for existing in shifts):
                        shifts.append(delta)
        old_counts = Counter(old_keys)
        new_counts = Counter(new_keys)
        candidates = []
        for shift in shifts:
            matches, error = self._matches(old, current, shift, tolerance)
            unique = sum(old_counts[old_keys[i]] == 1 and new_counts[new_keys[j]] == 1
                         for i, j in matches)
            candidates.append((len(matches), unique, -error, -abs(shift), shift))
        candidates.sort(key=lambda c: c[:4], reverse=True)
        count, unique, neg_error, _, shift = candidates[0]
        stable_complete = abs(shift) <= tolerance and count == len(old)
        ambiguous = count > 0 and not stable_complete and any(
            c[0] == count and c[1] == unique and abs(c[2]-neg_error) <= tolerance
            and abs(c[4]-shift) > tolerance*2 for c in candidates[1:])
        return shift, ambiguous, count

    def _join_known_suffix(self, current, shift, tolerance, frame_top):
        """Rejoin only top rows proven to be one tracked multiline suffix.

        Layout cannot infer that two bare rows were once a labelled message.
        Stored text AND predicted line positions plus fresh scroll anchors can.
        """
        exact, _ = self._matches(self._records, current, shift, tolerance)
        fresh = [(i, j) for i, j in exact if self._records[i].missed == 0
                 and self._records[i].clipped_key is None
                 and _text_key(self._records[i].accepted.raw_text) == _text_key(current[j].raw_text)]
        counts = Counter(_text_key(self._records[i].accepted.raw_text) for i, _ in fresh)
        strong = len(fresh) >= 2 and any(value == 1 for value in counts.values())
        options = []
        for record in self._records:
            old_lines = (record.accepted.metadata or {}).get("lines")
            if not isinstance(old_lines, list) or len(old_lines) < 3:
                continue
            # Without fresh anchors, an existing suffix may only remain in its
            # already observed slot, not establish new scroll or identity.
            if not strong and (record.clipped_key is None or abs(shift) > tolerance):
                continue
            for count in range(2, min(len(old_lines)-1, len(current))+1):
                prefix = current[:count]
                if not all(len((item.metadata or {}).get("lines", [None])) == 1 for item in prefix):
                    continue
                bounds = (min(o.bbox[0] for o in prefix), min(o.bbox[1] for o in prefix),
                          max(o.bbox[2] for o in prefix), max(o.bbox[3] for o in prefix))
                text = "\n".join(o.raw_text for o in prefix)
                merged = replace(prefix[0], raw_text=text, bbox=bounds)
                offset = _clipped_suffix_offset(record, merged, shift, tolerance, frame_top)
                if offset is None or (not strong and _text_key(text) != record.clipped_key):
                    continue
                selected = old_lines[-count:]
                if len(selected) != count:
                    continue
                parent_top = record.bbox[1]-record.clipped_offset
                if not all(_text_key(item.raw_text) == _text_key(line["text"])
                           and abs(parent_top+line["bbox"][1]-record.accepted.bbox[1]+shift-item.bbox[1]) <= tolerance
                           and abs(record.bbox[0]+line["bbox"][0]-record.accepted.bbox[0]-item.bbox[0]) <= 16
                           for item, line in zip(prefix, selected)):
                    continue
                metadata = dict(prefix[0].metadata or {})
                metadata["lines"] = [line for item in prefix for line in (item.metadata or {}).get("lines", [])]
                metadata.update({"line_count": count, "bbox": list(bounds),
                                 "continuation_basis": "known_scrolled_suffix_text_and_line_geometry"})
                output_box = metadata.get("output_bbox")
                if (isinstance(output_box, (list, tuple)) and len(output_box) == 4
                        and all(isinstance(v, (int, float)) and math.isfinite(v) for v in output_box)):
                    dx, dy = output_box[0]-prefix[0].bbox[0], output_box[1]-prefix[0].bbox[1]
                    metadata["output_bbox"] = [bounds[0]+dx, bounds[1]+dy, bounds[2]+dx, bounds[3]+dy]
                known = [(o.ocr_confidence, len(o.raw_text)) for o in prefix if o.ocr_confidence is not None]
                score = sum(s*w for s, w in known)/sum(w for _, w in known) if known else None
                options.append((count, replace(merged, ocr_confidence=score, metadata=metadata)))
        if len(options) == 1:
            count, merged = options[0]
            return [merged]+current[count:]
        return current

    @staticmethod
    def _payload(record, captured_at, source, tracking):
        observation = record.accepted
        metadata = dict(observation.metadata or {})
        metadata["tracking"] = tracking
        return {
            "message_id": record.message_id, "revision": record.revision,
            "raw_text": observation.raw_text, "author_hint": observation.author_hint,
            "channel_hint": None, "source": source, "captured_at": captured_at,
            "ocr_confidence": observation.ocr_confidence, "metadata": metadata,
        }

    def validate_frame(self, captured_at, source, frame_top):
        """Reject invalid or out-of-order input before advancing any temporal state."""
        if source not in {"ocr", "fixture"}:
            raise ValueError("source must be 'ocr' or 'fixture'")
        if isinstance(frame_top, bool) or not isinstance(frame_top, (int, float)) or not math.isfinite(frame_top):
            raise ValueError("frame_top must be finite")
        now = datetime.fromisoformat(validate_timestamp(captured_at).replace("Z", "+00:00"))
        if self._last_time is not None and now < self._last_time:
            raise ValueError("captured_at must be nondecreasing; use a separate run for unrelated replay")
        return now

    def observe(self, observations: list[Observation], captured_at: str, source="ocr", *, frame_top=0.0,
                reset_region=False, resumed=False):
        now = self.validate_frame(captured_at, source, frame_top)
        for item in observations:
            if (not isinstance(item.raw_text, str) or not item.raw_text.strip()
                    or len(item.bbox) != 4 or not all(math.isfinite(v) for v in item.bbox)
                    or item.bbox[2] <= item.bbox[0] or item.bbox[3] <= item.bbox[1]):
                raise ValueError("observation requires nonempty text and a finite positive bbox")
            if item.ocr_confidence is not None and (not math.isfinite(item.ocr_confidence) or not 0 <= item.ocr_confidence <= 1):
                raise ValueError("observation confidence must be in [0,1] or null")
        self.stats["frames"] += 1
        self._snapshot = []
        self._last_time = now
        if self._source is not None and (source != self._source or reset_region):
            self._records = []
            self.stats["source_resets"] += 1
        self._source = source
        # A covered desktop is a deliberate pause. Let the visible rows from
        # the last clean frame participate in alignment once after uncovering.
        retained = [r for r in self._records if (resumed and not r.missed) or
                    (now-r.last_seen).total_seconds() <= self.max_gap_seconds]
        expired = len(self._records)-len(retained)
        self.stats["expired_tracks"] += expired
        self._records = sorted(retained, key=lambda r: (r.bbox[1], r.bbox[0]))
        current = sorted(observations, key=lambda r: (r.bbox[1], r.bbox[0]))
        tolerance = max(3.0, min(8.0, median([max(1.0, o.bbox[3]-o.bbox[1]) for o in current] or [16])*0.30))
        shift, ambiguous, anchor_count = self._alignment(current, tolerance)
        if not ambiguous:
            joined = self._join_known_suffix(current, shift, tolerance, frame_top)
            if len(joined) != len(current):
                current = joined
                shift, ambiguous, anchor_count = self._alignment(current, tolerance)
        self.current_observations = current
        if ambiguous:
            self.stats["ambiguous_frames"] += 1
            self.stats["retired_tracks"] += len(self._records)
            self._records = []
        exact, _ = self._matches(self._records, current, shift, tolerance)
        matched, used = {j: i for i, j in exact}, {i for i, _ in exact}
        statuses = {j: ("clipped" if self._records[i].clipped_key is not None else
                        "equivalent" if self._records[i].accepted.raw_text != current[j].raw_text else "matched")
                    for i, j in exact}
        clipped_offsets = {}
        # Degraded OCR and hidden records are not motion/context anchors. Even
        # repeated low-score variants need fresh corroboration, never an alias.
        anchors = [(i, j) for i, j in exact if self._records[i].missed == 0
                   and _text_key(self._records[i].accepted.raw_text) == _text_key(current[j].raw_text)]
        texts = Counter(_text_key(self._records[i].accepted.raw_text) for i, _ in anchors)
        strong = len(anchors) >= 2 and any(count == 1 for count in texts.values())
        for j, after in enumerate(current):
            if j in matched:
                continue
            lower = max((i for k, i in matched.items() if k < j), default=-1)
            upper = min((i for k, i in matched.items() if k > j), default=len(self._records))
            eligible = []
            for i in range(lower+1, upper):
                if i in used:
                    continue
                r = self._records[i]
                if abs(r.bbox[0]-after.bbox[0]) > 16:
                    continue
                offset = _clipped_suffix_offset(r, after, shift, tolerance, frame_top) if strong and j == 0 else None
                if offset is not None:
                    eligible.append((i, "clipped", offset))
                    continue
                if r.clipped_key is not None:
                    if (strong and _text_key(r.accepted.raw_text) == _text_key(after.raw_text)
                            and abs(r.bbox[1]-r.clipped_offset+shift-after.bbox[1]) <= tolerance):
                        eligible.append((i, "restored", None))
                    continue
                if abs(r.bbox[1]+shift-after.bbox[1]) > tolerance:
                    continue
                if _is_correction(r.accepted, after):
                    eligible.append((i, "correction", None))
                elif (strong and any(k < j for _, k in anchors) and any(k > j for _, k in anchors)
                      and _is_degradation(r.accepted, after)):
                    eligible.append((i, "degraded", None))
                elif (strong and any(k < j for _, k in anchors) and any(k > j for _, k in anchors)
                      and _high_similarity_noise(r.accepted, after)):
                    eligible.append((i, "similar", None))
            if len(eligible) == 1:
                i, status, offset = eligible[0]
                matched[j], statuses[j] = i, status
                if offset is not None:
                    clipped_offsets[j] = offset
                used.add(i)
        next_records, payloads = [], []
        for j, observation in enumerate(current):
            status = statuses.get(j, "new")
            tracking = {"vertical_shift": shift, "alignment_ambiguous": ambiguous, "status": status,
                        "motion_anchor_count": anchor_count}
            if j in matched:
                old = self._records[matched[j]]
                if old.missed:
                    self.stats["recovered_observations"] += 1
                    tracking["recovered_after_frames"] = old.missed
                    if status == "matched":
                        status = tracking["status"] = "recovered"
                accepted, revision = old.accepted, old.revision
                if status == "correction" or (status != "degraded" and observation.author_hint != accepted.author_hint):
                    accepted, revision = observation, revision+1
                    tracking["status"] = status = "correction"
                    tracking["correction_basis"] = "aligned_geometry_similar_text_and_improved_ocr_score"
                    self.stats["revisions"] += 1
                else:
                    self.stats["suppressed_observations"] += 1
                    if status == "degraded":
                        self.stats["suppressed_degradations"] += 1
                    elif status == "equivalent":
                        self.stats["equivalent_observations"] += 1
                    elif status == "similar":
                        self.stats["suppressed_similar_observations"] += 1
                    elif status == "clipped":
                        self.stats["clipped_observations"] += 1
                    elif observation.ocr_confidence is not None and (accepted.ocr_confidence is None or observation.ocr_confidence > accepted.ocr_confidence):
                        accepted = replace(accepted, ocr_confidence=observation.ocr_confidence)
                r = _Record(accepted, observation.bbox, old.message_id, now, revision,
                            clipped_key=_text_key(observation.raw_text) if status == "clipped" else None,
                            clipped_offset=clipped_offsets.get(j, old.clipped_offset) if status == "clipped" else 0.0)
                if status == "correction":
                    payloads.append(self._payload(r, captured_at, source, tracking))
            else:
                r = _Record(observation, observation.bbox, f"local-{uuid4().hex}", now)
                self.stats["new_messages"] += 1
                payloads.append(self._payload(r, captured_at, source, tracking))
            next_records.append(r)
            self._snapshot.append({
                "message_id": r.message_id, "revision": r.revision,
                "raw_text": r.accepted.raw_text, "bbox": list(observation.bbox), "status": status,
                "observed_text": observation.raw_text, "observed_confidence": observation.ocr_confidence,
                "accepted_confidence": r.accepted.ocr_confidence,
            })
        # Translate each hidden record exactly once; retire occupied slots so a
        # replaced near-match cannot resurrect later as a spurious old identity.
        for i, old in enumerate(self._records):
            if i in used:
                continue
            x1, y1, x2, y2 = old.bbox
            predicted = (x1, y1+shift, x2, y2+shift)
            occupied = any(abs(predicted[1]-item.bbox[1]) <= tolerance
                           and min(predicted[2], item.bbox[2]) > max(predicted[0], item.bbox[0]) for item in current)
            if occupied:
                self.stats["retired_tracks"] += 1
            elif old.missed+1 <= self.max_missed_frames:
                next_records.append(replace(old, bbox=predicted, missed=old.missed+1))
            else:
                self.stats["expired_tracks"] += 1
                expired += 1
        self._records = sorted(next_records, key=lambda r: (r.bbox[1], r.bbox[0]))
        self.stats["peak_tracks"] = max(self.stats["peak_tracks"], len(self._records))
        if not current:
            self.stats["empty_frames"] += 1
        self.frame_info = {"vertical_shift": shift, "alignment_ambiguous": ambiguous,
                           "motion_anchor_count": anchor_count, "visible_tracks": len(current),
                           "retained_hidden_tracks": sum(r.missed > 0 for r in self._records),
                           "expired_tracks": expired}
        return payloads
