"""Adaptive native-PDF and OCR parsing components."""

from chemextract.document.ocr import LazyPaddlePageOcrProcessor, PdfPageOcrProcessor
from chemextract.document.parser import AdaptivePdfParser, ParserConfig

__all__ = [
    "AdaptivePdfParser",
    "LazyPaddlePageOcrProcessor",
    "ParserConfig",
    "PdfPageOcrProcessor",
]
