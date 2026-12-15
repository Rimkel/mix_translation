"""Multilingual routing and failure tests; synthetic outputs do not verify OCR."""
from contextlib import redirect_stderr, redirect_stdout
from enum import Enum
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from chat_capture.layout import group_messages
from chat_capture.ocr import RapidCPU
from chat_capture.ocr_models import normalize_languages, prepare_models
from chat_capture.ocr_selection import select_candidate


ROOT = Path(__file__).resolve().parents[1]
POLYGON = [[0, 0], [120, 0], [120, 30], [0, 30]]


def fake_rapidocr(factory):
    class EngineType(str, Enum):
        ONNXRUNTIME = "onnxruntime"

    class ModelType(str, Enum):
        SMALL = "small"
        MOBILE = "mobile"

    class OCRVersion(str, Enum):
        PPOCRV4 = "PP-OCRv4"
        PPOCRV5 = "PP-OCRv5"
        PPOCRV6 = "PP-OCRv6"

    module = ModuleType("rapidocr")
    module.RapidOCR = factory
    module.EngineType, module.ModelType, module.OCRVersion = EngineType, ModelType, OCRVersion
    return module


def make_adapter(results, languages=("base", "ko", "ru"), polygons=None):
    """Provide distinct fake recognizers and crop tokens, without loading models."""
    polygons = [POLYGON] if polygons is None else polygons
    crops = [object() for _ in polygons]
    rotated = [object() for _ in polygons]
    engines = {}
    profiles = {"ch": "base", "korean": "ko", "cyrillic": "ru"}

    def factory(*, params):
        profile = profiles[params["Rec.lang_type"]]
        engine = Mock(name=profile)
        engine.return_value = SimpleNamespace(boxes=polygons)
        engine.crop_text_regions.return_value = crops
        engine.cls_and_rotate.return_value = (rotated, SimpleNamespace())
        txts, scores = results.get(profile, ([""] * len(polygons), [0.0] * len(polygons)))
        engine.recognize_txt.return_value = SimpleNamespace(txts=txts, scores=scores)
        engines[profile] = engine
        return engine

    rapidocr = fake_rapidocr(Mock(side_effect=factory))
    with patch.dict(sys.modules, {"rapidocr": rapidocr}):
        adapter = RapidCPU(languages=languages)
    return adapter, engines, crops, rotated


