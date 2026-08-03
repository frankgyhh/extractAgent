"""Adaptive parser for digital, scanned, and mixed PDF documents."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber
import pypdfium2 as pdfium

from chemextract.document.classifier import ClassificationThresholds, classify_page
from chemextract.document.native import (
    extract_native_table_blocks,
    extract_native_text_block,
    image_coverage,
)
from chemextract.document.ocr import (
    OcrEngine,
    OcrUnavailableError,
    extract_ocr_blocks_from_document,
)
from chemextract.document.tables import extract_camelot_table_blocks
from chemextract.schemas import (
    DocumentBlock,
    PageContentType,
    ParsedDocument,
)


@dataclass(frozen=True, slots=True)
class ParserConfig:
    render_dpi: int = 200
    strict_ocr: bool = True
    extract_tables: bool = True
    use_camelot: bool = True
    thresholds: ClassificationThresholds = field(default_factory=ClassificationThresholds)

    def __post_init__(self) -> None:
        if self.render_dpi < 72:
            raise ValueError("render_dpi must be at least 72")


class AdaptivePdfParser:
    """Route each page independently and emit one common provenance model."""

    def __init__(
        self,
        *,
        ocr_engine: OcrEngine | None = None,
        config: ParserConfig | None = None,
    ) -> None:
        self._ocr_engine = ocr_engine
        self._config = config or ParserConfig()

    def parse(self, pdf_path: str | Path, *, paper_id: str | None = None) -> ParsedDocument:
        path = Path(pdf_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"PDF does not exist: {path}")
        if path.suffix.lower() != ".pdf":
            raise ValueError(f"Expected a PDF file: {path}")

        resolved_paper_id = paper_id or path.stem
        blocks: list[DocumentBlock] = []
        reports = []
        document_warnings: list[str] = []
        pdfium_document = pdfium.PdfDocument(str(path))
        try:
            with pdfplumber.open(path) as pdf:
                if len(pdf.pages) != len(pdfium_document):
                    raise RuntimeError("PDF backends disagree on page count")
                for page_number, page in enumerate(pdf.pages, start=1):
                    native_block = extract_native_text_block(page, resolved_paper_id, page_number)
                    native_text = native_block.text if native_block else ""
                    image_count, coverage = image_coverage(page)
                    report = classify_page(
                        page_number=page_number,
                        native_text=native_text,
                        image_count=image_count,
                        image_coverage_ratio=coverage,
                        thresholds=self._config.thresholds,
                    )

                    if native_block is not None:
                        blocks.append(native_block)
                    if (
                        self._config.extract_tables
                        and report.content_type != PageContentType.SCANNED
                    ):
                        blocks.extend(
                            extract_native_table_blocks(page, resolved_paper_id, page_number)
                        )

                    if report.ocr_required:
                        if self._ocr_engine is None:
                            warning = "ocr_required_but_provider_is_not_configured"
                            report.warnings.append(warning)
                            document_warnings.append(f"page {page_number}: {warning}")
                            if self._config.strict_ocr:
                                raise OcrUnavailableError(
                                    f"Page {page_number} requires OCR, "
                                    "but no OCR engine was provided"
                                )
                        else:
                            blocks.extend(
                                extract_ocr_blocks_from_document(
                                    pdfium_document,
                                    page_number=page_number,
                                    paper_id=resolved_paper_id,
                                    engine=self._ocr_engine,
                                    render_dpi=self._config.render_dpi,
                                )
                            )
                            report.ocr_applied = True
                    reports.append(report)

                if self._config.extract_tables and self._config.use_camelot:
                    native_pages = [
                        report.page
                        for report in reports
                        if report.content_type != PageContentType.SCANNED
                    ]
                    camelot_blocks, camelot_warnings = extract_camelot_table_blocks(
                        path,
                        resolved_paper_id,
                        native_pages,
                    )
                    blocks.extend(camelot_blocks)
                    document_warnings.extend(camelot_warnings)
        finally:
            pdfium_document.close()

        return ParsedDocument(
            paper_id=resolved_paper_id,
            source_path=str(path),
            page_count=len(reports),
            pages=reports,
            blocks=blocks,
            warnings=document_warnings,
        )
