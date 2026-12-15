import unittest

from chat_capture.evaluation import evaluate_frame, evaluate_tracking, summarize_events
from chat_capture.models import Observation


def event(message_id, text, revision=1, event_id=None):
    return {"event_id": event_id or f"{message_id}-{revision}", "type": "chat.observed", "payload": {
        "message_id": message_id, "revision": revision, "raw_text": text,
    }}


def manifest(*frames):
    return {"frames": [{"messages": messages} for messages in frames]}


class EvaluationTests(unittest.TestCase):
    def test_repeated_text_is_a_multiset(self):
        expected = [{"raw_text": "OK"}, {"raw_text": "OK"}]
        one = evaluate_frame([Observation("OK", (0, 0, 10, 10))], expected)
        self.assertEqual(one, {
            "expected_messages": 2, "observed_messages": 1, "exact_matches": 1,
            "missed_exact_messages": 1, "excess_or_inexact_messages": 0,
        })
        two = evaluate_frame([Observation("OK", (0, 0, 10, 10)), Observation("OK", (0, 20, 10, 30))], expected)
        self.assertEqual(two["exact_matches"], 2)

    def test_whitespace_normalized_but_punctuation_preserved(self):
        result = evaluate_frame([
            Observation("Rin: Bring\n the key", (0, 0, 10, 20)),
            Observation("你好!", (0, 30, 10, 40)),
        ], [{"raw_text": "Rin: Bring the key"}, {"raw_text": "你好！"}])
        self.assertEqual(result["exact_matches"], 1)
        self.assertEqual(result["missed_exact_messages"], 1)
        self.assertEqual(result["excess_or_inexact_messages"], 1)

    def test_corrections_compare_final_text_without_duplicating_messages(self):
        result = summarize_events([
            event("a", "Wrong"), event("a", "Correct", 2), event("b", "OK"), event("c", "OK"),
        ], manifest([
            {"logical_id": "expected-a", "raw_text": "Correct"},
            {"logical_id": "expected-b", "raw_text": "OK"},
            {"logical_id": "expected-c", "raw_text": "OK"},
        ]))
        self.assertEqual(result["events"], 4)
        self.assertEqual(result["unique_messages"], 3)
        self.assertEqual(result["correction_events"], 1)
        self.assertEqual(result["exact_matches"], 3)
        self.assertEqual(result["invalid_revision_events"], 0)

    def test_last_expected_logical_revision_and_distinct_ok_messages(self):
        expected = manifest(
            [{"logical_id": "a", "raw_text": "Before"}, {"logical_id": "b", "raw_text": "OK"}],
            [{"logical_id": "a", "raw_text": "After"}, {"logical_id": "c", "raw_text": "OK"}],
        )
        result = summarize_events([event("x", "After"), event("y", "OK"), event("z", "OK")], expected)
        self.assertEqual(result["expected_messages"], 3)
        self.assertEqual(result["exact_matches"], 3)

    def test_missing_annotation_ids_do_not_deduplicate_text(self):
        result = summarize_events([event("x", "OK")], manifest([{"raw_text": "OK"}], [{"raw_text": "OK"}]))
        self.assertEqual(result["expected_messages"], 2)
        self.assertEqual(result["missed_exact_messages"], 1)

    def test_duplicate_and_invalid_revision_sequences_are_reported(self):
        result = summarize_events([
            event("x", "first", event_id="same"),
            event("x", "first", event_id="same"),
            event("x", "third", 3),
            event("x", "second", 2),
        ], manifest([{"logical_id": "expected", "raw_text": "third"}]))
        self.assertEqual(result["duplicate_event_ids"], 1)
        self.assertEqual(result["duplicate_message_revisions"], 1)
        self.assertEqual(result["invalid_revision_events"], 3)
        self.assertEqual(result["unique_messages"], 1)
        self.assertEqual(result["exact_matches"], 1)

    def test_invalid_revision_types_and_chat_payloads(self):
        result = summarize_events([
            event("x", "bad", True), event("x", "bad", 0),
            {"type": "chat.observed", "payload": None},
            {"type": "chat.observed", "payload": {"message_id": "", "raw_text": "bad", "revision": 1}},
            {"type": "other", "event_id": "other"},
        ])
        self.assertEqual(result["events"], 5)
        self.assertEqual(result["chat_observed_events"], 4)
        self.assertEqual(result["invalid_revision_events"], 2)
        self.assertEqual(result["invalid_chat_payloads"], 2)
        self.assertEqual(result["unique_messages"], 0)
        self.assertNotIn("exact_matches", result)

    def test_inexact_text_not_mislabeled_as_duplicate(self):
        result = summarize_events([event("x", "G0")], manifest([{"logical_id": "a", "raw_text": "GO"}]))
        self.assertEqual(result["missed_exact_messages"], 1)
        self.assertEqual(result["excess_or_inexact_messages"], 1)
        self.assertEqual(result["duplicate_event_ids"], 0)