class MultilingualAdapterTests(unittest.TestCase):
    def test_detects_once_and_shares_rotated_crops_in_order(self):
        polygons = [POLYGON, [[0, 50], [120, 50], [120, 80], [0, 80]]]
        adapter, engines, crops, rotated = make_adapter({
            "base": (["unreadable", "unreadable"], [0.2, 0.2]),
            "ko": (["안녕하세요", "bad"], [0.98, 0.1]),
            "ru": (["bad", "Привет всем"], [0.1, 0.99]),
        }, polygons=polygons)
        image = object()
        boxes = adapter.recognize(image, (2, 2), (3, 5))
        engines["base"].assert_called_once_with(image, use_det=True, use_cls=False, use_rec=False)
        engines["base"].crop_text_regions.assert_called_once_with(image, polygons)
        engines["base"].cls_and_rotate.assert_called_once_with(crops)
        for engine in engines.values():
            engine.recognize_txt.assert_called_once_with(rotated)
        engines["ko"].assert_not_called()
        engines["ru"].assert_not_called()
        self.assertEqual([box.text for box in boxes], ["안녕하세요", "Привет всем"])
        self.assertEqual(boxes[0].bbox, (3, 5, 63, 20))
        self.assertEqual(boxes[1].bbox, (3, 30, 63, 45))
        self.assertEqual(set(adapter.last_stats["recognition_ms"]), {"base", "ko", "ru"})

    def test_blank_base_recognition_cannot_remove_korean_detection(self):
        adapter, _, _, _ = make_adapter({
            "base": ([""], [0.0]), "ko": (["준비 완료"], [0.99]), "ru": ([""], [0.0]),
        })
        box, = adapter.recognize(object(), (1, 1), (0, 0))
        self.assertEqual(box.text, "준비 완료")
        self.assertEqual(box.metadata["ocr"]["selected_profile"], "ko")

    def test_no_detections_skips_crop_classifier_and_all_recognition(self):
        adapter, engines, _, _ = make_adapter({}, polygons=[])
        self.assertEqual(adapter.recognize(object(), (1, 1), (0, 0)), [])
        engines["base"].crop_text_regions.assert_not_called()
        engines["base"].cls_and_rotate.assert_not_called()
        for engine in engines.values():
            engine.recognize_txt.assert_not_called()

    def test_bad_text_or_score_count_fails_without_silent_truncation(self):
        for txts, scores in (([], []), (None, None), (["안녕"], []), (["one", "two"], [0.9, 0.8])):
            with self.subTest(txts=txts, scores=scores):
                adapter, _, _, _ = make_adapter({"ko": (txts, scores)})
                with self.assertRaisesRegex(ValueError, "inconsistent"):
                    adapter.recognize(object(), (1, 1), (0, 0))

    def test_bad_crop_or_classification_count_is_reported(self):
        for stage in ("crop", "classification"):
            with self.subTest(stage=stage):
                adapter, engines, _, _ = make_adapter({})
                if stage == "crop":
                    engines["base"].crop_text_regions.return_value = []
                else:
                    engines["base"].cls_and_rotate.return_value = ([], None)
                with self.assertRaisesRegex(ValueError, "count differs"):
                    adapter.recognize(object(), (1, 1), (0, 0))
                for engine in engines.values():
                    engine.recognize_txt.assert_not_called()

    def test_low_score_and_unknown_score_texts_are_retained(self):
        for score in (0.04, None, float("nan")):
            with self.subTest(score=score):
                adapter, _, _, _ = make_adapter({"ko": (["네"], [score] if score is not None else None)}, languages=("ko",))
                box, = adapter.recognize(object(), (1, 1), (0, 0))
                self.assertEqual(box.text, "네")
                self.assertEqual(box.confidence, 0.04 if score == 0.04 else None)

    def test_ascii_ok_is_not_replaced_by_cyrillic_lookalikes(self):
        adapter, _, _, _ = make_adapter({
            "base": (["OK"], [0.95]), "ko": (["OK"], [0.99]), "ru": (["ОК"], [0.99]),
        })
        box, = adapter.recognize(object(), (1, 1), (0, 0))
        self.assertEqual(box.text, "OK")
        self.assertEqual(box.metadata["ocr"]["selected_profile"], "base")
        self.assertIn("guard", box.metadata["ocr"]["selection"])

    def test_single_profile_does_not_use_base_recognition(self):
        for profile, text in (("ko", "안녕"), ("ru", "Привет")):
            with self.subTest(profile=profile):
                adapter, engines, _, rotated = make_adapter({profile: ([text], [0.97])}, languages=(profile,))
                box, = adapter.recognize(object(), (1, 1), (0, 0))
                self.assertEqual(box.text, text)
                engines["base"].recognize_txt.assert_not_called()
                engines[profile].recognize_txt.assert_called_once_with(rotated)

    def test_candidate_metadata_survives_layout_without_claiming_identity(self):
        adapter, _, _, _ = make_adapter({
            "base": (["bad"], [0.2]), "ko": (["Min: 안녕"], [0.96]), "ru": (["bad"], [0.1]),
        })
        boxes = adapter.recognize(object(), (1, 1), (0, 0))
        observation, = group_messages(boxes)
        self.assertIsNone(observation.author_hint)
        metadata = observation.metadata["lines"][0]["boxes"][0]["ocr"]
        self.assertEqual(metadata["selected_profile"], "ko")
        self.assertEqual([candidate["profile"] for candidate in metadata["candidates"]], ["base", "ko", "ru"])
        self.assertEqual(metadata["candidates"][0]["text"], "bad")
        self.assertNotIn("language", metadata)
        json.dumps(observation.metadata, ensure_ascii=False, allow_nan=False)

    def test_model_failure_reports_error_and_routes_library_log_to_stderr(self):
        adapter, engines, _, _ = make_adapter({})

        def fail(crops):
            print("synthetic model download failure")
            raise OSError("model unavailable")

        engines["ko"].recognize_txt.side_effect = fail
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            with self.assertRaisesRegex(RuntimeError, "prepare-models"):
                adapter.recognize(object(), (1, 1), (0, 0))
        self.assertEqual(output.getvalue(), "")
        self.assertIn("synthetic model download failure", errors.getvalue())
        engines["ru"].recognize_txt.assert_not_called()


