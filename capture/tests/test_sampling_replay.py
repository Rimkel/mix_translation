"""D sample replay: deterministic sampling separately from opt-in real OCR."""
import json
import os
from pathlib import Path
import unittest

import numpy as np

from chat_capture.change import ChangeDetector
from chat_capture.evaluation import summarize_events
from chat_capture.layout import group_messages
from chat_capture.models import OCRBox
from chat_capture.ocr import read_image
from chat_capture.protocol import event
from chat_capture.sampling import SamplingGate
from chat_capture.tracking import MessageTracker


SAMPLES = Path(__file__).resolve().parents[1]/"samples/d"


def load(name):
    return json.loads((SAMPLES/name).read_text(encoding="utf-8"))


def sample_decisions(manifest):
    gate = SamplingGate(refresh_seconds=2.0, min_interval=0.0)
    decisions = []
    for frame in manifest["frames"]:
        image = read_image(SAMPLES/frame["image"])
        now = frame["sample_clock_ms"]/1000
        decision = gate.decide(image, now)
        decisions.append(decision)
        if decision["process"]:
            gate.ack(image, now)
    return decisions


class SamplingReplayTests(unittest.TestCase):
    def test_annotated_sampling_decisions_cover_noise_refresh_and_scroll(self):
        manifest = load("manifest.json")
        expected = load("expectations.json")
        decisions = sample_decisions(manifest)
        self.assertEqual([d["process"] for d in decisions],
                         [f["selected"] for f in expected["frames"]])
        self.assertEqual(sum(d["process"] for d in decisions), 8)
        self.assertEqual(len(decisions), 14)
        self.assertFalse(decisions[2]["comparison"]["changed"], "below-threshold texture must not trigger OCR")
        self.assertTrue(decisions[3]["comparison"]["changed"], "small localized visual mark must trigger")
        for index in (5, 8, 13):
            self.assertTrue(decisions[index]["process"])
            self.assertFalse(decisions[index]["comparison"]["changed"])
            self.assertEqual(decisions[index]["reason"], "periodic_refresh")

    def test_fixture_selected_frames_keep_stable_new_messages_and_three_ok(self):
        # Fixture boxes have artificial scores. This test proves association and
        # export ordering under sampling, not OCR text quality.
        manifest = load("manifest.json")
        fixtures = [json.loads(line) for line in (SAMPLES/"fixture_boxes.jsonl").read_text(encoding="utf-8").splitlines()]
        decisions = sample_decisions(manifest)

        def observe(selected):
            tracker, events = MessageTracker(), []
            for frame, fixture, keep in zip(manifest["frames"], fixtures, selected):
                if not keep:
                    continue
                boxes = [OCRBox(box["text"], tuple(box["bbox"]), box["confidence"]) for box in fixture["boxes"]]
                payloads = tracker.observe(group_messages(boxes), frame["captured_at"], source="fixture")
                events.extend(event(payload, "test-d-fixture") for payload in payloads)
            return events

        all_events = observe([True]*len(fixtures))
        sampled_events = observe([d["process"] for d in decisions])
        for events in (all_events, sampled_events):
            stats = summarize_events(events, manifest)
            self.assertEqual(stats["events"], 9)
            self.assertEqual(stats["unique_messages"], 9)
            self.assertEqual(stats["exact_matches"], 9)
            ok_ids = {e["payload"]["message_id"] for e in events if e["payload"]["raw_text"] == "OK"}
            self.assertEqual(len(ok_ids), 3)
        self.assertEqual([e["payload"]["raw_text"] for e in all_events],
                         [e["payload"]["raw_text"] for e in sampled_events])

    def test_localized_one_digit_change_is_smaller_than_global_threshold(self):
        manifest = load("localized_manifest.json")
        before, after = [read_image(SAMPLES/f["image"]) for f in manifest["frames"][:2]]
        comparison = ChangeDetector().compare(after, before)
        self.assertTrue(comparison["changed"])
        self.assertLess(comparison["changed_ratio"], 0.001)
        self.assertGreaterEqual(comparison["max_tile_ratio"], 0.03)
        self.assertEqual([d["process"] for d in sample_decisions(manifest)], [True, True, False])

    def test_generated_repeated_frames_and_subthreshold_brightness_are_reproducible(self):
        manifest = load("manifest.json")
        initial = read_image(SAMPLES/manifest["frames"][0]["image"])
        repeat = read_image(SAMPLES/manifest["frames"][1]["image"])
        self.assertTrue(np.array_equal(initial, repeat))
        marked = read_image(SAMPLES/manifest["frames"][5]["image"])
        bright = read_image(SAMPLES/manifest["frames"][8]["image"])
        self.assertEqual(int(np.max(np.abs(marked.astype(np.int16)-bright.astype(np.int16)))), 12)
        self.assertFalse(ChangeDetector().compare(bright, marked)["changed"])

    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1", "opt-in real CPU OCR sampled replay")
    def test_real_ocr_sampling_matches_all_frame_message_export(self):
        from chat_capture.ocr import RapidCPU, preprocess
        manifest = load("manifest.json")
        decisions = sample_decisions(manifest)
        engine = RapidCPU()

        def recognize(selected):
            tracker, events, calls = MessageTracker(), [], 0
            for frame, keep in zip(manifest["frames"], selected):
                if not keep:
                    continue
                image = read_image(SAMPLES/frame["image"])
                prepared, scales, offset = preprocess(image)
                boxes = engine.recognize(prepared, scales, offset)
                calls += 1
                payloads = tracker.observe(group_messages(boxes), frame["captured_at"], source="ocr")
                events.extend(event(payload, "test-d-real") for payload in payloads)
            return events, calls

        all_events, all_calls = recognize([True]*len(manifest["frames"]))
        sampled_events, sampled_calls = recognize([d["process"] for d in decisions])
        self.assertEqual((all_calls, sampled_calls), (14, 8))
        for events in (all_events, sampled_events):
            stats = summarize_events(events, manifest)
            self.assertEqual(stats["unique_messages"], 9)
            self.assertEqual(stats["exact_matches"], 9)
            self.assertTrue(all(e["payload"]["source"] == "ocr" for e in events))
            self.assertEqual(len({e["payload"]["message_id"] for e in events if e["payload"]["raw_text"] == "OK"}), 3)
        self.assertEqual([e["payload"]["raw_text"] for e in all_events],
                         [e["payload"]["raw_text"] for e in sampled_events])


if __name__ == "__main__":
    unittest.main()
