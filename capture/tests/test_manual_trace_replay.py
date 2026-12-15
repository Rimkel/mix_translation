"""Recorded-real-OCR regression; no new inference, pixels or desktop access."""
from collections import Counter
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata
import unittest
from uuid import uuid4

from chat_capture.evaluation import summarize_events


ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT/"samples/manual-scroll"
TOOL = ROOT/"tools/reprocess_capture_trace.py"


def normalized(text):
    # Evaluation only. It does not modify the program's output or establish a
    # game identity, and is not a claim of linguistically exact OCR accuracy.
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def read_jsonl(path):
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise AssertionError("JSONL must be UTF-8 without BOM")
    return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]


class ManualTraceReplayTests(unittest.TestCase):
    def setUp(self):
        self.directory = (ROOT/".tmp"/f"manual-trace-{uuid4().hex}").resolve()
        self.directory.mkdir(parents=True)

    def tearDown(self):
        self.assertEqual(self.directory.parent, (ROOT/".tmp").resolve())
        shutil.rmtree(self.directory)

    def invoke(self, *args):
        return subprocess.run([sys.executable, str(TOOL), *map(str, args)],
                              capture_output=True, encoding="utf-8", timeout=20)

    def test_sample_retains_real_measured_failure_instead_of_ideal_boxes(self):
        rows = read_jsonl(SAMPLES/"recorded-ocr.jsonl")
        self.assertEqual(len(rows), 39)
        self.assertTrue(all(row["source"] == "ocr" for row in rows))
        self.assertTrue(all(row["capture"]["region"]["width"] == 734 for row in rows))
        failure = next(box for row in rows if row["frame_index"] == 25
                       for box in row["ocr_boxes"] if box["text"] == "그")
        candidates = failure["metadata"]["ocr"]["candidates"]
        self.assertEqual(candidates[0]["text"], "ユキ:左の通路は安全です。")
        self.assertLess(candidates[0]["confidence"], candidates[1]["confidence"])
        self.assertEqual(rows[0]["ocr_boxes"][0]["text"], "65秒后自")
        provenance = json.loads((SAMPLES/"provenance.json").read_text(encoding="utf-8"))
        self.assertFalse(provenance["pixel_frames_available"])
        self.assertFalse(provenance["new_ocr_inference"])

    def test_recorded_scroll_reprocess_has_no_duplicate_chat_ids_or_lost_ok(self):
        trace, metrics = self.directory/"trace.jsonl", self.directory/"metrics.jsonl"
        result = self.invoke(SAMPLES/"recorded-ocr.jsonl", "--reselect-ocr",
                             "--trace", trace, "--metrics", metrics)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stdout.startswith("\ufeff"))
        events = [json.loads(line) for line in result.stdout.splitlines()]
        stats = summarize_events(events)
        self.assertEqual(stats["unique_messages"], 21, stats)
        self.assertEqual(stats["events"], 21, stats)
        self.assertEqual(stats["correction_events"], 0, stats)
        self.assertEqual(stats["duplicate_event_ids"], 0, stats)
        self.assertEqual(stats["duplicate_message_revisions"], 0, stats)
        self.assertEqual(stats["invalid_revision_events"], 0, stats)
        truth = json.loads((SAMPLES/"expected-messages.json").read_text(encoding="utf-8"))
        expected = Counter(normalized(item["text"]) for item in truth["messages"])
        expected[normalized("65秒后自")] += 1
        actual = Counter(normalized(item["payload"]["raw_text"]) for item in events)
        self.assertEqual(actual, expected)
        ok_ids = {item["payload"]["message_id"] for item in events if item["payload"]["raw_text"] == "OK"}
        self.assertEqual(len(ok_ids), 2)
        long = [item["payload"] for item in events if "我去看后面" in item["payload"]["raw_text"]]
        self.assertEqual(len(long), 1)
        self.assertIn("\n", long[0]["raw_text"])
        self.assertIn("入口安全再继续", long[0]["raw_text"])
        for item in events:
            self.assertEqual(item["payload"]["source"], "ocr")
            self.assertFalse(item["payload"]["metadata"]["reprocessed"]["new_inference"])
            self.assertIsNone(item["payload"]["author_hint"])
            self.assertEqual(item["payload"]["revision"], 1)
        rows = read_jsonl(trace)
        self.assertEqual(len(rows), 39)
        self.assertTrue(all(row["ocr_calls"] == 0 and not row["new_inference"] for row in rows))
        failure_frame = next(row for row in rows if row["frame_index"] == 25)
        self.assertNotIn("그", [box["text"] for box in failure_frame["ocr_boxes"]])
        rows = read_jsonl(metrics)
        self.assertEqual(rows[-1]["record_type"], "summary")
        self.assertFalse(rows[-1]["new_inference"])
        self.assertEqual(rows[-1]["frames"], 39)

    def test_without_reselection_preserves_recorded_text_and_does_not_claim_inference(self):
        data = [{"record_type": "frame", "frame_index": 0, "captured_at": "2026-11-03T19:09:00+08:00",
                 "source": "fixture", "ocr_boxes": [{"text": "그", "confidence": .99, "bbox": [0, 0, 200, 20],
                  "metadata": {"ocr": {"selected_profile": "ko", "candidates": [
                      {"profile": "base", "text": "ユキ:左の通路は安全です。", "confidence": .98},
                      {"profile": "ko", "text": "그", "confidence": .99}]}}}]}]
        path = self.directory/"recorded.jsonl"
        path.write_text(json.dumps(data[0], ensure_ascii=False)+"\n", encoding="utf-8")
        result = self.invoke(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        item = json.loads(result.stdout)
        self.assertEqual(item["payload"]["raw_text"], "그")
        self.assertEqual(item["payload"]["source"], "fixture")
        self.assertFalse(item["payload"]["metadata"]["reprocessed"]["new_inference"])

    def test_image_trace_same_coordinate_right_edge_merges_offset_softwrap(self):
        frame = {"record_type": "frame", "frame_index": 0, "source": "fixture",
                 "captured_at": "2026-11-03T19:09:00+08:00", "frame_width": 834,
                 "ocr_boxes": [
                     {"text": "小明:我去看后面，经过第二个蓝色箱", "bbox": [112, 10, 804.5, 39], "confidence": .99},
                     {"text": "子后停下，等我确认入口安全再继续。", "bbox": [111.5, 41.5, 496.5, 71.5], "confidence": .99}]}
        path = self.directory/"image-trace.jsonl"
        path.write_text(json.dumps(frame, ensure_ascii=False)+"\n", encoding="utf-8")
        result = self.invoke(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        item, = map(json.loads, result.stdout.splitlines())
        self.assertEqual(item["payload"]["raw_text"],
                         "小明:我去看后面，经过第二个蓝色箱\n子后停下，等我确认入口安全再继续。")
        self.assertEqual(item["payload"]["metadata"]["frame_width"], 834)

        # The image-coordinate right edge wins over a zero-origin crop size.
        frame["capture"] = {"region": {"width": 734}}
        path.write_text(json.dumps(frame, ensure_ascii=False)+"\n", encoding="utf-8")
        result = self.invoke(path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertEqual(json.loads(result.stdout)["payload"]["metadata"]["frame_width"], 834)

        # Explicit override has highest priority and can intentionally prevent
        # this grouping when the same-coordinate edge is not near the line end.
        result = self.invoke(path, "--frame-width", "1100")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 2)
        self.assertTrue(all(item["payload"]["metadata"]["frame_width"] == 1100
                            for item in map(json.loads, result.stdout.splitlines())))

    def test_right_edge_validation_for_override_frame_and_capture_sources(self):
        frame = {"record_type": "frame", "frame_index": 0, "source": "fixture",
                 "captured_at": "2026-11-03T19:09:00+08:00", "ocr_boxes": []}
        path = self.directory/"invalid-width.jsonl"
        for location in ("frame", "capture"):
            for value in (False, 0, -1, float("nan"), float("inf"), "734"):
                with self.subTest(location=location, value=value):
                    row = dict(frame)
                    if location == "frame":
                        row["frame_width"] = value
                    else:
                        row["capture"] = {"region": {"width": value}}
                    path.write_text(json.dumps(row)+"\n", encoding="utf-8")
                    result = self.invoke(path)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("frame width", result.stderr)
        path.write_text(json.dumps(frame)+"\n", encoding="utf-8")
        for value in ("0", "-1", "nan", "inf"):
            with self.subTest(override=value):
                result = self.invoke(path, "--frame-width", value)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn("frame width", result.stderr)

    def test_bad_input_and_existing_output_are_not_silently_accepted(self):
        path = self.directory/"existing.jsonl"
        original = b"original contents\n"
        path.write_bytes(original)
        result = self.invoke(SAMPLES/"recorded-ocr.jsonl", "--output", path)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(path.read_bytes(), original)
        result = self.invoke(SAMPLES/"recorded-ocr.jsonl", "--metrics", "-")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        malformed = self.directory/"malformed.jsonl"
        malformed.write_text('{"record_type":"frame","source":"ocr","captured_at":"2026-11-03T00:00:00+08:00"}\n', encoding="utf-8")
        result = self.invoke(malformed)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("ocr_boxes", result.stderr)


if __name__ == "__main__":
    unittest.main()
