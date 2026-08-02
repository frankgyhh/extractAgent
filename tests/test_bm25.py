"""Tests for paper-scoped chemical BM25 retrieval."""

from __future__ import annotations

import unittest

from pydantic import ValidationError

from chemextract.core.errors import IndexVersionMismatchError, RetrievalError
from chemextract.rag import BM25Index, tokenize_chemical_text
from chemextract.schemas import DocumentChunk, RetrievalRequest, SourceType


def make_chunk(
    chunk_id: str,
    content: str,
    *,
    paper_id: str = "paper-1",
    page: int = 1,
    source_type: SourceType = SourceType.TEXT,
) -> DocumentChunk:
    return DocumentChunk(
        chunk_id=chunk_id,
        paper_id=paper_id,
        pages=[page],
        source_type=source_type,
        content=content,
        block_ids=[f"block-{chunk_id}"],
    )


class ChemicalTokenizerTests(unittest.TestCase):
    def test_formulas_unicode_units_and_numeric_pairs_are_preserved(self) -> None:
        tokens = tokenize_chemical_text(
            "Ru/C converted Mg₃(PO₄)₂ at 453 K, 5 wt.% and 120 min⁻¹ over 40 m²/g."
        )

        self.assertIn("ru/c", tokens)
        self.assertIn("mg3(po4)2", tokens)
        self.assertIn("wt.%", tokens)
        self.assertIn("min-1", tokens)
        self.assertIn("m2/g", tokens)
        self.assertIn("453_k", tokens)
        self.assertIn("5_wt.%", tokens)


class BM25IndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.index = BM25Index()
        self.chunks = [
            make_chunk(
                "c1",
                "Ru/C catalyst produced ethanol conversion of 87% at 453 K.",
                page=2,
            ),
            make_chunk(
                "c2",
                "Pd/C was characterized by XRD and nitrogen adsorption.",
                page=4,
            ),
            make_chunk(
                "c3",
                "Catalyst | Temperature / K | Acetaldehyde selectivity / %",
                page=7,
                source_type=SourceType.TABLE,
            ),
        ]
        self.index.replace_paper(paper_id="paper-1", chunks=self.chunks, index_version="sha256:v1")

    def test_exact_chemical_query_ranks_relevant_chunk_first(self) -> None:
        hits = self.index.search(
            RetrievalRequest(paper_id="paper-1", query="Ru/C ethanol 453 K", top_k=3)
        )

        self.assertEqual(hits[0].chunk.chunk_id, "c1")
        self.assertEqual(hits[0].rank, 1)
        self.assertEqual(hits[0].component_scores["bm25"], hits[0].score)

    def test_paper_and_metadata_filters_are_enforced(self) -> None:
        self.index.replace_paper(
            paper_id="paper-2",
            chunks=[make_chunk("other", "Ru/C ethanol 453 K", paper_id="paper-2")],
            index_version="sha256:v2",
        )
        hits = self.index.search(
            RetrievalRequest(
                paper_id="paper-1",
                query="catalyst temperature",
                pages=[7],
                source_types=[SourceType.TABLE],
            )
        )

        self.assertEqual([hit.chunk.chunk_id for hit in hits], ["c3"])
        self.assertTrue(all(hit.chunk.paper_id == "paper-1" for hit in hits))

    def test_replacement_is_atomic_and_version_is_checked(self) -> None:
        self.index.replace_paper(
            paper_id="paper-1",
            chunks=[make_chunk("replacement", "Nickel catalyst at 700 K")],
            index_version="sha256:new",
        )

        old_hits = self.index.search(RetrievalRequest(paper_id="paper-1", query="Ru/C"))
        self.assertEqual(old_hits, [])
        with self.assertRaises(IndexVersionMismatchError):
            self.index.search(
                RetrievalRequest(
                    paper_id="paper-1",
                    query="nickel",
                    index_version="sha256:v1",
                )
            )

    def test_invalid_indexes_and_requests_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            BM25Index(k1=0)
        with self.assertRaises(ValueError):
            BM25Index(b=1.1)
        with self.assertRaises(RetrievalError):
            self.index.replace_paper(paper_id="paper-1", chunks=[], index_version="v2")
        with self.assertRaises(RetrievalError):
            self.index.replace_paper(
                paper_id="paper-1",
                chunks=[make_chunk("foreign", "content", paper_id="paper-2")],
                index_version="v2",
            )
        with self.assertRaises(RetrievalError):
            self.index.replace_paper(
                paper_id="paper-1",
                chunks=[self.chunks[0], self.chunks[0]],
                index_version="v2",
            )
        with self.assertRaises(ValidationError):
            RetrievalRequest(paper_id="paper-1", query="test", pages=[1, 1])
        with self.assertRaises(ValidationError):
            RetrievalRequest(
                paper_id="paper-1",
                query="test",
                source_types=[SourceType.TEXT, SourceType.TEXT],
            )

    def test_empty_lexical_query_returns_no_hits(self) -> None:
        hits = self.index.search(RetrievalRequest(paper_id="paper-1", query="..."))
        self.assertEqual(hits, [])

    def test_delete_and_missing_index_contract(self) -> None:
        self.assertTrue(self.index.has_paper("paper-1"))
        self.assertEqual(self.index.get_index_version("paper-1"), "sha256:v1")
        self.assertTrue(self.index.delete_paper("paper-1"))
        self.assertFalse(self.index.delete_paper("paper-1"))
        with self.assertRaises(RetrievalError):
            self.index.search(RetrievalRequest(paper_id="paper-1", query="ethanol"))


if __name__ == "__main__":
    unittest.main()
