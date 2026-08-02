"""Tests for validated Reciprocal Rank Fusion."""

from __future__ import annotations

import unittest

from chemextract.core.errors import RetrievalError
from chemextract.rag import HybridRetrievalConfig, HybridRetriever
from chemextract.schemas import (
    DocumentChunk,
    RetrievalHit,
    RetrievalRequest,
    RetrieverType,
    SourceType,
)


def make_chunk(
    chunk_id: str,
    content: str | None = None,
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
        content=content or f"Content for {chunk_id}",
        block_ids=[f"block-{chunk_id}"],
    )


def make_hit(
    chunk: DocumentChunk,
    *,
    rank: int,
    score: float,
    retriever: RetrieverType,
) -> RetrievalHit:
    return RetrievalHit(
        chunk=chunk,
        rank=rank,
        score=score,
        retriever=retriever,
        component_scores={retriever.value: score},
    )


class RecordingRetriever:
    def __init__(self, hits: list[RetrievalHit]) -> None:
        self.hits = hits
        self.requests: list[RetrievalRequest] = []

    def search(self, request: RetrievalRequest) -> list[RetrievalHit]:
        self.requests.append(request)
        return self.hits


class HybridRetrievalConfigTests(unittest.TestCase):
    def test_invalid_parameters_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            HybridRetrievalConfig(rrf_k=0)
        with self.assertRaises(ValueError):
            HybridRetrievalConfig(sparse_candidate_k=51)
        with self.assertRaises(ValueError):
            HybridRetrievalConfig(dense_weight=0)


class HybridRetrieverTests(unittest.TestCase):
    def test_shared_result_is_boosted_and_de_duplicated(self) -> None:
        shared = make_chunk("shared")
        sparse = RecordingRetriever(
            [
                make_hit(
                    make_chunk("sparse-only"),
                    rank=1,
                    score=100.0,
                    retriever=RetrieverType.BM25,
                ),
                make_hit(shared, rank=2, score=2.0, retriever=RetrieverType.BM25),
            ]
        )
        dense = RecordingRetriever(
            [
                make_hit(shared, rank=1, score=0.8, retriever=RetrieverType.DENSE),
                make_hit(
                    make_chunk("dense-only"),
                    rank=2,
                    score=0.7,
                    retriever=RetrieverType.DENSE,
                ),
            ]
        )

        hits = HybridRetriever(sparse_retriever=sparse, dense_retriever=dense).search(
            RetrievalRequest(paper_id="paper-1", query="catalyst performance", top_k=3)
        )

        self.assertEqual(
            [hit.chunk.chunk_id for hit in hits], ["shared", "sparse-only", "dense-only"]
        )
        self.assertEqual(len({hit.chunk.chunk_id for hit in hits}), 3)
        self.assertEqual(hits[0].retriever, RetrieverType.HYBRID)
        self.assertIn("bm25_rrf", hits[0].component_scores)
        self.assertIn("dense_rrf", hits[0].component_scores)
        self.assertLess(hits[0].score, 1.0)

    def test_candidate_depth_is_expanded_but_final_top_k_is_preserved(self) -> None:
        sparse = RecordingRetriever([])
        dense = RecordingRetriever([])
        retriever = HybridRetriever(
            sparse_retriever=sparse,
            dense_retriever=dense,
            config=HybridRetrievalConfig(sparse_candidate_k=12, dense_candidate_k=16),
        )
        request = RetrievalRequest(
            paper_id="paper-1",
            query="ethanol",
            top_k=3,
            pages=[7],
            source_types=[SourceType.TABLE],
            index_version="v1",
        )

        self.assertEqual(retriever.search(request), [])
        self.assertEqual(sparse.requests[0].top_k, 12)
        self.assertEqual(dense.requests[0].top_k, 16)
        self.assertEqual(sparse.requests[0].pages, [7])
        self.assertEqual(dense.requests[0].index_version, "v1")

    def test_raw_scores_are_not_compared_across_retrievers(self) -> None:
        sparse = RecordingRetriever(
            [
                make_hit(
                    make_chunk("sparse-first"),
                    rank=1,
                    score=1_000.0,
                    retriever=RetrieverType.BM25,
                )
            ]
        )
        dense = RecordingRetriever(
            [
                make_hit(
                    make_chunk("dense-first"),
                    rank=1,
                    score=0.01,
                    retriever=RetrieverType.DENSE,
                )
            ]
        )

        hits = HybridRetriever(sparse_retriever=sparse, dense_retriever=dense).search(
            RetrievalRequest(paper_id="paper-1", query="query", top_k=2)
        )

        self.assertAlmostEqual(hits[0].score, hits[1].score)
        self.assertEqual(
            [hit.chunk.chunk_id for hit in hits],
            ["dense-first", "sparse-first"],
        )

    def test_cross_paper_duplicate_and_invalid_rank_results_are_rejected(self) -> None:
        valid_dense = RecordingRetriever([])
        invalid_sets = [
            [
                make_hit(
                    make_chunk("foreign", paper_id="paper-2"),
                    rank=1,
                    score=1.0,
                    retriever=RetrieverType.BM25,
                )
            ],
            [
                make_hit(
                    make_chunk("duplicate"),
                    rank=1,
                    score=1.0,
                    retriever=RetrieverType.BM25,
                ),
                make_hit(
                    make_chunk("duplicate"),
                    rank=2,
                    score=0.5,
                    retriever=RetrieverType.BM25,
                ),
            ],
            [
                make_hit(
                    make_chunk("bad-rank"),
                    rank=2,
                    score=1.0,
                    retriever=RetrieverType.BM25,
                )
            ],
        ]
        request = RetrievalRequest(paper_id="paper-1", query="query")
        for invalid_hits in invalid_sets:
            with (
                self.subTest(invalid_hits=invalid_hits),
                self.assertRaises(RetrievalError),
            ):
                HybridRetriever(
                    sparse_retriever=RecordingRetriever(invalid_hits),
                    dense_retriever=valid_dense,
                ).search(request)

    def test_same_chunk_id_with_different_content_is_rejected(self) -> None:
        sparse = RecordingRetriever(
            [
                make_hit(
                    make_chunk("same", "sparse content"),
                    rank=1,
                    score=1.0,
                    retriever=RetrieverType.BM25,
                )
            ]
        )
        dense = RecordingRetriever(
            [
                make_hit(
                    make_chunk("same", "stale dense content"),
                    rank=1,
                    score=0.9,
                    retriever=RetrieverType.DENSE,
                )
            ]
        )

        with self.assertRaises(RetrievalError):
            HybridRetriever(sparse_retriever=sparse, dense_retriever=dense).search(
                RetrievalRequest(paper_id="paper-1", query="query")
            )


if __name__ == "__main__":
    unittest.main()
