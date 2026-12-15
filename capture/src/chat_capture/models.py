"""Internal geometry uses (left, top, right, bottom) in source-image pixels."""
from dataclasses import dataclass, field


@dataclass
class OCRBox:
    text: str
    bbox: tuple[float, float, float, float]
    confidence: float | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class Observation:
    raw_text: str
    bbox: tuple[float, float, float, float]
    ocr_confidence: float | None = None
    author_hint: str | None = None
    metadata: dict = field(default_factory=dict)
