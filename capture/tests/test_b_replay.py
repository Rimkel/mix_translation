"""Annotated sequences evaluate identities, not just event/text counts."""
import json
import os
from pathlib import Path
import unittest

from chat_capture.evaluation import evaluate_tracking, summarize_events
from chat_capture.layout import group_messages
from chat_capture.models import OCRBox
from chat_capture.protocol import event
from chat_capture.tracking import MessageTracker


SAMPLES = Path(__file__).resolve().parents[1] / "samples/b"


def load(name):
    return json.loads((SAMPLES / name).read_text(encoding="utf-8"))


def track_frames(frames, boxes_for_frame):
    tracker, traces, events, per_frame = MessageTracker(), [], [], []
    for index, frame in enumerate(frames):
        observations = group_messages(boxes_for_frame(frame))
        for observation in observations:
            observation.metadata["frame_index"] = index
        payloads = tracker.observe(observations, frame["captured_at"], source="fixture" if "boxes" in frame else "ocr")
        per_frame.append(payloads)
        events.extend(event(payload, "demo-001") for payload in payloads)
        traces.append({"frame_index": index, "tracking_records": tracker.snapshot()})
    return tracker, events, traces, per_frame


class BReplayTests(unittest.TestCase):
    def test_fixture_matches_annotated_event_identities_and_revisions(self):
        frames = [json.loads(line) for line in (SAMPLES / "fixture_boxes.jsonl").read_text(encoding="utf-8").splitlines()]
        tracker, events, traces, per_frame = track_frames(
            frames, lambda frame: [OCRBox(b["text"], tuple(b["bbox"]), b["confidence"]) for b in frame["boxes"]])
        expected = load("expectations.json")
        manifest = load("fixture_manifest.json")
        evaluation = evaluate_tracking(traces, manifest)
        self.assertEqual(evaluation["id_switches"], 0)
        self.assertEqual(evaluation["identity_merges"], 0)
        self.assertEqual(evaluation["missing_observations"], 0)
        self.assertEqual(evaluation["extra_observations"], 0)
        self.assertEqual(evaluation["matched_observations"], 52)
        mapping = {runtime: logical for logical, ids in evaluation["logical_to_runtime_ids"].items() for runtime in ids}
        for payloads, annotated in zip(per_frame, expected["frames"]):
            self.assertEqual(len(payloads), annotated["emitted_events"])
            self.assertEqual([{"logical_id": mapping[p["message_id"]], "revision": p["revision"]} for p in payloads], annotated["events"])
        stats = summarize_events(events, manifest)
        self.assertEqual(stats["unique_messages"], expected["unique_messages"])
        self.assertEqual(stats["events"], expected["total_events"])
        self.assertEqual(stats["correction_events"], 1)
        self.assertEqual(stats["invalid_revision_events"], 0)
        self.assertEqual(stats["exact_matches"], 9)
        self.assertEqual(tracker.stats["suppressed_degradations"], 1)
        self.assertGreaterEqual(tracker.stats["recovered_observations"], 1)
        # The raw degraded text stays inspectable, while accepted text is intact.
        degraded = [r for r in traces[4]["tracking_records"] if r["status"] == "degraded"]
        self.assertEqual(len(degraded), 1)
        self.assertIn("blve", degraded[0]["observed_text"])
        self.assertIn("blue", degraded[0]["raw_text"])

    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1", "opt-in real CPU OCR sequence")
    def test_real_ocr_nine_frame_sequence_has_stable_ids(self):
        from chat_capture.ocr import RapidCPU, preprocess, read_image
        engine = RapidCPU()
        manifest = load("manifest.json")

        def recognize(frame):
            prepared, scales, offset = preprocess(read_image(SAMPLES / frame["image"]))
            return engine.recognize(prepared, scales, offset)

        tracker, events, traces, per_frame = track_frames(manifest["frames"], recognize)
        evaluation = evaluate_tracking(traces, manifest)
        self.assertEqual([len(p) for p in per_frame], [6, 0, 1, 0, 0, 1, 0, 1, 0])
        self.assertEqual(evaluation["matched_observations"], 52)
        self.assertEqual(evaluation["missing_observations"], 0)
        self.assertEqual(evaluation["extra_observations"], 0)
        self.assertEqual(evaluation["id_switches"], 0)
        self.assertEqual(evaluation["identity_merges"], 0)
        self.assertEqual(summarize_events(events, manifest)["exact_matches"], 9)
        self.assertTrue(all(e["payload"]["source"] == "ocr" for e in events))


if __name__ == "__main__":
    unittest.main()
