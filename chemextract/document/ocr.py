"""OCR provider interface and a lazy PaddleOCR 3.x adapter."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Protocol

from chemextract.schemas import BoundingBox


class OcrUnavailableError(RuntimeError):
    """Raised when a page needs OCR but no usable provider is configured."""


@dataclass(frozen=True, slots=True)
class OcrLine:
    text: str
    confidence: float
    bbox: BoundingBox | None = None


class OcrEngine(Protocol):
    name: str

    def recognize(self, image: Any) -> list[OcrLine]:
        """Recognize ordered text lines in a rendered page image."""


class PaddleOcrEngine:
    """PaddleOCR 3.x integration initialized only when OCR is actually needed."""

    name = "paddleocr_pp-ocrv5"

    def __init__(
        self,
        *,
        language: str = "en",
        device: str = "cpu",
        minimum_confidence: float = 0.50,
        use_mobile_models: bool = True,
        model_source: str = "BOS",
    ) -> None:
        os.environ.setdefault("PADDLE_PDX_MODEL_SOURCE", model_source)
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        try:
            from paddleocr import PaddleOCR
        except ImportError as exc:
            raise OcrUnavailableError(
                "PaddleOCR is not installed. Install the 'ocr' dependency group and "
                "a compatible PaddlePaddle runtime."
            ) from exc

        model_options: dict[str, str] = {}
        if use_mobile_models:
            model_options = {
                "text_detection_model_name": "PP-OCRv5_mobile_det",
                "text_recognition_model_name": "PP-OCRv5_mobile_rec",
            }
        self._pipeline = PaddleOCR(
            lang=language,
            device=device,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            **model_options,
        )
        self._minimum_confidence = minimum_confidence

    def recognize(self, image: Any) -> list[OcrLine]:
        import numpy as np

        image_array = np.asarray(image)
        lines: list[OcrLine] = []
        for result in self._pipeline.predict(image_array):
            payload = result.json
            data = payload.get("res", payload)
            texts = data.get("rec_texts", [])
            scores = data.get("rec_scores", [])
            boxes = data.get("rec_boxes", [])
            for index, (text, score) in enumerate(zip(texts, scores, strict=False)):
                clean_text = str(text).strip()
                confidence = float(score)
                if not clean_text or confidence < self._minimum_confidence:
                    continue
                bbox = None
                if index < len(boxes) and len(boxes[index]) == 4:
                    x0, top, x1, bottom = (float(value) for value in boxes[index])
                    bbox = BoundingBox(x0=x0, top=top, x1=x1, bottom=bottom)
                lines.append(OcrLine(text=clean_text, confidence=confidence, bbox=bbox))
        return lines
