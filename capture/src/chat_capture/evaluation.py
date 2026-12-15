"""Honest text-level replay metrics, independent of OCR backend.

Exact metrics normalize whitespace only. An unmatched expected text may reflect
an OCR spelling error, a boundary error, or an absent detection; it is not proof
that a message was dropped. Likewise an unmatched observation is not necessarily
a duplicate. Identical texts are compared as multisets so repeated ``OK`` counts.
"""

from __future__ import annotations

from collections import Counter
import math

from .models import Observation


def _normalized(text: str) -> str:
    return " ".join(text.split())


def _compare(observed: list[str], expected: list[str]) -> dict:
    observed_counts = Counter(_normalized(text) for text in observed)
    expected_counts = Counter(_normalized(text) for text in expected)
    matches = sum((observed_counts & expected_counts).values())
    return {
        "expected_messages": len(expected),
        "observed_messages": len(observed),
        "exact_matches": matches,
        "missed_exact_messages": len(expected) - matches,
        "excess_or_inexact_messages": len(observed) - matches,
    }


def evaluate_frame(observations: list[Observation], expected_messages: list[dict]) -> dict:
    """Compare this frame's message candidates with annotated frame boundaries.

    Expected dictionaries require ``raw_text``. This deliberately does not align
    OCR message IDs with annotation logical IDs or treat a text mismatch as a
    confirmed missing message.
    """
    return _compare(
        [observation.raw_text for observation in observations],
        [message["raw_text"] for message in expected_messages],
    )


def _expected_final(manifest: dict) -> list[str]:
    final: dict[tuple, str] = {}
    for frame_index, frame in enumerate(manifest.get("frames", [])):
        for message_index, message in enumerate(frame.get("messages", [])):
            logical_id = message.get("logical_id")
            # Missing IDs cannot safely be correlated across frames. Preserve
            # each annotated occurrence instead of deduplicating by its text.
            key = ("logical", logical_id) if logical_id is not None else ("position", frame_index, message_index)
            final[key] = message["raw_text"]
    return list(final.values())


def summarize_events(events: list[dict], expected_manifest: dict | None = None) -> dict:
    """Summarize exported chat events and compare final revisions if annotated.

    Highest positive integer revision wins per local message ID. Equal revisions
    use the last event, and are reported as duplicate message revisions. Revision
    sequence validation uses arrival order: first must be 1, later revisions must
    increment by 1. Duplicate/out-of-order/gapped revisions count as invalid.
    Unknown event types are included in ``events`` but excluded from chat stats.
    Invalid chat payloads are counted and excluded from final-text comparison.
    """
    event_ids: Counter[str] = Counter()
    message_revisions: Counter[tuple[str, int]] = Counter()
    final: dict[str, tuple[int, str]] = {}
    highest_seen: dict[str, int] = {}
    chat_count = correction_count = invalid_payloads = invalid_revisions = 0

    for event in events:
        event_id = event.get("event_id")
        if isinstance(event_id, str) and event_id:
            event_ids[event_id] += 1
        if event.get("type") != "chat.observed":
            continue
        chat_count += 1
        payload = event.get("payload")
        if not isinstance(payload, dict):
            invalid_payloads += 1
            continue
        message_id = payload.get("message_id")
        revision = payload.get("revision")
        text = payload.get("raw_text")
        if not isinstance(message_id, str) or not message_id or not isinstance(text, str):
            invalid_payloads += 1
            continue
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            invalid_revisions += 1
            continue
        if revision > 1:
            correction_count += 1
        if revision != highest_seen.get(message_id, 0) + 1:
            invalid_revisions += 1
        highest_seen[message_id] = max(highest_seen.get(message_id, 0), revision)
        message_revisions[(message_id, revision)] += 1
        if message_id not in final or revision >= final[message_id][0]:
            final[message_id] = (revision, text)

    result = {
        "events": len(events),
        "chat_observed_events": chat_count,
        "unique_messages": len(final),
        "correction_events": correction_count,
        "duplicate_event_ids": sum(count - 1 for count in event_ids.values()),
        "duplicate_message_revisions": sum(count - 1 for count in message_revisions.values()),
        "invalid_revision_events": invalid_revisions,
        "invalid_chat_payloads": invalid_payloads,
    }
    if expected_manifest is not None:
        result.update(_compare([item[1] for item in final.values()], _expected_final(expected_manifest)))
    return result


