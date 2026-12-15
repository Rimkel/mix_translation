"""Offline verifier for C's local desktop trace, public events and native probe.

This tool reads evidence only. It never controls windows or grants input authority.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import sys

# Direct execution from verification/ still uses this module's own source tree.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from desktop_interaction.backend import read_jsonl
from desktop_interaction.core import validate_proposal
from desktop_interaction.protocol import validate_event


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _load_json(path):
    raw = Path(path).read_bytes()
    _require(not raw.startswith(b"\xef\xbb\xbf"), "Evidence must not contain a BOM")
    return json.loads(raw.decode("utf-8"), parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))


def read_trace(path):
    raw = Path(path).read_bytes()
    _require(not raw.startswith(b"\xef\xbb\xbf"), "Trace must not contain a BOM")
    _require(bool(raw) and raw.endswith(b"\n"), "Trace is empty or has an unfinished final line")
    return [json.loads(line, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
            for line in raw.decode("utf-8").split("\n")[:-1]]


def _rect(rect):
    _require(isinstance(rect, dict), "Missing overlay/capture rectangle")
    values = tuple(rect.get(key) for key in ("x", "y", "width", "height"))
    _require(all(type(value) is int for value in values) and values[2] > 0 and values[3] > 0,
             "Invalid overlay/capture rectangle")
    return values


def _intersects(one, two):
    ax, ay, aw, ah = one
    bx, by, bw, bh = two
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def _focused(snapshot):
    return (snapshot.get("host_active") is True and snapshot.get("input_focused") is True and
            snapshot.get("host_hwnd") not in (None, 0) and
            snapshot.get("foreground_hwnd") == snapshot.get("host_hwnd"))


def summarize(trace, events, native_probe, expected_final="C_v3"):
    """Return an evidence report, or raise ValueError for missing/unsafe evidence."""
    rows = read_trace(trace) if isinstance(trace, (str, Path)) else list(trace)
    outgoing = read_jsonl(events) if isinstance(events, (str, Path)) else list(events)
    probe = _load_json(native_probe) if isinstance(native_probe, (str, Path)) else native_probe
    _require(rows, "Missing C desktop trace")
    _require(isinstance(probe, dict) and probe.get("passed") is True, "Native probe did not pass")
    _require(probe.get("foreground_before") not in (None, 0) and
             probe.get("foreground_before") == probe.get("foreground_after_show"),
             "Native overlay show changed or could not determine foreground")
    for key in ("layered", "transparent_input", "no_activate", "hit_test_passes_through", "interactive_accepts_input"):
        _require(probe.get(key) is True, f"Native probe lacks {key}")
    for event in outgoing:
        validate_event(event)

    positions, sizes, modes = set(), set(), set()
    hidden_overlap_indices, repositioned_indices = [], []
    inbound, result_rows = [], []
    previous_time = float("-inf")
    for index, row in enumerate(rows):
        _require(isinstance(row, dict) and row.get("trace_version") == 1 and row.get("sequence") == index + 1,
                 "Trace must contain one uninterrupted process sequence")
        moment = row.get("monotonic")
        _require(type(moment) in (int, float) and math.isfinite(moment) and moment >= previous_time,
                 "Trace time is invalid or moved backwards")
        previous_time = moment
        snapshot = row.get("snapshot")
        _require(isinstance(snapshot, dict) and isinstance(snapshot.get("text"), str), "Missing local draft")
        _require(type(snapshot.get("send_count")) is int and snapshot["send_count"] == 0,
                 "Send counter is missing or nonzero")
        overlay = snapshot.get("overlay")
        _require(isinstance(overlay, dict), "Missing overlay snapshot")
        geometry = _rect(overlay.get("geometry"))
        regions = [_rect(region) for region in overlay.get("capture_regions", [])]
        _require(bool(regions), "No capture region recorded")
        actual_overlap = any(_intersects(geometry, region) for region in regions)
        if overlay.get("visible") is True:
            _require(overlay.get("safe") is True and overlay.get("overlap") is False and not actual_overlap,
                     "Visible overlay overlaps the capture region or is unsafe")
            modes.add(overlay.get("interactive"))
            positions.add(geometry[:2])
            sizes.add(geometry[2:])
        if overlay.get("overlap") is True:
            _require(actual_overlap and overlay.get("visible") is False, "Overlap was not hidden")
            hidden_overlap_indices.append(index)
        if row.get("kind") == "overlay_repositioned":
            _require(overlay.get("visible") is True and overlay.get("safe") is True and not actual_overlap,
                     "Reposition did not restore safe visible placement")
            repositioned_indices.append(index)
        data = row.get("data")
        _require(isinstance(data, dict), "Missing trace data")
        event = data.get("event")
        if row.get("kind") in ("inbound", "result"):
            validate_event(event)
            (inbound if row["kind"] == "inbound" else result_rows).append((index, event))
    _require(len(positions) >= 2 and len(sizes) >= 2, "No actual movement and resizing recorded")
    _require({True, False}.issubset(modes), "Both interactive and default display modes are required")
    _require(hidden_overlap_indices and any(after > hidden_overlap_indices[0] for after in repositioned_indices),
             "No hidden capture overlap followed by safe reposition recorded")
    _require(rows[-1]["snapshot"]["text"] == expected_final, "Final draft differs from expected text")

    clicks = [(index, row) for index, row in enumerate(rows) if row.get("kind") == "passthrough_clicked"]
    _require(clicks, "No real passthrough click recorded")
    coverage_checked = False
    for _index, row in clicks:
        snapshot, overlay = row["snapshot"], row["snapshot"]["overlay"]
        native = snapshot.get("overlay_native", {})
        _require(_focused(snapshot) and overlay.get("visible") is True and overlay.get("interactive") is False and
                 overlay.get("transparent_input") is True and overlay.get("no_focus") is True,
                 "Passthrough click did not preserve focused host/default overlay")
        _require(all(native.get(key) is True for key in
                     ("available", "visible", "layered", "transparent_input", "no_activate", "hit_test_available", "hit_passes_through")),
                 "Passthrough click lacks matching native evidence")
        button = snapshot.get("passthrough_button_rect", row["data"].get("passthrough_button_rect"))
        if button is not None:
            bx, by, bw, bh = _rect(button)
            x, y, width, height = _rect(overlay["geometry"])
            _require(x <= bx + bw / 2 < x + width and y <= by + bh / 2 < y + height,
                     "Passthrough button center was not covered by the overlay")
            coverage_checked = True

    displayed_sources, focused_chat_statuses = [], set()
    for index, row in enumerate(rows):
        if row.get("kind") != "chat_displayed":
            continue
        event = validate_event(row["data"].get("event"))
        _require(event["type"] == "chat.translated", "Displayed event is not public chat")
        before = [(position, incoming) for position, incoming in inbound
                  if position < index and incoming.get("event_id") == event["event_id"]]
        _require(before, "Displayed chat has no inbound observation")
        before_index = before[-1][0]
        _require(index == before_index + 1 and rows[before_index]["snapshot"]["text"] == row["snapshot"]["text"],
                 "Chat display changed the draft or entered another operation")
        payload = event["payload"]
        messages = row["snapshot"]["overlay"].get("messages", [])
        expected_text = payload["translated_text"] if payload["status"] == "ready" else payload["error"]["message"]
        _require(any(payload["source_message_id"] in message and expected_text in message for message in messages),
                 "Chat translation/failure is absent from overlay")
        for metadata in (payload.get("author"), payload.get("original_text")):
            if metadata:
                _require(any(metadata in message and payload["source_message_id"] in message for message in messages),
                         "Displayed chat lost source/author association")
        if _focused(rows[before_index]["snapshot"]):
            _require(_focused(row["snapshot"]), "Chat update stole host focus")
            focused_chat_statuses.add(payload["status"])
            displayed_sources.append(payload["source_message_id"])
    _require({"ready", "failed"}.issubset(focused_chat_statuses), "No focused ready and failed chat display evidence")

    requests = [event for event in outgoing if event["type"] == "draft.requested"]
    _require(len(requests) == 3, "Expected three fresh draft requests")
    first, second, final = requests
    ids = [request["request_id"] for request in requests]
    versions = [request["payload"]["draft_version"] for request in requests]
    _require(len(set(ids)) == 3 and versions[0] < versions[1] < versions[2], "Requests lack fresh IDs/increasing versions")
    _require(len({request["session_id"] for request in requests}) == 1 and
             len({request["payload"]["draft_id"] for request in requests}) == 1, "Request session/draft changed")
    _require(first["payload"]["explicit_target"] is None, "First request already has an explicit target")
    selection_proposals = [(index, event) for index, event in inbound
                           if event["type"] == "draft.proposed" and event["request_id"] == ids[0] and
                           event["payload"]["status"] == "needs_selection"]
    _require(selection_proposals, "No needs_selection proposal recorded")
    offered_index, offered = selection_proposals[0]
    validate_proposal(offered, first)
    selections = [(index, row) for index, row in enumerate(rows) if row.get("kind") == "candidate_selected"]
    _require(len(selections) == 1, "Expected one explicit candidate selection")
    selection_index, selection = selections[0]
    target = selection["data"].get("target")
    candidates = [{"message_id": c.get("message_id"), "language": c["language"]} for c in offered["payload"]["candidates"]]
    _require(selection_index > offered_index and selection["data"].get("source_request_id") == ids[0] and target in candidates,
             "Candidate selection is stale, unknown or not linked to the original request")
    selected_snapshot = selection["snapshot"]
    _require(selected_snapshot.get("request_id") == ids[0] and selected_snapshot.get("draft_version") == versions[0] and
             selected_snapshot["text"] == first["payload"]["original_text"] and selected_snapshot.get("explicit_target") == target,
             "Selecting a candidate changed the draft or created a request")
    for request in (second, final):
        _require(request["payload"]["explicit_target"] == target, "New request did not retain the chosen target")
        _require(datetime.fromisoformat(request["created_at"]) > datetime.fromisoformat(selection["created_at"]),
                 "New request predates the explicit selection")

    def ignored_after(index, request_id, reason=None):
        _require(index + 1 < len(rows), "Missing ignore decision")
        row = rows[index + 1]
        _require(row.get("kind") == "ignored" and row["data"].get("request_id") == request_id and
                 (reason is None or row["data"].get("reason") == reason), "Old response was not immediately ignored")
        _require(row["snapshot"]["text"] == rows[index]["snapshot"]["text"], "Ignoring a response changed the draft")

    attempted_upgrades = [(index, event) for index, event in inbound
                          if event["type"] == "draft.proposed" and event["request_id"] == ids[0] and
                          event["payload"]["status"] == "ready" and offered_index < index < selection_index]
    _require(attempted_upgrades, "No same-request ready upgrade actually arrived before selection")
    for index, _event in attempted_upgrades:
        ignored_after(index, ids[0], "selection_requires_new_request")

    cancellations = [(index, event) for index, event in result_rows
                     if event["request_id"] == ids[1] and event["payload"].get("outcome") == "cancelled" and
                     "activity" in (event["payload"].get("reason") or "")]
    _require(cancellations, "No input-activity cancellation for the new selected request")
    late_second = [(index, event) for index, event in inbound
                   if event["type"] == "draft.proposed" and event["request_id"] == ids[1] and
                   event["payload"]["status"] == "ready" and index > cancellations[0][0]]
    _require(late_second, "Cancelled selected-request ready did not really arrive late")
    local_edit = final["payload"]["original_text"]
    _require(local_edit != second["payload"]["original_text"], "Final request did not reread the continued edit")
    for index, event in late_second:
        validate_proposal(event, second)
        _require(rows[index]["snapshot"]["text"] == local_edit, "Continued edit did not precede the late response")
        ignored_after(index, ids[1])
    first_final_observation = next((i for i, row in enumerate(rows) if row["snapshot"].get("request_id") == ids[2]), None)
    _require(first_final_observation is not None and first_final_observation > late_second[-1][0],
             "Final reread did not happen after the rejected edited request")

    applied = [(index, event) for index, event in result_rows if event["payload"].get("outcome") == "applied"]
    wire_applied = [event for event in outgoing if event["type"] == "draft.result" and event["payload"]["outcome"] == "applied"]
    _require(len(applied) == len(wire_applied) == 1 and applied[0][1] == wire_applied[0] and
             applied[0][1]["request_id"] == ids[2], "A stale/selection request was applied or final write was not unique")
    applied_index = applied[0][0]
    final_ready = [(index, event) for index, event in inbound if event["type"] == "draft.proposed" and
                   event["request_id"] == ids[2] and event["payload"]["status"] == "ready" and index < applied_index]
    _require(final_ready, "Final applied request lacks a ready proposal")
    ready_index, proposal = final_ready[-1]
    validate_proposal(proposal, final)
    _require(proposal["payload"]["translated_text"] == expected_final and _focused(rows[ready_index]["snapshot"]),
             "Final proposal text or local focus is invalid")
    _require(rows[ready_index]["snapshot"]["text"] == local_edit and
             rows[applied_index]["snapshot"]["text"] == expected_final and
             rows[applied_index]["snapshot"].get("request_id") == ids[2] and
             rows[applied_index]["snapshot"].get("draft_version") == versions[2],
             "Applied write did not use the fresh current request/local text")
    return {"passed": True, "records": len(rows), "requests": ids, "draft_versions": versions,
            "selected_target": target, "focused_chat_sources": displayed_sources,
            "geometry_positions": len(positions), "geometry_sizes": len(sizes),
            "hidden_overlap_observations": len(hidden_overlap_indices), "passthrough_clicks": len(clicks),
            "passthrough_button_coverage_checked": coverage_checked, "same_request_upgrades_rejected": len(attempted_upgrades),
            "edited_request_late_ready_rejected": len(late_second), "reread_original": local_edit,
            "send_count": 0, "final_text": expected_final}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--events", required=True, type=Path)
    parser.add_argument("--native-probe", required=True, type=Path)
    parser.add_argument("--expected-final", default="C_v3")
    args = parser.parse_args(argv)
    try:
        report = summarize(args.trace, args.events, args.native_probe, args.expected_final)
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
        print(json.dumps({"passed": False, "error": str(exc)}, ensure_ascii=True))
        return 1
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
