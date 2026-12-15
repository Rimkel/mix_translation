"""Multilingual geometry fixtures and opt-in real Korean/Russian CPU OCR.

The fixture checks never count as evidence that an OCR model can read a script.
Real OCR uses only local replay PNGs; no desktop or camera tools are started.
"""

from collections import Counter
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from uuid import uuid4

from chat_capture.evaluation import evaluate_tracking, summarize_events
from chat_capture.layout import group_messages
from chat_capture.models import OCRBox
from chat_capture.protocol import event
from chat_capture.tracking import MessageTracker


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples" / "multilingual"
TMP_ROOT = ROOT / ".tmp"

# Measured real-v1 differences. Keep the annotation unchanged and compare every
# other character exactly; broad punctuation/space normalization could hide an
# actual Korean or Russian spelling regression.
REAL_OCR_VARIANTS = {
    "Yuki: こんにちは": "Yuki：こんにちは",
    "Min: 안녕하세요": "Min:안녕하세요",
    "Min: 파란 열쇠를 가져오세요\n동쪽 문에서 기다리세요":
        "Min:파란 열쇠를 가져오세요\n동쪽 문에서 기다리세요",
}


def load_manifest():
    return json.loads((SAMPLES / "manifest.json").read_text(encoding="utf-8"))


def read_jsonl(path):
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf"):
        raise AssertionError(f"JSONL must not have a UTF-8 BOM: {path}")
    return [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]


def expected_unique_texts(manifest):
    messages = {}
    for frame in manifest["frames"]:
        for message in frame["messages"]:
            messages[message["logical_id"]] = message["raw_text"]
    return Counter(messages.values())


