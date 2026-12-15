"""Validate B's local desktop evidence without driving or writing to any app.

This consumes opt-in trace JSONL, not contracts/v1 public events. A cancelled
request alone is insufficient: its ready proposal must really arrive and the
immediately following ignore decision must retain the pre-delivery draft.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


SCENARIOS = ("switch", "repeat", "timeout", "out_of_order")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def read_trace(path):
    raw = Path(path).read_bytes()
    _require(not raw.startswith(b"\xef\xbb\xbf"), "Trace must be UTF-8 without BOM")
    _require(not raw or raw.endswith(b"\n"), "Trace has an unfinished final line")
    try:
        def reject_constant(value):
            raise ValueError(f"Non-JSON constant: {value}")
        return [json.loads(line, parse_constant=reject_constant) for line in raw.decode("utf-8").split("\n")[:-1]]
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid trace JSONL: {exc}") from exc


def summarize(records_or_path, scenario, expected_final):
    """Return a compact evidence report or raise ValueError on missing proof."""
    _require(scenario in SCENARIOS, "Unknown B scenario")
    rows = read_trace(records_or_path) if isinstance(records_or_path, (str, Path)) else list(records_or_path)
    _require(bool(rows), "Empty trace")
    versions = {}
    inbound = []
    results = []
    last_monotonic = float("-inf")
    for index, row in enumerate(rows):
        _require(isinstance(row, dict) and row.get("trace_version") == 1, "Invalid trace record")
        _require(type(row.get("sequence")) is int and row["sequence"] == index + 1,
                 "Trace must contain one uninterrupted process sequence")
        moment = row.get("monotonic")
        _require(type(moment) in (int, float) and moment >= last_monotonic, "Trace time moved backwards")
        last_monotonic = moment
        snapshot = row.get("snapshot")
        _require(isinstance(snapshot, dict) and isinstance(snapshot.get("text"), str), "Missing local draft snapshot")
        _require(type(snapshot.get("send_count")) is int and snapshot["send_count"] == 0,
                 "A send occurred or the send counter is missing")
        request_id, version = snapshot.get("request_id"), snapshot.get("draft_version")
        if request_id is not None:
            _require(isinstance(request_id, str) and bool(request_id) and type(version) is int and version > 0,
                     "Invalid local request identity")
            _require(request_id not in versions or versions[request_id] == version, "A request changed draft_version")
            versions[request_id] = version
        data = row.get("data")
        _require(isinstance(data, dict), "Missing trace data")
        event = data.get("event")
        if row.get("kind") == "inbound" and isinstance(event, dict):
            if event.get("type") == "draft.proposed" and event.get("payload", {}).get("status") == "ready":
                inbound.append((index, event))
        if row.get("kind") == "result" and isinstance(event, dict) and event.get("type") == "draft.result":
            results.append((index, event))
    _require(rows[-1]["snapshot"]["text"] == expected_final, "Final draft differs from expected text")

    def outcomes(request_id, outcome):
        return [(index, event) for index, event in results
                if event.get("request_id") == request_id and event.get("payload", {}).get("outcome") == outcome]

    def ready_deliveries(request_id):
        return [(index, event) for index, event in inbound if event.get("request_id") == request_id]

    def prove_obsolete(request_id, cancelled_index):
        _require(not outcomes(request_id, "applied"), "An obsolete request was applied")
        late = [(index, event) for index, event in ready_deliveries(request_id) if index > cancelled_index]
        _require(bool(late), "No ready response actually arrived after cancellation")
        for index, _event in late:
            if scenario in ("switch", "timeout", "out_of_order"):
                _require(rows[index]["snapshot"]["text"] == expected_final,
                         "Expected new draft did not exist before the late response arrived")
            _require(index + 1 < len(rows), "Missing ignore decision after late ready")
            after = rows[index + 1]
            _require(after.get("kind") == "ignored" and after["data"].get("request_id") == request_id,
                     "Late ready was not immediately ignored")
            _require(after["snapshot"]["text"] == rows[index]["snapshot"]["text"],
                     "Ignoring a late response changed the draft")
            _require(after["data"].get("reason") in ("no_active_request", "request_id_mismatch"),
                     "Unrecognized obsolete-response decision")
        return late

    cancelled = [(index, event) for index, event in results if event.get("payload", {}).get("outcome") == "cancelled"]
    _require(bool(cancelled), "No cancelled request recorded")
    newer_id = None
    if scenario in ("switch", "timeout"):
        if scenario == "timeout":
            matching = [(index, event) for index, event in cancelled if event["payload"].get("reason") == "timeout"]
            _require(bool(matching), "No timeout cancellation recorded")
        else:
            matching = [(index, event) for index, event in cancelled
                        if any(token in (event["payload"].get("reason") or "") for token in ("focus", "foreground", "activity"))]
            _require(bool(matching), "No focus/activity cancellation recorded")
        old_index, old_event = matching[0]
        old_id = old_event["request_id"]
        if scenario == "switch":
            _require(any(row["snapshot"].get("request_id") == old_id and
                         row["snapshot"].get("foreground_hwnd") not in (None, 0, row["snapshot"].get("host_hwnd"))
                         for row in rows[:old_index + 1]), "No real switch away from host recorded for the cancelled request")
        late = prove_obsolete(old_id, old_index)
    else:
        ordered = sorted(versions, key=versions.get)
        _require(len(ordered) == 2 and versions[ordered[0]] < versions[ordered[1]],
                 "Expected exactly two requests with increasing draft versions")
        old_id, newer_id = ordered
        old_cancel = [(index, event) for index, event in cancelled
                      if event.get("request_id") == old_id and event["payload"].get("reason") == "superseded_by_hotkey"]
        _require(bool(old_cancel), "First request was not superseded by the next hotkey")
        late = prove_obsolete(old_id, old_cancel[0][0])
        new_applied = outcomes(newer_id, "applied")
        _require(len(new_applied) == 1, "New request was not applied exactly once")
        _require(bool(ready_deliveries(newer_id)), "No new ready response recorded")
        if scenario == "out_of_order":
            _require(ready_deliveries(newer_id)[0][0] < late[0][0], "Responses did not arrive in reverse order")
            _require(new_applied[0][0] < late[0][0], "Old ready did not arrive after the new write")

    return {"passed": True, "scenario": scenario, "records": len(rows),
            "old_request_id": old_id, "new_request_id": newer_id,
            "late_ready_deliveries": len(late),
            "ready_delivery_order": [event.get("request_id") for _, event in inbound],
            "send_count": 0, "final_text": expected_final}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--scenario", required=True, choices=SCENARIOS)
    parser.add_argument("--expected-final", required=True)
    args = parser.parse_args(argv)
    try:
        report = summarize(args.trace, args.scenario, args.expected_final)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"passed": False, "scenario": args.scenario, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
