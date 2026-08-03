"""Tests for page and table context expansion."""

from __future__ import annotations

import unittest

from chemextract.core.errors import IndexVersionMismatchError, RetrievalError
from chemextract.rag import ChunkContextCatalog
from chemextract.schemas import (
    DocumentChunk,
    PageContextRequest,
    SourceType,
    TableContextRequest,
)


def make_chunk(
    chunk_id: str,
    *,
    paper_id: str = "paper-1",
    pages: list[int] | None = None,
    source_type: SourceType = SourceType.TEXT,
    table_id: str | None = None,
    sequence: int = 0,
) -> DocumentChunk:
    return DocumentChunk(
        chunk_id=chunk_id,
        paper_id=paper_id,
        pages=pages or [1],
        source_type=source_type,
        content=f"Content for {chunk_id}",
        table_id=table_id,
        block_ids=[f"block-{chunk_id}"],
        metadata={"sequence": sequence},
    )


class ChunkContextCatalogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = ChunkContextCatalog()
        self.chunks = [
            make_chunk("page-1", pages=[1]),
            make_chunk("page-2", pages=[2]),
            make_chunk(
                "table-part-2",
                pages=[3],
                source_type=SourceType.TABLE,
                table_id="table-1",
                sequence=1,
            ),
            make_chunk(
                "table-part-1",
                pages=[3],
                source_type=SourceType.TABLE,
                table_id="table-1",
                sequence=0,
            ),
            make_chunk("ocr-4", pages=[4], source_type=SourceType.OCR_TEXT),
            make_chunk("page-5", pages=[5]),
        ]
        self.catalog.replace_paper(
            paper_id="paper-1",
            chunks=self.chunks,
            index_version="sha256:v1",
        )

    def test_page_radius_returns_document_order(self) -> None:
        bundle = self.catalog.get_page_context(
            PageContextRequest(paper_id="paper-1", page=3, radius=1)
        )

        self.assertEqual(bundle.requested_pages, [2, 3, 4])
        self.assertEqual(
            [chunk.chunk_id for chunk in bundle.chunks],
            ["page-2", "table-part-1", "table-part-2", "ocr-4"],
        )
        self.assertFalse(bundle.truncated)

    def test_page_source_filter_and_limit_are_reported(self) -> None:
        bundle = self.catalog.get_page_context(
            PageContextRequest(
                paper_id="paper-1",
                page=3,
                radius=1,
                source_types=[SourceType.TABLE],
                max_chunks=1,
            )
        )

        self.assertEqual([chunk.chunk_id for chunk in bundle.chunks], ["table-part-1"])
        self.assertEqual(bundle.total_chunks, 2)
        self.assertTrue(bundle.truncated)

    def test_page_limit_prioritizes_the_center_before_adjacent_pages(self) -> None:
        bundle = self.catalog.get_page_context(
            PageContextRequest(paper_id="paper-1", page=3, radius=2, max_chunks=1)
        )

        self.assertEqual(bundle.chunks[0].pages, [3])
        self.assertTrue(bundle.truncated)

    def test_table_context_returns_every_table_part_in_sequence(self) -> None:
        bundle = self.catalog.get_table_context(
            TableContextRequest(paper_id="paper-1", table_id="table-1")
        )

        self.assertEqual(bundle.table_id, "table-1")
        self.assertEqual(
            [chunk.chunk_id for chunk in bundle.chunks],
            ["table-part-1", "table-part-2"],
        )
        self.assertEqual(bundle.total_chunks, 2)

    def test_paper_and_version_isolation_are_enforced(self) -> None:
        self.catalog.replace_paper(
            paper_id="paper-2",
            chunks=[make_chunk("foreign", paper_id="paper-2", pages=[3])],
            index_version="sha256:v2",
        )
        bundle = self.catalog.get_page_context(PageContextRequest(paper_id="paper-1", page=3))
        self.assertTrue(all(chunk.paper_id == "paper-1" for chunk in bundle.chunks))
        with self.assertRaises(IndexVersionMismatchError):
            self.catalog.get_page_context(
                PageContextRequest(
                    paper_id="paper-1",
                    page=3,
                    index_version="sha256:old",
                )
            )

    def test_returned_chunks_cannot_mutate_catalog_snapshot(self) -> None:
        first = self.catalog.get_page_context(PageContextRequest(paper_id="paper-1", page=1))
        first.chunks[0].content = "mutated outside catalog"
        second = self.catalog.get_page_context(PageContextRequest(paper_id="paper-1", page=1))

        self.assertEqual(second.chunks[0].content, "Content for page-1")

    def test_invalid_index_and_missing_paper_are_rejected(self) -> None:
        with self.assertRaises(RetrievalError):
            self.catalog.replace_paper(
                paper_id="paper-1",
                chunks=[make_chunk("foreign", paper_id="paper-2")],
                index_version="v2",
            )
        with self.assertRaises(RetrievalError):
            self.catalog.replace_paper(
                paper_id="paper-1",
                chunks=[self.chunks[0], self.chunks[0]],
                index_version="v2",
            )
        with self.assertRaises(RetrievalError):
            self.catalog.get_page_context(PageContextRequest(paper_id="missing", page=1))

    def test_delete_and_replace_lifecycle(self) -> None:
        self.assertTrue(self.catalog.has_paper("paper-1"))
        self.assertEqual(self.catalog.get_index_version("paper-1"), "sha256:v1")
        self.assertTrue(self.catalog.delete_paper("paper-1"))
        self.assertFalse(self.catalog.delete_paper("paper-1"))
        self.assertFalse(self.catalog.has_paper("paper-1"))


if __name__ == "__main__":
    unittest.main()
