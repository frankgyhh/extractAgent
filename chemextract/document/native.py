"""Native PDF text and table extraction using pdfplumber."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from typing import Any

from chemextract.schemas import BoundingBox, DocumentBlock, SourceType


def stable_block_id(
    paper_id: str,
    page: int,
    source_type: SourceType,
    ordinal: int,
    text: str,
) -> str:
    """Create a deterministic provenance identifier for one parsed block."""

    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]
    return f"{paper_id}:p{page:04d}:{source_type.value}:{ordinal:04d}:{digest}"


def extract_native_text_block(page: Any, paper_id: str, page_number: int) -> DocumentBlock | None:
    """Extract the native text layer as one page-level evidence block."""

    text = (page.extract_text(x_tolerance=2, y_tolerance=3) or "").strip()
    if not text:
        return None
    return DocumentBlock(
        block_id=stable_block_id(paper_id, page_number, SourceType.TEXT, 1, text),
        paper_id=paper_id,
        page=page_number,
        source_type=SourceType.TEXT,
        text=text,
        parser="pdfplumber",
        bbox=BoundingBox(x0=0, top=0, x1=float(page.width), bottom=float(page.height)),
    )


def _clean_row(row: Iterable[object | None]) -> list[str]:
    return [" ".join(str(cell or "").split()) for cell in row]


def extract_native_table_blocks(page: Any, paper_id: str, page_number: int) -> list[DocumentBlock]:
    """Extract table rows as separate, traceable evidence blocks."""

    blocks: list[DocumentBlock] = []
    try:
        tables = page.find_tables()
    except Exception:
        return blocks

    ordinal = 0
    for table_number, table in enumerate(tables, start=1):
        table_id = f"{paper_id}:p{page_number:04d}:table:{table_number:03d}"
        bbox = BoundingBox(
            x0=float(table.bbox[0]),
            top=float(table.bbox[1]),
            x1=float(table.bbox[2]),
            bottom=float(table.bbox[3]),
        )
        for row_number, row in enumerate(table.extract(), start=0):
            cells = _clean_row(row)
            if not any(cells):
                continue
            text = " | ".join(cells)
            ordinal += 1
            blocks.append(
                DocumentBlock(
                    block_id=stable_block_id(
                        paper_id,
                        page_number,
                        SourceType.TABLE,
                        ordinal,
                        text,
                    ),
                    paper_id=paper_id,
                    page=page_number,
                    source_type=SourceType.TABLE,
                    text=text,
                    parser="pdfplumber",
                    table_id=table_id,
                    row_index=row_number,
                    bbox=bbox,
                )
            )
    return blocks


def image_coverage(page: Any) -> tuple[int, float]:
    """Return image count and an approximate page-area coverage ratio."""

    page_area = max(float(page.width) * float(page.height), 1.0)
    covered_area = 0.0
    for image in page.images:
        width = max(float(image.get("x1", 0)) - float(image.get("x0", 0)), 0.0)
        height = max(float(image.get("bottom", 0)) - float(image.get("top", 0)), 0.0)
        covered_area += width * height
    return len(page.images), min(covered_area / page_area, 1.0)
