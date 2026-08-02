"""Opt-in integration test that downloads and runs real PaddleOCR models."""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from chemextract.document import AdaptivePdfParser, ParserConfig
from chemextract.document.ocr import PaddleOcrEngine
from chemextract.schemas import SourceType


def create_readable_scan(path: Path) -> None:
    image = Image.new("RGB", (1200, 1600), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("arial.ttf", 48)
    except OSError:
        font = ImageFont.load_default(size=48)
    draw.text((100, 160), "Catalyst: Ru/C", fill="black", font=font)
    draw.text((100, 250), "Reaction temperature: 453 K", fill="black", font=font)
    draw.text((100, 340), "Conversion: 87 percent", fill="black", font=font)
    image.save(path, "PDF", resolution=150.0)


@unittest.skipUnless(
    os.getenv("CHEMEXTRACT_RUN_OCR_INTEGRATION") == "1",
    "set CHEMEXTRACT_RUN_OCR_INTEGRATION=1 to run model inference",
)
class PaddleOcrIntegrationTests(unittest.TestCase):
    def test_image_only_pdf_is_recognized(self) -> None:
        root = Path("tmp/pdfs")
        root.mkdir(parents=True, exist_ok=True)
        pdf_path = root / "paddle_ocr_integration.pdf"
        try:
            create_readable_scan(pdf_path)
            parser = AdaptivePdfParser(
                ocr_engine=PaddleOcrEngine(minimum_confidence=0.30),
                config=ParserConfig(extract_tables=False, render_dpi=200),
            )
            document = parser.parse(pdf_path, paper_id="ocr-integration")
        finally:
            pdf_path.unlink(missing_ok=True)

        ocr_blocks = [
            block for block in document.blocks if block.source_type == SourceType.OCR_TEXT
        ]
        recognized_text = " ".join(block.text for block in ocr_blocks).lower()
        self.assertTrue(document.pages[0].ocr_applied)
        self.assertTrue(ocr_blocks)
        self.assertIn("453", recognized_text)


if __name__ == "__main__":
    unittest.main()
