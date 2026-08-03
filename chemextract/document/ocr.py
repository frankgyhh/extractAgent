"""OCR provider interface and a lazy PaddleOCR 3.x adapter."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any, Protocol

import pypdfium2 as pdfium

from chemextract.document.native import stable_block_id
from chemextract.schemas import BoundingBox, DocumentBlock, SourceType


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


class LazyPaddleOcrEngine:
    """Delay Paddle model initialization until the parser finds a scanned page."""

    name = PaddleOcrEngine.name

    def __init__(self, *, language: str = "en", device: str = "cpu") -> None:
        self._language = language
        self._device = device
        self._engine: PaddleOcrEngine | None = None
        self._lock = RLock()

    def recognize(self, image: Any) -> list[OcrLine]:
        with self._lock:
            if self._engine is None:
                self._engine = PaddleOcrEngine(language=self._language, device=self._device)
            engine = self._engine
        return engine.recognize(image)


def extract_ocr_blocks_from_document(
    document: pdfium.PdfDocument,
    *,
    page_number: int,
    paper_id: str,
    engine: OcrEngine,
    render_dpi: int,
) -> list[DocumentBlock]:
    """Render and recognize one page from an already-open PDFium document."""

    if not 1 <= page_number <= len(document):
        raise ValueError(f"Page {page_number} is outside the PDF")
    if render_dpi < 72:
        raise ValueError("render_dpi must be at least 72")
    scale = render_dpi / 72.0
    page = document[page_number - 1]
    try:
        image = page.render(scale=scale).to_pil()
    finally:
        page.close()

    blocks: list[DocumentBlock] = []
    for ordinal, line in enumerate(engine.recognize(image), start=1):
        bbox = None
        if line.bbox is not None:
            bbox = BoundingBox(
                x0=line.bbox.x0 / scale,
                top=line.bbox.top / scale,
                x1=line.bbox.x1 / scale,
                bottom=line.bbox.bottom / scale,
            )
        blocks.append(
            DocumentBlock(
                block_id=stable_block_id(
                    paper_id,
                    page_number,
                    SourceType.OCR_TEXT,
                    ordinal,
                    line.text,
                ),
                paper_id=paper_id,
                page=page_number,
                source_type=SourceType.OCR_TEXT,
                text=line.text,
                parser=engine.name,
                bbox=bbox,
                ocr_confidence=line.confidence,
            )
        )
    return blocks


class PdfPageOcrProcessor:
    """Open a source PDF and perform bounded OCR on one requested page."""

    def __init__(self, engine: OcrEngine, *, render_dpi: int = 200) -> None:
        if render_dpi < 72:
            raise ValueError("render_dpi must be at least 72")
        self._engine = engine
        self._render_dpi = render_dpi

    def process_page(
        self,
        *,
        source_path: str,
        paper_id: str,
        page: int,
    ) -> list[DocumentBlock]:
        path = Path(source_path).resolve()
        if not path.is_file() or path.suffix.lower() != ".pdf":
            raise FileNotFoundError(f"PDF does not exist: {path}")
        document = pdfium.PdfDocument(str(path))
        try:
            return extract_ocr_blocks_from_document(
                document,
                page_number=page,
                paper_id=paper_id,
                engine=self._engine,
                render_dpi=self._render_dpi,
            )
        finally:
            document.close()


class LazyPaddlePageOcrProcessor:
    """Initialize PaddleOCR only when the Agent explicitly calls ``ocr_page``."""

    def __init__(self, *, language: str = "en", device: str = "cpu", render_dpi: int = 200) -> None:
        self._language = language
        self._device = device
        self._render_dpi = render_dpi
        self._processor: PdfPageOcrProcessor | None = None
        self._lock = RLock()

    def process_page(
        self,
        *,
        source_path: str,
        paper_id: str,
        page: int,
    ) -> list[DocumentBlock]:
        with self._lock:
            if self._processor is None:
                self._processor = PdfPageOcrProcessor(
                    PaddleOcrEngine(language=self._language, device=self._device),
                    render_dpi=self._render_dpi,
                )
            return self._processor.process_page(
                source_path=source_path,
                paper_id=paper_id,
                page=page,
            )