class CandidateSelectionTests(unittest.TestCase):
    def test_manual_capture_complete_japanese_beats_single_hangul_fragment(self):
        # Actual candidates/scores from manual trace frames 25/26. This is a
        # selection regression, not a fresh OCR accuracy measurement.
        candidates = [{"profile": "base", "text": "ユキ:左の通路は安全です。", "confidence": 0.98755},
                      {"profile": "ko", "text": "그", "confidence": 0.99361}]
        selected, reason = select_candidate(candidates)
        self.assertEqual(selected, 0)
        self.assertEqual(reason, "complete_candidate_over_truncated_result")

    def test_high_confidence_complete_specialist_beats_truncated_specialist(self):
        candidates = [{"profile": "ko", "text": "민수: 모두 모였어요.", "confidence": 0.96},
                      {"profile": "ru", "text": "Я", "confidence": 0.99}]
        selected, reason = select_candidate(candidates)
        self.assertEqual(selected, 0)
        self.assertEqual(reason, "complete_candidate_over_truncated_result")

    def test_complete_specialist_still_wins_over_empty_or_short_base(self):
        for base_text in ("", "Min:"):
            with self.subTest(base_text=base_text):
                candidates = [{"profile": "base", "text": base_text, "confidence": 0.98},
                              {"profile": "ko", "text": "Min: 모두 준비됐어요.", "confidence": 0.99}]
                self.assertEqual(select_candidate(candidates)[0], 1)

    def test_valid_single_native_character_is_not_filtered(self):
        for profile, text in (("ko", "네"), ("ru", "Я")):
            with self.subTest(profile=profile):
                candidates = [{"profile": "base", "text": "", "confidence": 0.0},
                              {"profile": profile, "text": text, "confidence": 0.99}]
                self.assertEqual(select_candidate(candidates)[0], 1)

    def test_low_confidence_long_text_cannot_override_confident_short_reply(self):
        candidates = [{"profile": "base", "text": "uncertain result", "confidence": 0.73},
                      {"profile": "ko", "text": "네", "confidence": 0.99}]
        self.assertEqual(select_candidate(candidates)[0], 1)

    def test_similar_length_candidates_still_follow_score(self):
        candidates = [{"profile": "base", "text": "some uncertain text", "confidence": 0.95},
                      {"profile": "ko", "text": "민수: 같이 들어가요.", "confidence": 0.99}]
        self.assertEqual(select_candidate(candidates)[0], 1)

    def test_empty_or_absent_base_prefers_near_score_native_script(self):
        for include_base in (True, False):
            with self.subTest(include_base=include_base):
                candidates = ([{"profile": "base", "text": "", "confidence": 0.0}]
                              if include_base else [])
                candidates += [{"profile": "ko", "text": "npnBeT", "confidence": 0.86305},
                               {"profile": "ru", "text": "привет", "confidence": 0.85428}]
                selected, reason = select_candidate(candidates)
                self.assertEqual(candidates[selected]["text"], "привет")
                self.assertEqual(reason, "native_script_near_best_score")

    def test_low_native_score_does_not_override_clear_ascii_candidate(self):
        candidates = [{"profile": "ko", "text": "OK", "confidence": 0.98},
                      {"profile": "ru", "text": "ОК", "confidence": 0.22}]
        self.assertEqual(select_candidate(candidates)[0], 0)

    def test_pure_ascii_fallback_and_all_blank_are_retained(self):
        candidates = [{"profile": "ko", "text": "OK", "confidence": 0.96},
                      {"profile": "ru", "text": "OK", "confidence": 0.97}]
        self.assertEqual(select_candidate(candidates)[0], 1)
        candidates = [{"profile": "ko", "text": "", "confidence": 0.0},
                      {"profile": "ru", "text": " ", "confidence": None}]
        self.assertEqual(select_candidate(candidates), (0, "all_candidates_blank"))

    def test_specialist_without_native_script_cannot_replace_base(self):
        candidates = [{"profile": "base", "text": "こんにちは", "confidence": 0.8},
                      {"profile": "ko", "text": "garbled", "confidence": 0.99},
                      {"profile": "ru", "text": "garbled", "confidence": 0.99}]
        self.assertEqual(select_candidate(candidates)[0], 0)

    def test_equal_scores_preserve_base_but_higher_native_score_wins(self):
        candidates = [{"profile": "base", "text": "unknown", "confidence": 0.7},
                      {"profile": "ru", "text": "Привет", "confidence": 0.7}]
        self.assertEqual(select_candidate(candidates)[0], 0)
        candidates[1]["confidence"] = 0.71
        self.assertEqual(select_candidate(candidates)[0], 1)

    def test_korean_reply_is_not_removed_by_short_ascii_author_guard(self):
        candidates = [{"profile": "base", "text": "Min: ", "confidence": 0.96642},
                      {"profile": "ko", "text": "Min:예", "confidence": 0.99856},
                      {"profile": "ru", "text": "Min: l", "confidence": 0.9097}]
        selected, _ = select_candidate(candidates)
        self.assertEqual(candidates[selected]["profile"], "ko")
        self.assertEqual(candidates[selected]["text"], "Min:예")

    def test_russian_reply_is_not_removed_by_high_ascii_confidence_guard(self):
        candidates = [{"profile": "base", "text": "Ivan: a", "confidence": 0.95665},
                      {"profile": "ko", "text": "Ivan: a", "confidence": 0.90853},
                      {"profile": "ru", "text": "Ivan: Да", "confidence": 0.96201}]
        selected, _ = select_candidate(candidates)
        self.assertEqual(candidates[selected]["profile"], "ru")
        self.assertEqual(candidates[selected]["text"], "Ivan: Да")


