"""Real CPU RapidOCR adapter; model initialization is lazy and measured by caller."""
from pathlib import Path
import math
from time import perf_counter

from .stdio import diagnostic_stdout

from .models import OCRBox
from .ocr_models import engine_params, normalize_languages
from .ocr_selection import confidence as normalize_confidence, select_candidate


def read_image(path: Path):
    import cv2
    import numpy as np
    # imread does not reliably handle Windows non-ASCII paths.
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise ValueError(f"cannot decode image: {path}")
    return image


def preprocess(image, scale: float = 2.0, mode: str = "none", region=None):
    import cv2
    import numpy as np
    if image.dtype != np.uint8:
        raise ValueError("only 8-bit images supported; convert explicitly to avoid clipping")
    offset = (0, 0)
    if region:
        x, y, w, h = (region[k] for k in ("left", "top", "width", "height"))
        if min(x, y) < 0 or min(w, h) <= 0 or x + w > image.shape[1] or y + h > image.shape[0]:
            raise ValueError("region is outside image bounds")
        image = image[y:y+h, x:x+w]
        offset = (x, y)
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    elif image.shape[2] == 4:
        # Explicit alpha composition; raw transparent RGB may be arbitrary.
        alpha = image[:, :, 3:4].astype(np.float32) / 255
        image = (image[:, :, :3] * alpha + 24 * (1-alpha)).round().astype(np.uint8)
    if mode == "clahe":
        lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB)
        lab[:, :, 0] = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(lab[:, :, 0])
        image = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    original_h, original_w = image.shape[:2]
    if scale != 1:
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    # Actual scale after integer rounding, independently in each dimension.
    return image, (image.shape[1]/original_w, image.shape[0]/original_h), offset


class RapidCPU:
    def __init__(self, model_dir: Path | None = None, languages=("base",), *, balanced=False):
        self.languages = normalize_languages(languages)
        self.last_stats = {}

        def params(language):
            options = engine_params(language, model_dir)
            if balanced:
                # A long chat line otherwise pads every short reply in its CPU batch.
                options["Rec.rec_batch_num"] = 1
                if language == "base":
                    # Only cap detection. Recognition still sees full-size crops.
                    options.update({"Det.limit_type": "max", "Det.limit_side_len": 1408})
            return options

        with diagnostic_stdout():
            from rapidocr import RapidOCR
            # One shared detector/classifier. Dedicated engines only load Rec.
            self.engine = RapidOCR(params=params("base"))
            self.recognizers = {
                language: self.engine if language == "base" else RapidOCR(params=params(language))
                for language in self.languages
            }

    def _multilingual(self, image):
        from types import SimpleNamespace
        begin = perf_counter()
        detected = self.engine(image, use_det=True, use_cls=False, use_rec=False)
        polygons = detected.boxes
        self.last_stats = {"profiles": list(self.languages), "detection_ms": (perf_counter()-begin)*1000,
                           "recognition_ms": {}}
        if polygons is None or len(polygons) == 0:
            return SimpleNamespace(txts=[], boxes=[], scores=[]), []
        crops = self.engine.crop_text_regions(image, polygons)
        if len(crops) != len(polygons):
            raise ValueError("OCR crop count differs from detection count")
        begin = perf_counter()
        crops, _ = self.engine.cls_and_rotate(crops)
        if crops is None or len(crops) != len(polygons):
            raise ValueError("OCR classification count differs from detection count")
        self.last_stats["classification_ms"] = (perf_counter()-begin)*1000
        results = {}
        for profile, recognizer in self.recognizers.items():
            begin = perf_counter()
            result = recognizer.recognize_txt(crops)
            if result.txts is None or len(result.txts) != len(polygons):
                raise ValueError(f"OCR {profile} returned inconsistent text/box counts")
            scores = result.scores
            if scores is not None and len(scores) != len(polygons):
                raise ValueError(f"OCR {profile} returned inconsistent score counts")
            results[profile] = (result.txts, scores)
            self.last_stats["recognition_ms"][profile] = (perf_counter()-begin)*1000
        texts, scores, diagnostics = [], [], []
        for index in range(len(polygons)):
            candidates = [{"profile": profile, "text": texts[index],
                           "confidence": normalize_confidence(values[index]) if values is not None else None}
                          for profile, (texts, values) in results.items()]
            selected, reason = select_candidate(candidates)
            chosen = candidates[selected]
            texts.append(chosen["text"])
            scores.append(chosen["confidence"])
            diagnostics.append({"selected_profile": chosen["profile"], "selection": reason,
                                "candidates": candidates})
        return SimpleNamespace(txts=texts, boxes=polygons, scores=scores), diagnostics

    def recognize(self, image, scales, offset):
        # Third-party progress/print output must never contaminate JSONL stdout.
        with diagnostic_stdout():
            try:
                if getattr(self, "languages", ("base",)) != ("base",):
                    result, diagnostics = self._multilingual(image)
                else:
                    result, diagnostics = self.engine(image), []
                    self.last_stats = {"profiles": ["base"]}
                    elapsed = getattr(result, "elapse_list", None)
                    if isinstance(elapsed, (list, tuple)) and len(elapsed) == 3 and all(
                            isinstance(v, (float, int)) and math.isfinite(v) for v in elapsed):
                        self.last_stats.update(detection_ms=elapsed[0]*1000, classification_ms=elapsed[1]*1000,
                                               recognition_ms={"base": elapsed[2]*1000})
            except ValueError:
                raise
            except Exception as exc:
                raise RuntimeError(f"OCR inference/model loading failed: {type(exc).__name__}: {exc}. "
                                   "Run prepare-models with the same --ocr-languages/--model-dir before capture.") from exc
        if result.txts is None or result.boxes is None:
            return []
        if len(result.txts) != len(result.boxes):
            raise ValueError("OCR returned inconsistent text/box counts; refusing to drop detections")
        scores = getattr(result, "scores", None)
        if scores is not None and len(scores) != len(result.txts):
            raise ValueError("OCR returned inconsistent score counts")
        sx, sy = scales
        ox, oy = offset
        boxes = []
        for index, (text, polygon) in enumerate(zip(result.txts, result.boxes)):
            xs = [float(p[0])/sx + ox for p in polygon]
            ys = [float(p[1])/sy + oy for p in polygon]
            if not xs or not all(math.isfinite(v) for v in xs + ys):
                raise ValueError("OCR returned invalid coordinates")
            score = scores[index] if scores is not None else None
            confidence = normalize_confidence(score)
            boxes.append(OCRBox(text, (min(xs), min(ys), max(xs), max(ys)),
                                confidence, {"ocr": diagnostics[index]} if diagnostics else {}))
        return boxes
