"""Tests for page routing, OCR provenance, and parser failure behavior."""

from __future__ import annotations

import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from chemextract.document import AdaptivePdfParser, ParserConfig
from chemextract.document.classifier import ClassificationThresholds, classify_page
from chemextract.document.ocr import OcrLine, OcrUnavailableError
from chemextract.schemas import BoundingBox, PageContentType, SourceType


class FakeOcrEngine:
    name = "fake_ocr"

    def __init__(self) -> None:
        self.call_count = 0

    def recognize(self, image: object) -> list[OcrLine]:
        self.call_count += 1
        return [
            OcrLine(
                text="Catalyst Ru/C, temperature 453 K",
                confidence=0.97,
                bbox=BoundingBox(x0=20, top=30, x1=400, bottom=70),
            )
        ]


def create_image_only_pdf(path: Path) -> None:
    image = Image.new("RGB", (1000, 1400), "white")
    draw = ImageDraw.Draw(image)
    draw.text((80, 100), "Catalyst Ru/C", fill="black")
    draw.text((80, 160), "Reaction temperature: 453 K", fill="black")
    image.save(path, "PDF", resolution=150.0)


def temporary_pdf_path(name: str) -> Path:
    root = Path("tmp/pdfs")
    root.mkdir(parents=True, exist_ok=True)
    return root / name


class PageClassifierTests(unittest.TestCase):
    thresholds = ClassificationThresholds()

    def test_reliable_text_uses_native_parser_even_with_figures(self) -> None:
        report = classify_page(
            page_number=1,
            native_text="A" * 150,
            image_count=2,
            image_coverage_ratio=0.50,
            thresholds=self.thresholds,
        )
        self.assertEqual(report.content_type, PageContentType.DIGITAL)
        self.assertFalse(report.ocr_required)

    def test_raster_dominant_page_routes_to_ocr(self) -> None:
        report = classify_page(
            page_number=1,
            native_text="",
            image_count=1,
            image_coverage_ratio=0.95,
            thresholds=self.thresholds,
        )
        self.assertEqual(report.content_type, PageContentType.SCANNED)
        self.assertTrue(report.ocr_required)

    def test_incomplete_text_plus_image_is_mixed(self) -> None:
        report = classify_page(
            page_number=1,
            native_text="Catalyst loading is 5 wt percent for this experiment",
            image_count=1,
            image_coverage_ratio=0.40,
            thresholds=self.thresholds,
        )
        self.assertEqual(report.content_type, PageContentType.MIXED)
        self.assertTrue(report.ocr_required)


class AdaptiveParserTests(unittest.TestCase):
    def test_scanned_page_requires_an_ocr_provider(self) -> None:
        pdf_path = temporary_pdf_path("test_scan_requires_ocr.pdf")
        try:
            create_image_only_pdf(pdf_path)
            with self.assertRaises(OcrUnavailableError):
                AdaptivePdfParser(config=ParserConfig(extract_tables=False)).parse(pdf_path)
        finally:
            pdf_path.unlink(missing_ok=True)

    def test_scanned_page_emits_traceable_ocr_blocks(self) -> None:
        engine = FakeOcrEngine()
        pdf_path = temporary_pdf_path("test_scan_with_ocr.pdf")
        try:
            create_image_only_pdf(pdf_path)
            document = AdaptivePdfParser(
                ocr_engine=engine,
                config=ParserConfig(extract_tables=False, render_dpi=200),
            ).parse(pdf_path, paper_id="scan-paper")
        finally:
            pdf_path.unlink(missing_ok=True)

        self.assertEqual(engine.call_count, 1)
        self.assertEqual(document.pages[0].content_type, PageContentType.SCANNED)
        self.assertTrue(document.pages[0].ocr_applied)
        self.assertEqual(len(document.blocks), 1)
        block = document.blocks[0]
        self.assertEqual(block.source_type, SourceType.OCR_TEXT)
        self.assertEqual(block.parser, "fake_ocr")
        self.assertEqual(block.ocr_confidence, 0.97)
        self.assertIsNotNone(block.bbox)


if __name__ == "__main__":
    unittest.main()