class ModelPreparationTests(unittest.TestCase):
    def test_language_codes_are_validated_and_normalized_before_model_loading(self):
        self.assertEqual(normalize_languages(" RU,base,ko,ru "), ("base", "ko", "ru"))
        self.assertEqual(normalize_languages(["ru", "ru"]), ("ru",))
        for value in ("", "base,", "ko,,ru", "ru,korean", [], None, ["ko", 3]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_languages(value)

    def fake_download_modules(self, directory, corrupt=False):
        def cfg(task, language):
            return SimpleNamespace(engine_type="onnxruntime", ocr_version="test", task_type=task,
                                   lang_type=language, model_type="test")

        def engine(*, params):
            print("synthetic preparation log")
            return SimpleNamespace(cfg=SimpleNamespace(
                Global=SimpleNamespace(model_root_dir=directory),
                Det=cfg("det", "shared"), Cls=cfg("cls", "shared"),
                Rec=cfg("rec", params["Rec.lang_type"])))

        def model_info(info):
            task, language = info[2], info[3]
            content = f"model:{task}:{language}".encode("utf-8")
            return {"model_dir": f"https://models.invalid/{task}-{language}.onnx",
                    "SHA256": hashlib.sha256(content).hexdigest()}

        def download(cache, info):
            print("synthetic download log")
            task, language = info[2], info[3]
            content = b"corrupted" if corrupt else f"model:{task}:{language}".encode("utf-8")
            (cache / f"{task}-{language}.onnx").write_bytes(content)

        rapidocr = fake_rapidocr(engine)
        base = ModuleType("rapidocr.inference_engine.base")
        base.FileInfo = lambda *values: values
        base.InferSession = SimpleNamespace(get_model_url=model_info)
        downloads = ModuleType("rapidocr.utils.download_models")
        downloads.download_task = Mock(side_effect=download)
        return {"rapidocr": rapidocr, "rapidocr.inference_engine.base": base,
                "rapidocr.utils.download_models": downloads}, downloads.download_task

    def test_prepare_downloads_shared_models_once_and_verifies_final_bytes(self):
        directory = (ROOT / ".tmp" / f"model-prepare-{uuid4().hex}").resolve()
        directory.mkdir(parents=True)
        try:
            modules, download = self.fake_download_modules(directory)
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict(sys.modules, modules), redirect_stdout(output), redirect_stderr(errors):
                report = prepare_models("ko,ru", directory)
            self.assertEqual(output.getvalue(), "")
            self.assertIn("synthetic download log", errors.getvalue())
            self.assertEqual(download.call_count, 4)
            self.assertEqual([(m["task"], m["language"]) for m in report["models"]],
                             [("det", "base"), ("cls", "base"), ("rec", "ko"), ("rec", "ru")])
            for model in report["models"]:
                self.assertEqual(model["sha256"], hashlib.sha256(Path(model["path"]).read_bytes()).hexdigest())
            json.dumps(report, allow_nan=False)
        finally:
            self.assertTrue(directory.is_relative_to((ROOT / ".tmp").resolve()))
            shutil.rmtree(directory)

    def test_new_download_checksum_failure_is_reported_without_claiming_success(self):
        directory = (ROOT / ".tmp" / f"model-corrupt-{uuid4().hex}").resolve()
        directory.mkdir(parents=True)
        try:
            modules, download = self.fake_download_modules(directory, corrupt=True)
            output, errors = io.StringIO(), io.StringIO()
            with patch.dict(sys.modules, modules), redirect_stdout(output), redirect_stderr(errors):
                with self.assertRaisesRegex(RuntimeError, "SHA256 mismatch"):
                    prepare_models("ko,ru", directory)
            self.assertEqual(output.getvalue(), "")
            self.assertEqual(download.call_count, 1)
            self.assertEqual((directory / "det-shared.onnx").read_bytes(), b"corrupted")
        finally:
            self.assertTrue(directory.is_relative_to((ROOT / ".tmp").resolve()))
            shutil.rmtree(directory)


class RealNativeScriptRegressionTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("CAPTURE_REAL_OCR") == "1", "opt-in real CPU OCR; synthetic adapter tests do not verify recognition")
    def test_russian_native_candidate_beats_near_score_latin_lookalikes(self):
        # This is a routing regression, not a claim that every short reply is
        # accurate. The literal four-row ground truth remains in the manifest;
        # Я / Нет are known inexact outputs in the initial validation record.
        result = subprocess.run(
            [sys.executable, str(ROOT / "run.py"), "replay",
             str(ROOT / "samples/multilingual/short-replies.json"),
             "--ocr-languages", "base,ko,ru"],
            capture_output=True, encoding="utf-8", timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(events), 4)
        matches = [event["payload"] for event in events if event["payload"]["raw_text"] == "привет"]
        self.assertEqual(len(matches), 1)
        payload, = matches
        self.assertEqual(payload["source"], "ocr")
        self.assertEqual(payload["metadata"]["lines"][0]["boxes"][0]["ocr"]["selected_profile"], "ru")


if __name__ == "__main__":
    unittest.main()
