"""Command-line entry point for inspecting adaptive PDF parsing output."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from chemextract.document.ocr import PaddleOcrEngine
from chemextract.document.parser import AdaptivePdfParser, ParserConfig


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Parse a digital, scanned, or mixed PDF into traceable blocks."
    )
    parser.add_argument("pdf", type=Path, help="Path to one PDF file")
    parser.add_argument("--paper-id", default=None, help="Stable paper identifier")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON output path")
    parser.add_argument(
        "--ocr", action="store_true", help="Enable PaddleOCR for pages that need it"
    )
    parser.add_argument(
        "--no-camelot", action="store_true", help="Disable Camelot table enhancement"
    )
    parser.add_argument(
        "--allow-missing-ocr",
        action="store_true",
        help="Return warnings instead of failing when an OCR page has no provider",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    ocr_engine = PaddleOcrEngine() if args.ocr else None
    parser = AdaptivePdfParser(
        ocr_engine=ocr_engine,
        config=ParserConfig(
            strict_ocr=not args.allow_missing_ocr,
            use_camelot=not args.no_camelot,
        ),
    )
    document = parser.parse(args.pdf, paper_id=args.paper_id)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(document.model_dump_json(indent=2), encoding="utf-8")

    page_types = Counter(report.content_type.value for report in document.pages)
    block_types = Counter(block.source_type.value for block in document.blocks)
    print(f"paper_id: {document.paper_id}")
    print(f"pages: {document.page_count} {dict(page_types)}")
    print(f"blocks: {len(document.blocks)} {dict(block_types)}")
    print(f"warnings: {len(document.warnings)}")
    if args.output is not None:
        print(f"output: {args.output.resolve()}")


if __name__ == "__main__":
    main()