class MultilingualReplayTests(unittest.TestCase):
    def assert_tracking_matches(self, events, traces, manifest, *, real_ocr=False):
        evaluation = evaluate_tracking(traces, manifest)
        self.assertEqual(evaluation["matched_observations"], 21, evaluation)
        for field in ("missing_observations", "extra_observations", "id_switches", "identity_merges"):
            self.assertEqual(evaluation[field], 0, evaluation)
        stats = summarize_events(events, manifest)
        self.assertEqual(stats["unique_messages"], 9, stats)
        self.assertEqual(stats["events"], 9, stats)
        self.assertEqual(stats["invalid_revision_events"], 0, stats)
        self.assertEqual(stats["exact_matches"], 6 if real_ocr else 9, stats)
        self.assertEqual(stats["missed_exact_messages"], 3 if real_ocr else 0, stats)
        self.assertEqual(len({item["event_id"] for item in events}), 9)
        texts = Counter(item["payload"]["raw_text"] for item in events)
        expected = expected_unique_texts(manifest)
        if real_ocr:
            expected = Counter({REAL_OCR_VARIANTS.get(text, text): count
                                for text, count in expected.items()})
        self.assertEqual(texts, expected)
        ok_ids = {item["payload"]["message_id"] for item in events
                  if item["payload"]["raw_text"] == "OK"}
        self.assertEqual(len(ok_ids), 2)
        self.assertIn("Min:안녕하세요" if real_ocr else "Min: 안녕하세요", texts)
        self.assertIn("Ivan: Привет всем", texts)
        self.assertIn(("Min:파란 열쇠를 가져오세요\n동쪽 문에서 기다리세요" if real_ocr
                       else "Min: 파란 열쇠를 가져오세요\n동쪽 문에서 기다리세요"), texts)
        self.assertIn("Ivan: Я готов", texts)

    def test_fixture_boundaries_and_repeated_text_are_not_ocr_evidence(self):
        manifest = load_manifest()
        fixture = read_jsonl(SAMPLES / "fixture_boxes.jsonl")
        tracker = MessageTracker(session_id="multilingual-fixture")
        events, traces, event_counts = [], [], []
        for index, (frame, annotated) in enumerate(zip(fixture, manifest["frames"])):
            boxes = [OCRBox(box["text"], tuple(box["bbox"]), box["confidence"])
                     for box in frame["boxes"]]
            observations = group_messages(boxes)
            self.assertEqual([item.raw_text for item in observations],
                             [item["raw_text"] for item in annotated["messages"]])
            for observation in observations:
                observation.metadata["frame_index"] = index
            payloads = tracker.observe(observations, frame["captured_at"], source="fixture")
            event_counts.append(len(payloads))
            events.extend(event(payload, "multilingual-fixture") for payload in payloads)
            traces.append({"frame_index": index, "tracking_records": tracker.snapshot()})
        self.assertEqual(len(fixture), len(manifest["frames"]))
        self.assertEqual(event_counts, [7, 0, 2])
        self.assertTrue(all(item["payload"]["source"] == "fixture" for item in events))
        self.assert_tracking_matches(events, traces, manifest)

    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1",
                         "opt-in real CPU Korean/Russian OCR; fixtures do not verify OCR")
    def test_real_mixed_replay_preserves_korean_russian_and_stable_ids(self):
        TMP_ROOT.mkdir(exist_ok=True)
        temporary = TMP_ROOT / f"multilingual-replay-{uuid4().hex}"
        temporary.mkdir()
        try:
            trace_path, metrics_path = temporary / "trace.jsonl", temporary / "metrics.jsonl"
            result = subprocess.run(
                [sys.executable, str(ROOT / "run.py"), "replay", str(SAMPLES / "manifest.json"),
                 "--ocr-languages", "base,ko,ru", "--trace", str(trace_path),
                 "--metrics", str(metrics_path)],
                cwd=ROOT.parent, capture_output=True, encoding="utf-8", timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(result.stdout.startswith("\ufeff"))
            # Every stdout line must be a complete protocol event, including when
            # the optional recognizers print initialization/download diagnostics.
            events = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertTrue(events, result.stderr)
            for item in events:
                self.assertEqual(item["schema_version"], "1.0")
                self.assertEqual(item["type"], "chat.observed")
                self.assertIsNone(item["request_id"])
                payload = item["payload"]
                self.assertEqual(payload["source"], "ocr")
                self.assertEqual(payload["revision"], 1)
                confidence = payload["ocr_confidence"]
                self.assertIsNotNone(confidence)
                self.assertGreaterEqual(confidence, 0)
                self.assertLessEqual(confidence, 1)
            traces = read_jsonl(trace_path)
            frame_traces = [item for item in traces if item["record_type"] == "frame"]
            self.assertEqual([item["exported_events"] for item in frame_traces], [7, 0, 2])
            self.assert_tracking_matches(events, frame_traces, load_manifest(), real_ocr=True)
            metrics = read_jsonl(metrics_path)
            frame_metrics = [item for item in metrics if item["record_type"] == "frame"]
            self.assertEqual(len(frame_metrics), 3)
            for record in frame_metrics:
                for field in ("capture_ms", "preprocess_ms", "ocr_ms", "export_ms", "total_ms"):
                    value = record["timings_ms"][field]
                    self.assertTrue(math.isfinite(value) and value >= 0, (field, value))
            self.assertEqual(metrics[-1]["record_type"], "summary")
        finally:
            # Check the absolute target before recursive cleanup on Windows.
            resolved = temporary.resolve()
            if resolved.parent != TMP_ROOT.resolve():
                raise RuntimeError(f"Refusing cleanup outside capture/.tmp: {resolved}")
            shutil.rmtree(resolved)

    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1",
                         "opt-in real CPU Korean/Russian OCR; fixtures do not verify OCR")
    def test_real_short_replies_and_native_script_nicknames(self):
        # Exact input truth stays in the manifest, including post-colon spaces.
        # The fourth measured output contains Latin H, not Cyrillic Н. Retaining
        # this explicit imperfect result prevents a false 6/6 accuracy claim.
        expected_output = ["Min:네", "Min:예", "Ivan: Да", "Ivan: Hет",
                           "민수:안녕하세요", "Иван: Привет"]
        manifest = json.loads((SAMPLES / "nicknames.json").read_text(encoding="utf-8"))
        self.assertEqual([item["raw_text"] for item in manifest["frames"][0]["messages"]],
                         ["Min: 네", "Min: 예", "Ivan: Да", "Ivan: Нет",
                          "민수: 안녕하세요", "Иван: Привет"])
        TMP_ROOT.mkdir(exist_ok=True)
        temporary = TMP_ROOT / f"nickname-replay-{uuid4().hex}"
        temporary.mkdir()
        try:
            trace_path, metrics_path = temporary / "trace.jsonl", temporary / "metrics.jsonl"
            result = subprocess.run(
                [sys.executable, str(ROOT / "run.py"), "replay", str(SAMPLES / "nicknames.json"),
                 "--ocr-languages", "base,ko,ru", "--trace", str(trace_path),
                 "--metrics", str(metrics_path)],
                cwd=ROOT.parent, capture_output=True, encoding="utf-8", timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(result.stdout.startswith("\ufeff"))
            events = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertEqual([item["payload"]["raw_text"] for item in events], expected_output)
            self.assertEqual(len({item["payload"]["message_id"] for item in events}), 6)
            self.assertTrue(all(item["payload"]["source"] == "ocr" for item in events))
            self.assertTrue(all(item["payload"]["revision"] == 1 for item in events))
            stats = summarize_events(events, manifest)
            self.assertEqual(stats["exact_matches"], 2, stats)
            self.assertEqual(stats["missed_exact_messages"], 4, stats)
            self.assertEqual(stats["duplicate_message_revisions"], 0, stats)
            self.assertEqual(stats["invalid_revision_events"], 0, stats)
            traces = read_jsonl(trace_path)
            self.assertEqual([item["exported_events"] for item in traces], [6])
            evaluation = evaluate_tracking(traces, manifest)
            self.assertEqual(evaluation["matched_observations"], 6, evaluation)
            self.assertEqual(evaluation["missing_observations"], 0, evaluation)
            self.assertEqual(evaluation["extra_observations"], 0, evaluation)
            metrics = read_jsonl(metrics_path)
            self.assertEqual(metrics[0]["evaluation"]["exact_matches"], 2)
            self.assertEqual(metrics[0]["evaluation"]["missed_exact_messages"], 4)
            self.assertEqual(metrics[-1]["record_type"], "summary")
        finally:
            resolved = temporary.resolve()
            if resolved.parent != TMP_ROOT.resolve():
                raise RuntimeError(f"Refusing cleanup outside capture/.tmp: {resolved}")
            shutil.rmtree(resolved)


if __name__ == "__main__":
    unittest.main()
