"""Read-only D evidence verifier: UIA + real HTTP to an explicitly simulated peer.

The main session proves two replacements and a safely ignored HTTP timeout. A
separate session is required to prove a *ready* response really reached the
client after cancellation. Service-side generation is not client-side receipt.
"""
from __future__ import annotations

import argparse
import json
import math
import ntpath
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from desktop_interaction.backend import read_jsonl
from desktop_interaction.core import single_line, validate_proposal
from desktop_interaction.protocol import validate_event


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _read_trace(value):
    if not isinstance(value, (str, Path)):
        return list(value)
    raw = Path(value).read_bytes()
    _require(raw and raw.endswith(b"\n") and not raw.startswith(b"\xef\xbb\xbf"),
             "Trace must contain complete UTF-8 lines without BOM")
    return [json.loads(line, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
            for line in raw.decode("utf-8").split("\n")[:-1]]


def _events(value):
    result = read_jsonl(value) if isinstance(value, (str, Path)) else list(value)
    for event in result:
        validate_event(event)
    return result


def _binding_key(binding):
    _require(isinstance(binding, dict) and binding.get("can_write") is True,
             "UIA write capability is unavailable or unknown")
    _require(type(binding.get("hwnd")) is int and binding["hwnd"] > 0 and
             type(binding.get("pid")) is int and binding["pid"] > 0,
             "Missing explicit window/process binding")
    runtime = binding.get("runtime_id")
    _require(isinstance(runtime, list) and runtime and all(type(part) is int for part in runtime),
             "Missing stable UIA control identity")
    path = binding.get("process_path")
    _require(isinstance(path, str) and ntpath.basename(path).lower() == "notepad.exe",
             "This evidence profile is for Notepad only")
    return binding["hwnd"], binding["pid"], ntpath.normcase(path), tuple(runtime), binding.get("control_hwnd")


def _snapshot(row, binding_key):
    snapshot = row.get("snapshot")
    _require(isinstance(snapshot, dict), "Missing UIA runner snapshot")
    _require(_binding_key(snapshot.get("binding")) == binding_key, "Bound UIA process/control changed")
    verified = snapshot.get("last_verified")
    if verified is not None:
        _require(isinstance(verified, dict) and isinstance(verified.get("text"), str) and
                 isinstance(verified.get("window"), str) and bool(verified["window"]) and
                 verified.get("control") == "uia:" + ":".join(map(str, binding_key[3])) and
                 type(verified.get("activity")) is int and verified["activity"] >= 0,
                 "Invalid fresh full-text/control/activity snapshot")
    return snapshot


def _trace_session(trace, requests):
    rows = _read_trace(trace)
    _require(bool(rows), "Missing UIA trace")
    caps = [(i, row) for i, row in enumerate(rows) if row.get("kind") == "uia_capabilities"]
    _require(bool(caps), "Expected an explicit capability assessment")
    capability = caps[0][1].get("data", {})
    binding_key = _binding_key(capability.get("binding"))
    _require(capability.get("can_read") is True and capability.get("can_write") is True and
             capability.get("read_pattern") == "ValuePattern" and capability.get("composition_idle") is True,
             "Full ValuePattern read/write or known idle composition capability is missing")
    for _index, assessment in caps[1:]:
        data = assessment.get("data", {})
        _require(_binding_key(data.get("binding")) == binding_key and data.get("can_read") is True and
                 data.get("can_write") is True and data.get("read_pattern") == "ValuePattern" and
                 data.get("composition_idle") is True,
                 "Later capability assessment changed binding or lost known read/write/composition state")
    previous = float("-inf")
    inbound, results, probes = [], [], []
    for index, row in enumerate(rows):
        _require(isinstance(row, dict) and row.get("trace_version") == 1 and row.get("sequence") == index + 1,
                 "UIA trace must have an uninterrupted process sequence")
        moment = row.get("monotonic")
        _require(type(moment) in (int, float) and math.isfinite(moment) and moment >= previous,
                 "Invalid or decreasing trace time")
        previous = moment
        _snapshot(row, binding_key)
        _require(isinstance(row.get("data"), dict), "Missing trace data")
        if row.get("kind") == "uia_probe":
            probes.append((index, row))
        if row.get("kind") in ("inbound", "result"):
            event = validate_event(row["data"].get("event"))
            (inbound if row["kind"] == "inbound" else results).append((index, event))
    _require(bool(probes), "Expected a successful fresh-read UIA probe")
    probe_index, probe = probes[0]
    _require(probe_index > caps[0][0] and _binding_key(probe["data"].get("binding")) == binding_key,
             "Probe is not linked to its capability assessment")
    capture = probe["data"].get("snapshot")
    _require(isinstance(capture, dict) and capture == probe["snapshot"]["last_verified"] and
             capture.get("text") == capability.get("text") == requests[0]["payload"]["original_text"],
             "Capability/probe/full original text do not match")
    _require(probe["snapshot"].get("foreground_hwnd") == binding_key[0], "Probe target was not foreground")
    for _index, later in probes[1:]:
        _require(_binding_key(later["data"].get("binding")) == binding_key and
                 isinstance(later["data"].get("snapshot"), dict) and
                 later["data"]["snapshot"] == later["snapshot"].get("last_verified") and
                 later["snapshot"].get("foreground_hwnd") == binding_key[0],
                 "Later fresh-read probe is not from the same foreground bound control")
        preceding_caps = [(index, assessment) for index, assessment in caps if index < _index]
        _require(preceding_caps and preceding_caps[-1][1]["data"].get("text") == later["data"]["snapshot"]["text"],
                 "Later capability assessment and double-read probe do not match")
    for index, event in inbound + results:
        _require(index > probe_index and event["session_id"] == requests[0]["session_id"] and
                 event["request_id"] in {request["request_id"] for request in requests},
                 "Trace event is not linked to a probed request/session")
    for row in rows[probe_index:]:
        verified = row["snapshot"].get("last_verified")
        if row.get("kind") == "uia_capabilities" and verified is None:
            # A new explicit assessment clears the adapter's cache before its
            # successful double-read probe; no request is authorized by this row.
            continue
        _require(verified is not None and verified["window"] == capture["window"],
                 "Full-text snapshot no longer belongs to the probed window")
    return rows, inbound, results, binding_key, capability, capture, probes


def _requests_and_results(outgoing, count):
    _require(len(outgoing) == count * 2, "Unexpected outgoing event count")
    requests = [event for event in outgoing if event["type"] == "draft.requested"]
    results = [event for event in outgoing if event["type"] == "draft.result"]
    _require(len(requests) == len(results) == count, "Expected request/result pairs only")
    ids = [event["request_id"] for event in requests]
    versions = [event["payload"]["draft_version"] for event in requests]
    _require(len(set(ids)) == count and all(a < b for a, b in zip(versions, versions[1:])),
             "Requests need distinct IDs and increasing local versions")
    _require(len({event["session_id"] for event in outgoing}) == 1 and
             len({event["payload"]["draft_id"] for event in outgoing}) == 1,
             "Session or local draft identity changed")
    for request in requests:
        matching = [event for event in results if event["request_id"] == request["request_id"]]
        _require(len(matching) == 1 and matching[0]["payload"]["draft_version"] == request["payload"]["draft_version"],
                 "Result does not match its local draft version")
        _require(single_line(request["payload"]["original_text"]), "This pilot evidence requires single-line drafts")
    return requests, results


def _wire_proof(outgoing, wire):
    _require(len({event["event_id"] for event in wire}) == len(wire), "Duplicate wire event IDs")
    by_id = {event["event_id"]: event for event in wire}
    for event in outgoing:
        _require(by_id.get(event["event_id"]) == event, "Actual request/result event is missing or changed in HTTP wire log")


def _ready_on_wire(request, wire):
    matches = [event for event in wire if event["type"] == "draft.proposed" and
               event["request_id"] == request["request_id"] and event["session_id"] == request["session_id"]]
    _require(len(matches) == 1 and matches[0]["payload"]["status"] == "ready", "Missing one matching wire ready proposal")
    payload = validate_proposal(matches[0], request)
    _require(single_line(payload["translated_text"]) and bool(payload["translated_text"]), "Unsafe translated draft")
    return matches[0]


def _ignored(rows, index, request_id, final_text=None):
    _require(index + 1 < len(rows), "Missing ignore decision for the late response")
    after = rows[index + 1]
    _require(after.get("kind") == "ignored" and after["data"].get("request_id") == request_id and
             after["data"].get("reason") in ("no_active_request", "request_id_mismatch"),
             "Late response was not immediately ignored")
    before_text = rows[index]["snapshot"]["last_verified"]["text"]
    _require(before_text == after["snapshot"]["last_verified"]["text"],
             "Ignoring a response changed the last-verified snapshot")
    if final_text is not None:
        _require(before_text == final_text, "Late response cache differs from the expected verified draft")


def summarize(trace, events, wire, expected_final="xyzHTTP_UIA_v2", *, late_trace=None, late_events=None):
    _require(late_trace is not None and late_events is not None,
             "Complete D acceptance requires separate real late-ready trace and events")
    outgoing, late_outgoing, wire_events = _events(events), _events(late_events), _events(wire)
    requests, outcomes = _requests_and_results(outgoing, 3)
    late_requests, late_outcomes = _requests_and_results(late_outgoing, 1)
    _require(requests[0]["session_id"] != late_requests[0]["session_id"], "Late-ready evidence needs a separate session")
    all_outgoing = outgoing + late_outgoing
    _wire_proof(all_outgoing, wire_events)
    _require(len(wire_events) == len(all_outgoing) + 4, "Unexpected combined simulated-peer wire count")
    proposals = {request["request_id"]: _ready_on_wire(request, wire_events) for request in requests + late_requests}

    rows, inbound, results, binding, caps, probe, probes = _trace_session(trace, requests)
    late_rows, late_inbound, late_results, late_binding, late_caps, late_probe, late_probes = _trace_session(late_trace, late_requests)
    _require(binding == late_binding, "The separately probed late session used a different editor/control")
    _require(probe["window"] == late_probe["window"], "Late session did not bind the same editor window identity")
    for event in outcomes:
        _require(sum(observed == event for _, observed in results) == 1, "Actual local result missing from main trace")
    for event in late_outcomes:
        _require(sum(observed == event for _, observed in late_results) == 1, "Actual local result missing from late trace")
    _require(len(results) == 3 and len(late_results) == 1, "Unexpected local results in trace")
    _require([event["payload"]["outcome"] for event in outcomes] == ["applied", "applied", "cancelled"],
             "Only main requests 1 and 2 may be applied")
    original = requests[0]["payload"]["original_text"]
    _require(original == "D_NOTEPAD_ORIGINAL" and requests[1]["payload"]["original_text"] == original,
             "Second fresh read does not corroborate the explicit restoration")
    for request, translated in zip(requests[:2], ("HTTP_UIA_v1", "HTTP_UIA_v2")):
        proposal = proposals[request["request_id"]]
        _require(proposal["payload"]["translated_text"] == translated, "Unexpected applied translation")
        arrivals = [(index, event) for index, event in inbound if event == proposal]
        applied = [(index, event) for index, event in results if event["request_id"] == request["request_id"]]
        _require(len(arrivals) == len(applied) == 1 and arrivals[0][0] < applied[0][0],
                 "Applied proposal did not actually arrive through HTTP first")
        observed = rows[applied[0][0]]["snapshot"]
        _require(observed.get("foreground_hwnd") == binding[0] and
                 observed["last_verified"]["text"] == translated and
                 observed["last_verified"]["window"] == probe["window"],
                 "Replacement was not verified in the bound foreground editor")
        _require(applied[0][1]["payload"]["reason"] == "replacement_verified_not_sent", "Applied result claims an unknown operation")

    old = requests[2]
    old_result_index = next(index for index, event in results if event["request_id"] == old["request_id"])
    _require("activity" in outcomes[2]["payload"]["reason"], "Main third request was not cancelled for edit/activity")
    _require(old["payload"]["original_text"] == "xHTTP_UIA_v2", "Missing edited third-request original")
    main_final = "xyHTTP_UIA_v2"
    local_failures = [(index, event) for index, event in inbound if event["request_id"] == old["request_id"]]
    _require(len(local_failures) == 1 and local_failures[0][0] > old_result_index and
             local_failures[0][1]["payload"]["status"] == "failed" and
             local_failures[0][1]["payload"].get("error", {}).get("code") == "http_timeout",
             "Main session does not prove its actual post-cancellation HTTP timeout")
    validate_proposal(local_failures[0][1], old)
    _require(local_failures[0][1]["event_id"] not in {event["event_id"] for event in wire_events},
             "A locally generated HTTP timeout was mislabeled as a wire response")
    _ignored(rows, local_failures[0][0], old["request_id"], main_final)
    _require(rows[-1]["snapshot"]["last_verified"]["text"] == main_final, "Main final draft was changed")

    late_request = late_requests[0]
    late_result = late_outcomes[0]
    _require(late_request["payload"]["original_text"] == main_final and late_result["payload"]["outcome"] == "cancelled" and
             late_result["payload"]["reason"] in ("draft_focus_or_activity_changed", "uia_read_changed_or_incomplete"),
             "Separate late-ready session lacks fresh edit/read-activity cancellation")
    late_proposal = proposals[late_request["request_id"]]
    arrivals = [(index, event) for index, event in late_inbound if event == late_proposal]
    _require(len(arrivals) == 1 and len(late_inbound) == 1 and arrivals[0][0] > late_results[0][0],
             "No real matching ready reached the client after cancellation")
    # The adapter intentionally retains the *last verified* snapshot when two
    # reads race with a user edit. It is not a current-text observation. Only
    # compare that cache before/after ignoring; require a later fresh probe for
    # the actual final document, without re-authorizing the cancelled request.
    _ignored(late_rows, arrivals[0][0], late_request["request_id"])
    final_probes = [(index, row) for index, row in late_probes if index > arrivals[0][0] + 1]
    _require(bool(final_probes), "Missing post-response fresh full-text UIA probe")
    _require(final_probes[-1][1]["data"]["snapshot"]["text"] == expected_final,
             "Post-response fresh full read differs from the user's final input")
    _require(late_rows[-1]["snapshot"]["last_verified"]["text"] == expected_final,
             "Final editor text does not match the continued user input")
    _require(single_line(expected_final), "Final pilot draft must remain single-line")
    return {"passed": True, "simulated_peer": True, "java_connected": False,
            "main_request_ids": [event["request_id"] for event in requests],
            "main_outcomes": [event["payload"]["outcome"] for event in outcomes],
            "late_request_id": late_request["request_id"], "late_outcome": "cancelled",
            "wire_event_count": len(wire_events), "network_timeout_observed": True,
            "real_late_ready_received_and_ignored": True, "valuepattern_read_write": True,
            "late_final_proven_by_post_response_probe": True,
            "before_ready_full_text_proven_by_machine_log": False,
            "composition_idle_reported": caps["composition_idle"] is True and late_caps["composition_idle"] is True,
            "restoration_corroborated_by_fresh_original": True,
            "restoration_keypress_count_proven": False, "send_counter_available": False,
            "automatic_send_api": "none in UIA ValuePattern path",
            "main_final_text": main_final, "final_text": expected_final,
            "editor_process_path": caps["binding"]["process_path"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--wire", type=Path, required=True)
    parser.add_argument("--late-trace", type=Path)
    parser.add_argument("--late-events", type=Path)
    parser.add_argument("--expected-final", default="xyzHTTP_UIA_v2")
    args = parser.parse_args(argv)
    try:
        report = summarize(args.trace, args.events, args.wire, args.expected_final,
                           late_trace=args.late_trace, late_events=args.late_events)
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
        print(json.dumps({"passed": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