def annotation(logical_id, y=0, text="OK", bbox=None):
    return {"logical_id": logical_id, "raw_text": text,
            "bbox": bbox or [0, y, 100, y + 20]}


def record(message_id, y=0, text="OK", bbox=None):
    return {"message_id": message_id, "raw_text": text, "revision": 1,
            "status": "matched", "bbox": bbox or [0, y, 100, y + 20]}


def trace(index, *records):
    return {"frame_index": index, "tracking_records": list(records)}


class TrackingEvaluationTests(unittest.TestCase):
    def test_same_text_scroll_and_append_preserves_occurrences(self):
        expected = manifest(
            [annotation("a", 0), annotation("b", 30)],
            [annotation("b", 0), annotation("c", 30)],
        )
        result = evaluate_tracking([
            trace(0, record("runtime-a", 0), record("runtime-b", 30)),
            trace(1, record("runtime-b", 0), record("runtime-c", 30)),
        ], expected)
        self.assertEqual(result["matched_observations"], 4)
        self.assertEqual(result["matched_logical_messages"], 3)
        self.assertEqual(result["id_switches"], 0)
        self.assertEqual(result["identity_merges"], 0)
        self.assertEqual(result["extra_observations"], 0)
        self.assertEqual(result["logical_to_runtime_ids"]["b"], ["runtime-b"])

    def test_occlusion_recovery_detects_id_switch(self):
        expected = manifest([annotation("a")], [], [annotation("a")])
        stable = evaluate_tracking([
            trace(0, record("first")), trace(1), trace(2, record("first")),
        ], expected)
        self.assertEqual(stable["id_switches"], 0)
        self.assertEqual(stable["missing_observations"], 0)
        switched = evaluate_tracking([
            trace(0, record("first")), trace(1), trace(2, record("second")),
        ], expected)
        self.assertEqual(switched["id_switches"], 1)
        self.assertEqual(switched["fragmented_logical_messages"], 1)
        self.assertEqual(switched["excess_runtime_ids"], 1)

    def test_reusing_runtime_id_for_new_equal_text_is_identity_merge(self):
        expected = manifest([annotation("a")], [annotation("b")])
        result = evaluate_tracking([trace(0, record("shared")), trace(1, record("shared"))], expected)
        self.assertEqual(result["identity_merges"], 1)
        self.assertEqual(result["merged_runtime_ids"], 1)
        self.assertEqual(result["id_switches"], 0)

    def test_missing_trace_or_missing_records_is_not_a_false_success(self):
        expected = manifest([annotation("a")], [annotation("a"), annotation("b", 30)])
        result = evaluate_tracking([{"frame_index": 0}], expected)
        self.assertEqual(result["expected_visible_observations"], 3)
        self.assertEqual(result["missing_observations"], 3)
        self.assertEqual(result["never_observed_logical_messages"], 2)
        self.assertEqual(result["missing_trace_frames"], 1)
        self.assertEqual(result["matched_observations"], 0)

    def test_ocr_spelling_error_does_not_change_spatial_identity(self):
        expected = manifest([annotation("a", text="Bring the blue key")], [annotation("a", text="Bring the blue key")])
        result = evaluate_tracking([
            trace(0, record("a-runtime", text="Bring the blve key")),
            trace(1, record("a-runtime", text="Bring the blue key")),
        ], expected)
        self.assertEqual(result["matched_observations"], 2)
        self.assertEqual(result["matched_text_exact"], 1)
        self.assertEqual(result["id_switches"], 0)

    def test_matching_text_at_wrong_geometry_is_extra_and_missing(self):
        result = evaluate_tracking([trace(0, record("a", 80))], manifest([annotation("a", 0)]))
        self.assertEqual(result["matched_observations"], 0)
        self.assertEqual(result["missing_observations"], 1)
        self.assertEqual(result["extra_observations"], 1)

    def test_partial_clipping_and_ocr_padding_can_still_match(self):
        result = evaluate_tracking([
            trace(0, record("a", bbox=[-3, -2, 105, 22])),
            trace(1, record("a", bbox=[40, 0, 100, 20])),
        ], manifest([annotation("a")], [annotation("a")]))
        self.assertEqual(result["matched_observations"], 2)
        self.assertEqual(result["missing_observations"], 0)

    def test_equal_coverage_of_two_messages_is_ambiguous(self):
        result = evaluate_tracking([trace(0, record("merged", bbox=[0, 0, 100, 50]))],
                                   manifest([annotation("a", 0), annotation("b", 30)]))
        self.assertEqual(result["ambiguous_record_rectangles"], 1)
        self.assertEqual(result["matched_observations"], 0)
        self.assertEqual(result["missing_observations"], 2)
        self.assertEqual(result["extra_observations"], 1)

    def test_duplicate_observed_boxes_do_not_both_match_one_annotation(self):
        result = evaluate_tracking([trace(0, record("one"), record("duplicate"))], manifest([annotation("a")]))
        self.assertEqual(result["matched_observations"], 1)
        self.assertEqual(result["extra_observations"], 1)

    def test_invalid_rectangles_and_ids_are_reported(self):
        invalid = record("x")
        invalid["bbox"] = [0, 0, float("nan"), 10]
        result = evaluate_tracking([trace(0, invalid)], manifest([annotation("a")]))
        self.assertEqual(result["invalid_record_rectangles"], 1)
        self.assertEqual(result["missing_observations"], 1)
        self.assertEqual(result["extra_observations"], 1)
        invalid_id = evaluate_tracking([trace(0, record(None))], manifest([annotation("a")]))
        self.assertEqual(invalid_id["matched_observations"], 1)
        self.assertEqual(invalid_id["invalid_record_ids"], 1)
        self.assertEqual(invalid_id["matched_logical_messages"], 0)

    def test_duplicate_and_out_of_range_frames_do_not_disappear(self):
        result = evaluate_tracking([
            trace(0, record("first")), trace(0, record("duplicate")), trace(5, record("outside")),
        ], manifest([annotation("a")]))
        self.assertEqual(result["duplicate_trace_frames"], 1)
        self.assertEqual(result["unexpected_trace_frames"], 1)
        self.assertEqual(result["tracked_observations"], 3)
        self.assertEqual(result["extra_observations"], 2)

    def test_no_logical_id_annotation_keeps_geometry_but_cannot_claim_identity(self):
        expected = manifest([{"raw_text": "OK", "bbox": [0, 0, 100, 20]}])
        result = evaluate_tracking([trace(0, record("r"))], expected)
        self.assertEqual(result["matched_observations"], 1)
        self.assertEqual(result["annotations_without_logical_id"], 1)
        self.assertEqual(result["identity_consistent_observations"], 0)


if __name__ == "__main__":
    unittest.main()
