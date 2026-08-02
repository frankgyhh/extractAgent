"""Camelot enhancement for tables that pdfplumber cannot recover."""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any

from chemextract.document.native import stable_block_id
from chemextract.schemas import DocumentBlock, SourceType


def extract_camelot_table_blocks(
    pdf_path: Path,
    paper_id: str,
    pages: list[int],
    *,
    flavors: tuple[str, ...] = ("lattice", "stream"),
) -> tuple[list[DocumentBlock], list[str]]:
    """Extract table rows with quality filtering and non-fatal parser errors."""

    if not pages:
        return [], []
    try:
        camelot: Any = importlib.import_module("camelot")
    except ImportError:
        return [], ["camelot_is_not_installed"]

    page_spec = ",".join(str(page) for page in pages)
    blocks: list[DocumentBlock] = []
    warnings: list[str] = []
    seen_tables: set[tuple[int, str]] = set()
    ordinal_by_page: dict[int, int] = {}

    for flavor in flavors:
        try:
            tables = camelot.read_pdf(
                str(pdf_path),
                pages=page_spec,
                flavor=flavor,
                suppress_stdout=True,
            )
        except Exception as exc:
            warnings.append(f"camelot_{flavor}_failed: {exc}")
            continue

        for table_number, table in enumerate(tables, start=1):
            page_number = int(table.page)
            report = table.parsing_report
            accuracy = float(report.get("accuracy", 0.0))
            whitespace = float(report.get("whitespace", 100.0))
            frame = table.df.fillna("").astype(str)
            rows = [[" ".join(cell.split()) for cell in row] for row in frame.values.tolist()]
            nonempty_rows = [row for row in rows if any(row)]
            column_count = max((len(row) for row in nonempty_rows), default=0)
            nonempty_cells = [cell for row in nonempty_rows for cell in row if cell]
            average_cell_length = (
                sum(len(cell) for cell in nonempty_cells) / len(nonempty_cells)
                if nonempty_cells
                else 0.0
            )
            table_text = "\n".join(" | ".join(row) for row in nonempty_rows)

            if len(nonempty_rows) < 2 or column_count < 2 or len(table_text) < 20:
                continue
            if accuracy < 60.0 or whitespace > 85.0:
                continue
            # A journal's two-column prose is a common Stream false positive.
            # Real two-column tables normally contain short labels or values.
            if column_count <= 2 and average_cell_length > 40.0:
                continue
            caption_row = next(
                (
                    index
                    for index, row in enumerate(nonempty_rows)
                    if re.search(r"\btable\s*\d+\b", " | ".join(row), re.IGNORECASE)
                ),
                None,
            )
            has_leading_caption = caption_row is not None and caption_row <= 2
            has_wide_numeric_shape = column_count >= 6 and average_cell_length <= 40.0
            if not has_leading_caption and not has_wide_numeric_shape:
                continue
            table_signature = (page_number, " ".join(table_text.lower().split()))
            if table_signature in seen_tables:
                continue
            seen_tables.add(table_signature)

            table_id = f"{paper_id}:p{page_number:04d}:camelot-{flavor}:{table_number:03d}"
            for row_number, row in enumerate(nonempty_rows):
                text = " | ".join(row)
                ordinal = ordinal_by_page.get(page_number, 0) + 1
                ordinal_by_page[page_number] = ordinal
                blocks.append(
                    DocumentBlock(
                        block_id=stable_block_id(
                            paper_id,
                            page_number,
                            SourceType.TABLE,
                            10_000 + ordinal,
                            text,
                        ),
                        paper_id=paper_id,
                        page=page_number,
                        source_type=SourceType.TABLE,
                        text=text,
                        parser=f"camelot_{flavor}",
                        table_id=table_id,
                        row_index=row_number,
                    )
                )
    return blocks, warnings
