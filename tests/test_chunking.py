"""Tests for source-aware RAG chunk construction."""

from __future__ import annotations

import unittest

from chemextract.rag import ChunkingConfig, DocumentChunker
from chemextract.schemas import BoundingBox, DocumentBlock, SourceType


def make_block(
    block_id: str,
    text: str,
    source_type: SourceType,
    *,
    paper_id: str = "paper-1",
    page: int = 1,
    table_id: str | None = None,
    row_index: int | None = None,
    top: float | None = None,
    confidence: float | None = None,
) -> DocumentBlock:
    bbox = None
    if top is not None:
        bbox = BoundingBox(x0=10, top=top, x1=500, bottom=top + 20)
    return DocumentBlock(
        block_id=block_id,
        paper_id=paper_id,
        page=page,
        source_type=source_type,
        text=text,
        parser="test-parser",
        table_id=table_id,
        row_index=row_index,
        bbox=bbox,
        ocr_confidence=confidence,
    )


class ChunkingConfigTests(unittest.TestCase):
    def test_invalid_overlap_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ChunkingConfig(text_max_characters=200, text_overlap_characters=200)


class DocumentChunkerTests(unittest.TestCase):
    def test_long_text_is_split_with_stable_ids(self) -> None:
        text = " ".join(f"reaction sentence {index}." for index in range(80))
        block = make_block("text-1", text, SourceType.TEXT)
        config = ChunkingConfig(text_max_characters=300, text_overlap_characters=50)
        chunker = DocumentChunker(config)

        first_run = chunker.chunk([block])
        second_run = chunker.chunk([block])

        self.assertGreater(len(first_run), 1)
        self.assertEqual(
            [chunk.chunk_id for chunk in first_run],
            [chunk.chunk_id for chunk in second_run],
        )
        self.assertTrue(all(chunk.pages == [1] for chunk in first_run))
        self.assertTrue(all(chunk.block_ids == ["text-1"] for chunk in first_run))

    def test_table_header_is_repeated_for_each_row_group(self) -> None:
        blocks = [
            make_block(
                "caption",
                "Table 1. Catalyst performance at 453 K",
                SourceType.TABLE,
                table_id="table-1",
                row_index=0,
            ),
            make_block(
                "header",
                "Catalyst | Temperature / K | Conversion / %",
                SourceType.TABLE,
                table_id="table-1",
                row_index=1,
            ),
            *[
                make_block(
                    f"row-{index}",
                    f"Ru/C-{index} | {450 + index} | {80 + index}",
                    SourceType.TABLE,
                    table_id="table-1",
                    row_index=index + 1,
                )
                for index in range(1, 6)
            ],
        ]
        chunks = DocumentChunker(ChunkingConfig(table_rows_per_chunk=2)).chunk(blocks)

        self.assertEqual(len(chunks), 3)
        self.assertTrue(all("Temperature / K" in chunk.content for chunk in chunks))
        self.assertTrue(all(chunk.block_ids[:2] == ["caption", "header"] for chunk in chunks))
        self.assertEqual(chunks[0].metadata["row_start"], 2)
        self.assertEqual(chunks[-1].metadata["row_end"], 6)

    def test_table_without_header_is_chunked_as_data_rows(self) -> None:
        blocks = [
            make_block(
                "row-1",
                "Ru/C | 453 | 87.2",
                SourceType.TABLE,
                table_id="table-no-header",
                row_index=1,
            ),
            make_block(
                "row-2",
                "Pd/C | 473 | 91.4",
                SourceType.TABLE,
                table_id="table-no-header",
                row_index=2,
            ),
        ]

        chunks = DocumentChunker().chunk(blocks)

        self.assertEqual(len(chunks), 2)
        self.assertIn("Ru/C | 453 | 87.2", chunks[0].content)
        self.assertEqual(chunks[0].metadata["parser"], "test-parser")
        self.assertEqual(chunks[0].metadata["header_block_ids"], "")
        self.assertEqual(chunks[0].metadata["row_start"], 1)
        self.assertEqual(chunks[0].metadata["row_end"], 1)

    def test_ocr_lines_follow_page_coordinates_and_keep_confidence(self) -> None:
        blocks = [
            make_block(
                "ocr-bottom",
                "Conversion 87 percent",
                SourceType.OCR_TEXT,
                top=200,
                confidence=0.90,
            ),
            make_block(
                "ocr-top",
                "Temperature 453 K",
                SourceType.OCR_TEXT,
                top=100,
                confidence=0.98,
            ),
        ]
        chunks = DocumentChunker().chunk(blocks)

        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].content.splitlines()[0], "Temperature 453 K")
        self.assertAlmostEqual(chunks[0].metadata["mean_ocr_confidence"], 0.94)

    def test_chunks_from_different_papers_never_mix(self) -> None:
        chunks = DocumentChunker().chunk(
            [
                make_block("p1", "Catalyst Ru/C", SourceType.TEXT, paper_id="paper-1"),
                make_block("p2", "Catalyst Pd/C", SourceType.TEXT, paper_id="paper-2"),
            ]
        )
        self.assertEqual({chunk.paper_id for chunk in chunks}, {"paper-1", "paper-2"})
        self.assertTrue(all(len(chunk.block_ids) == 1 for chunk in chunks))


if __name__ == "__main__":
    unittest.main()