def _bbox(value) -> tuple[float, float, float, float] | None:
    """Accept only finite, positive source-image rectangles for evaluation."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value):
        return None
    left, top, right, bottom = map(float, value)
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def _overlap_score(before, after) -> float | None:
    """Geometry-only match score, allowing OCR padding and partial clipping.

    A match needs overlapping rows and horizontal extent, and at least 0.1 IoU.
    Text is intentionally absent: OCR substitutions must not change identity QA.
    This evaluates a single reading-order chat column, not arbitrary tracking.
    """
    ax1, ay1, ax2, ay2 = before
    bx1, by1, bx2, by2 = after
    width = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    height = max(0.0, min(ay2, by2) - max(ay1, by1))
    if width == 0 or height == 0:
        return None
    if height / min(ay2 - ay1, by2 - by1) < 0.5:
        return None
    if width / min(ax2 - ax1, bx2 - bx1) < 0.3:
        return None
    intersection = width * height
    union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - intersection
    iou = intersection / union
    return iou if iou >= 0.1 else None


def _geometry_matches(records: list[dict], expected: list[dict]):
    """Maximum ordered one-to-one matching, then highest summed IoU.

    A single observation equally covering two annotation rectangles is marked
    ambiguous rather than attributing its runtime ID to an arbitrary message.
    Two duplicate observations for the same annotation are still one match and
    one extra; this avoids hiding duplicated OCR boxes during evaluation.
    """
    valid_records = [(i, _bbox(item.get("bbox"))) for i, item in enumerate(records)]
    valid_expected = [(i, _bbox(item.get("bbox"))) for i, item in enumerate(expected)]
    invalid_records = sum(box is None for _, box in valid_records)
    invalid_expected = sum(box is None for _, box in valid_expected)
    valid_records = sorted(((i, box) for i, box in valid_records if box), key=lambda item: (item[1][1], item[1][0]))
    valid_expected = sorted(((i, box) for i, box in valid_expected if box), key=lambda item: (item[1][1], item[1][0]))
    candidates = {}
    ambiguous = set()
    for i, (_, observed_box) in enumerate(valid_records):
        scores = []
        for j, (_, expected_box) in enumerate(valid_expected):
            score = _overlap_score(observed_box, expected_box)
            if score is not None:
                scores.append((score, j))
        scores.sort(reverse=True)
        if len(scores) > 1 and scores[0][0] - scores[1][0] <= 0.05:
            ambiguous.add(i)
            continue
        for score, j in scores:
            candidates[(i, j)] = score
    n, m = len(valid_records), len(valid_expected)
    scores = [[(0, 0.0)] * (m + 1) for _ in range(n + 1)]
    paths = [[""] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best, step = scores[i - 1][j], "up"
            if scores[i][j - 1] > best:
                best, step = scores[i][j - 1], "left"
            if (i - 1, j - 1) in candidates:
                count, quality = scores[i - 1][j - 1]
                candidate = count + 1, quality + candidates[(i - 1, j - 1)]
                if candidate > best:
                    best, step = candidate, "match"
            scores[i][j], paths[i][j] = best, step
    pairs = []
    i, j = n, m
    while i and j:
        step = paths[i][j]
        if step == "match":
            pairs.append((valid_records[i - 1][0], valid_expected[j - 1][0]))
            i, j = i - 1, j - 1
        elif step == "up":
            i -= 1
        else:
            j -= 1
    return list(reversed(pairs)), invalid_records, invalid_expected, len(ambiguous)


def evaluate_tracking(traces: list[dict], expected_manifest: dict) -> dict:
    """Evaluate visible tracking identities using annotated spatial boundaries.

    ``traces`` are frame records containing ``frame_index`` and
    ``tracking_records``. Each tracking record needs ``message_id``, ``bbox``
    and optionally ``raw_text``. Ground-truth frames use ``messages`` containing
    ``logical_id``, ``bbox``, ``raw_text``. Neither the logical ID nor expected
    text is used by the tracker: they are only read here after replay.

    Matching is geometry-only and one-to-one in reading order, so two ``OK``
    messages remain distinct and text errors do not create spurious ID errors.
    A missing trace or missing tracking_records counts all expected visible
    observations as missing. Invalid and ambiguous rectangles remain unmatched.

    ``id_switches`` counts changes from the last runtime ID for one logical
    message, including recovery after occlusion. ``identity_merges`` counts a
    runtime ID being assigned to a different logical message. A->B->A is two
    switches; ``excess_runtime_ids`` separately counts distinct extra IDs.
    ``identity_consistent_observations`` includes first valid associations.
    These are annotation-relative metrics, not proof of identity in real games.
    """
    frames = expected_manifest.get("frames", [])
    by_index = {}
    duplicate_frames = unexpected_frames = unexpected_observations = 0
    for trace in traces:
        if not isinstance(trace, dict):
            raise ValueError("tracking traces must contain frame objects")
        if trace.get("record_type") == "summary":
            continue
        index = trace.get("frame_index")
        records = trace.get("tracking_records", [])
        if not isinstance(records, list):
            raise ValueError("tracking_records must be an array")
        if any(not isinstance(record, dict) for record in records):
            raise ValueError("tracking_records must contain objects")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(frames):
            unexpected_frames += 1
            unexpected_observations += len(records)
        elif index in by_index:
            duplicate_frames += 1
            unexpected_observations += len(records)
        else:
            by_index[index] = trace

    logical_ids = set()
    logical_to_ids = {}
    runtime_to_logicals = {}
    last_runtime = {}
    last_logical = {}
    expected_count = observed_count = matched_count = exact_text_count = 0
    switches = merges = consistent = unidentified = invalid_ids = 0
    invalid_records = invalid_annotations = ambiguous_records = 0
    details = []
    for index, frame in enumerate(frames):
        expected = frame.get("messages", [])
        if not isinstance(expected, list) or any(not isinstance(item, dict) for item in expected):
            raise ValueError("expected frame messages must be an array of objects")
        records = by_index.get(index, {}).get("tracking_records", [])
        pairs, bad_records, bad_annotations, ambiguous = _geometry_matches(records, expected)
        invalid_records += bad_records
        invalid_annotations += bad_annotations
        ambiguous_records += ambiguous
        expected_count += len(expected)
        observed_count += len(records)
        matched_count += len(pairs)
        for annotation in expected:
            logical_id = annotation.get("logical_id")
            if isinstance(logical_id, str) and logical_id:
                logical_ids.add(logical_id)
            else:
                unidentified += 1
        associations = []
        for record_index, annotation_index in pairs:
            record, annotation = records[record_index], expected[annotation_index]
            logical_id = annotation.get("logical_id")
            message_id = record.get("message_id")
            raw_text = record.get("raw_text")
            expected_text = annotation.get("raw_text")
            exact_text = isinstance(raw_text, str) and isinstance(expected_text, str) and _normalized(raw_text) == _normalized(expected_text)
            exact_text_count += int(exact_text)
            switched = merged = False
            valid_logical = isinstance(logical_id, str) and bool(logical_id)
            valid_runtime = isinstance(message_id, str) and bool(message_id)
            if not valid_runtime:
                invalid_ids += 1
            if valid_logical and valid_runtime:
                switched = logical_id in last_runtime and last_runtime[logical_id] != message_id
                merged = message_id in last_logical and last_logical[message_id] != logical_id
                switches += int(switched)
                merges += int(merged)
                consistent += int(not switched and not merged)
                last_runtime[logical_id] = message_id
                last_logical[message_id] = logical_id
                logical_to_ids.setdefault(logical_id, set()).add(message_id)
                runtime_to_logicals.setdefault(message_id, set()).add(logical_id)
            associations.append({
                "record_index": record_index, "annotation_index": annotation_index,
                "logical_id": logical_id, "message_id": message_id,
                "text_exact": exact_text, "id_switch": switched, "identity_merge": merged,
            })
        details.append({
            "frame_index": index, "trace_present": index in by_index,
            "expected_observations": len(expected), "tracked_observations": len(records),
            "matched_observations": len(pairs),
            "missing_observations": len(expected) - len(pairs),
            "extra_observations": len(records) - len(pairs),
            "associations": associations,
        })

    return {
        "frames": len(frames), "trace_frames": len(by_index),
        "missing_trace_frames": len(frames) - len(by_index),
        "duplicate_trace_frames": duplicate_frames, "unexpected_trace_frames": unexpected_frames,
        "expected_visible_observations": expected_count,
        "tracked_observations": observed_count + unexpected_observations,
        "matched_observations": matched_count,
        "missing_observations": expected_count - matched_count,
        "extra_observations": observed_count + unexpected_observations - matched_count,
        "matched_text_exact": exact_text_count,
        "expected_logical_messages": len(logical_ids),
        "matched_logical_messages": len(logical_to_ids),
        "never_observed_logical_messages": len(logical_ids - logical_to_ids.keys()),
        "id_switches": switches, "identity_merges": merges,
        "identity_consistent_observations": consistent,
        "fragmented_logical_messages": sum(len(ids) > 1 for ids in logical_to_ids.values()),
        "excess_runtime_ids": sum(len(ids) - 1 for ids in logical_to_ids.values()),
        "merged_runtime_ids": sum(len(ids) > 1 for ids in runtime_to_logicals.values()),
        "invalid_record_rectangles": invalid_records,
        "invalid_annotation_rectangles": invalid_annotations,
        "ambiguous_record_rectangles": ambiguous_records,
        "invalid_record_ids": invalid_ids, "annotations_without_logical_id": unidentified,
        "logical_to_runtime_ids": {key: sorted(value) for key, value in sorted(logical_to_ids.items())},
        "frame_evaluations": details,
    }
