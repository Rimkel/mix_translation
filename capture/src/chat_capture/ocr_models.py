"""Pinned CPU OCR routes and explicit, checksum-verified model preparation.

The default detector/classifier are shared by all recognition languages.  Model
preparation downloads files only; it never opens a camera or runs OCR inference.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from collections.abc import Sequence

from .stdio import diagnostic_stdout


LANGUAGES = ("base", "ko", "ru")


def normalize_languages(value: str | Sequence[str]) -> tuple[str, ...]:
    """Validate language codes, returning each once in a deterministic order."""
    if isinstance(value, str):
        values = value.split(",")
    elif isinstance(value, Sequence):
        values = list(value)
    else:
        raise ValueError("OCR languages must be comma-separated codes or a sequence: base,ko,ru")
    if not values or any(not isinstance(item, str) or not item.strip() for item in values):
        raise ValueError("OCR languages must not be empty; choose base,ko,ru")
    requested = {item.strip().lower() for item in values}
    unknown = requested.difference(LANGUAGES)
    if unknown:
        raise ValueError(f"Unknown OCR languages: {', '.join(sorted(unknown))}; choose base,ko,ru")
    return tuple(language for language in LANGUAGES if language in requested)


def engine_params(language: str, model_dir: Path | None = None) -> dict:
    """Return explicit model routes rather than relying on upstream defaults."""
    normalized = normalize_languages((language,))
    language = normalized[0]
    from rapidocr import EngineType, ModelType, OCRVersion

    rec_lang, rec_version, rec_size = {
        "base": ("ch", "PP-OCRv6", "small"),
        "ko": ("korean", "PP-OCRv5", "mobile"),
        "ru": ("cyrillic", "PP-OCRv5", "mobile"),
    }[language]
    params = {
        "Global.log_level": "warning",
        "Global.text_score": 0.0,
        "EngineConfig.onnxruntime.use_cuda": False,
        "EngineConfig.onnxruntime.use_dml": False,
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        "Det.engine_type": EngineType.ONNXRUNTIME,
        "Det.lang_type": "ch",
        "Det.model_type": ModelType.SMALL,
        "Det.ocr_version": OCRVersion.PPOCRV6,
        "Cls.engine_type": EngineType.ONNXRUNTIME,
        "Cls.lang_type": "ch",
        "Cls.model_type": ModelType.MOBILE,
        "Cls.ocr_version": OCRVersion.PPOCRV4,
        "Rec.engine_type": EngineType.ONNXRUNTIME,
        "Rec.lang_type": rec_lang,
        "Rec.model_type": ModelType(rec_size),
        "Rec.ocr_version": OCRVersion(rec_version),
    }
    if language != "base":
        params.update({"Global.use_det": False, "Global.use_cls": False})
    if model_dir is not None:
        params["Global.model_root_dir"] = str(Path(model_dir).expanduser().resolve())
    return params


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def prepare_models(languages: str | Sequence[str], model_dir: Path | None = None) -> dict:
    """Prepare shared det/cls and requested rec models; verify every saved file.

    RapidOCR 3.10.0 verifies an existing cached file but does not verify a newly
    downloaded file.  Checking its final bytes here covers both cases.  Failure
    retains the file and reports its location for diagnosis, without claiming it
    is usable.  Returned strings and integers can be written directly as JSON.
    """
    languages = normalize_languages(languages)
    with diagnostic_stdout():
        try:
            from rapidocr import RapidOCR
            from rapidocr.inference_engine.base import FileInfo, InferSession
            from rapidocr.utils.download_models import download_task

            shared = RapidOCR(params=engine_params("base", model_dir)).cfg
            cache_dir = Path(shared.Global.model_root_dir).expanduser().resolve()
            cache_dir.mkdir(parents=True, exist_ok=True)
            tasks = [("det", "base", shared.Det), ("cls", "base", shared.Cls)]
            for language in languages:
                cfg = shared if language == "base" else RapidOCR(params=engine_params(language, model_dir)).cfg
                tasks.append(("rec", language, cfg.Rec))
        except Exception as exc:
            raise RuntimeError(f"Cannot initialize OCR model preparation: {type(exc).__name__}: {exc}; check RapidOCR installation and model cache permissions") from exc

        models = []
        for task, language, cfg in tasks:
            path, url = cache_dir, None
            try:
                file_info = FileInfo(cfg.engine_type, cfg.ocr_version, cfg.task_type,
                                     cfg.lang_type, cfg.model_type)
                registered = InferSession.get_model_url(file_info)
                url = str(registered["model_dir"])
                expected = str(registered.get("SHA256", "")).lower()
                if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
                    raise ValueError("Official model route does not contain a valid SHA256")
                path = cache_dir / Path(url).name
                download_task(cache_dir, file_info)
                actual = _sha256(path)
                if actual != expected:
                    raise ValueError(f"SHA256 mismatch: expected {expected}, got {actual}; downloaded file must not be used")
                models.append({"task": task, "language": language, "path": str(path),
                               "url": url, "sha256": actual, "bytes": path.stat().st_size})
            except Exception as exc:
                raise RuntimeError(f"Cannot prepare OCR {task} model ({language}): {type(exc).__name__}: {exc}; file/cache={path}; URL={url}; check network/proxy, disk space and file permissions") from exc
    return {"languages": list(languages), "models": models}
