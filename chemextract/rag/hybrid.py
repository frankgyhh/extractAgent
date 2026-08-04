"""Rank-based fusion for BM25 and dense evidence retrieval."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from chemextract.core.errors import RetrievalError
from chemextract.schemas import (
    DocumentChunk,
    RetrievalHit,
    RetrievalRequest,
    RetrieverType,
)


class EvidenceRetriever(Protocol):
    """Common search boundary implemented by BM25 and Chroma indexes."""

    def search(self, request: RetrievalRequest) -> list[RetrievalHit]:
        """Return ranked, paper-scoped evidence candidates."""
        ...


@dataclass(frozen=True, slots=True)
class HybridRetrievalConfig:
    """Candidate depth and weighted Reciprocal Rank Fusion parameters."""

    rrf_k: int = 60
    sparse_candidate_k: int = 20
    dense_candidate_k: int = 20
    sparse_weight: float = 1.0
    dense_weight: float = 1.0

    def __post_init__(self) -> None:
        if self.rrf_k < 1:
            raise ValueError("rrf_k must be positive")
        if not 1 <= self.sparse_candidate_k <= 50:
            raise ValueError("sparse_candidate_k must be between 1 and 50")
        if not 1 <= self.dense_candidate_k <= 50:
            raise ValueError("dense_candidate_k must be between 1 and 50")
        if self.sparse_weight <= 0 or self.dense_weight <= 0:
            raise ValueError("retrieval weights must be positive")


@dataclass(slots=True)
class _FusedCandidate:
    chunk: DocumentChunk
    score: float = 0.0
    component_scores: dict[str, float] = field(default_factory=dict)
    matched_retrievers: set[RetrieverType] = field(default_factory=set)


class HybridRetriever:
    """Fuse sparse and dense ranks without comparing their raw score scales."""

    def __init__(
        self,
        *,
        sparse_retriever: EvidenceRetriever,
        dense_retriever: EvidenceRetriever,
        config: HybridRetrievalConfig | None = None,
    ) -> None:
        self._sparse_retriever = sparse_retriever
        self._dense_retriever = dense_retriever
        self._config = config or HybridRetrievalConfig()

    def search(self, request: RetrievalRequest) -> list[RetrievalHit]:
        """Retrieve both paths, validate boundaries, de-duplicate, and fuse ranks."""

        sparse_request = request.model_copy(
            update={"top_k": max(request.top_k, self._config.sparse_candidate_k)}
        )
        dense_request = request.model_copy(
            update={"top_k": max(request.top_k, self._config.dense_candidate_k)}
        )
        sparse_hits = self._sparse_retriever.search(sparse_request)
        dense_hits = self._dense_retriever.search(dense_request)
        self._validate_hits(sparse_hits, sparse_request, RetrieverType.BM25)
        self._validate_hits(dense_hits, dense_request, RetrieverType.DENSE)

        fused: dict[str, _FusedCandidate] = {}
        self._merge_hits(
            target=fused,
            hits=sparse_hits,
            retriever=RetrieverType.BM25,
            weight=self._config.sparse_weight,
        )
        self._merge_hits(
            target=fused,
            hits=dense_hits,
            retriever=RetrieverType.DENSE,
            weight=self._config.dense_weight,
        )
        ordered = sorted(
            fused.values(),
            key=lambda candidate: (
                -candidate.score,
                -len(candidate.matched_retrievers),
                candidate.chunk.chunk_id,
            ),
        )
        return [
            RetrievalHit(
                chunk=candidate.chunk.model_copy(deep=True),
                score=candidate.score,
                rank=rank,
                retriever=RetrieverType.HYBRID,
                component_scores=dict(candidate.component_scores),
            )
            for rank, candidate in enumerate(ordered[: request.top_k], start=1)
        ]

    def _merge_hits(
        self,
        *,
        target: dict[str, _FusedCandidate],
        hits: list[RetrievalHit],
        retriever: RetrieverType,
        weight: float,
    ) -> None:
        raw_score_key = retriever.value
        rrf_score_key = f"{retriever.value}_rrf"
        for hit in hits:
            candidate = target.get(hit.chunk.chunk_id)
            if candidate is None:
                candidate = _FusedCandidate(chunk=hit.chunk.model_copy(deep=True))
                target[hit.chunk.chunk_id] = candidate
            elif candidate.chunk != hit.chunk:
                raise RetrievalError(
                    f"Chunk '{hit.chunk.chunk_id}' differs between retrieval indexes"
                )
            contribution = weight / (self._config.rrf_k + hit.rank)
            candidate.score += contribution
            candidate.component_scores[raw_score_key] = hit.score
            candidate.component_scores[rrf_score_key] = contribution
            candidate.matched_retrievers.add(retriever)

    @staticmethod
    def _validate_hits(
        hits: list[RetrievalHit],
        request: RetrievalRequest,
        expected_retriever: RetrieverType,
    ) -> None:
        expected_ranks = list(range(1, len(hits) + 1))
        if [hit.rank for hit in hits] != expected_ranks:
            raise RetrievalError(f"{expected_retriever.value} returned invalid result ranks")
        chunk_ids = [hit.chunk.chunk_id for hit in hits]
        if len(chunk_ids) != len(set(chunk_ids)):
            raise RetrievalError(f"{expected_retriever.value} returned duplicate chunk IDs")
        if len(hits) > request.top_k:
            raise RetrievalError(f"{expected_retriever.value} exceeded the requested result limit")
        allowed_pages = set(request.pages)
        allowed_sources = set(request.source_types)
        for hit in hits:
            if hit.retriever != expected_retriever:
                raise RetrievalError(
                    f"Expected {expected_retriever.value} hit, received {hit.retriever.value}"
                )
            if hit.chunk.paper_id != request.paper_id:
                raise RetrievalError(
                    f"{expected_retriever.value} returned evidence from another paper"
                )
            if allowed_pages and allowed_pages.isdisjoint(hit.chunk.pages):
                raise RetrievalError(f"{expected_retriever.value} ignored the page filter")
            if allowed_sources and hit.chunk.source_type not in allowed_sources:
                raise RetrievalError(f"{expected_retriever.value} ignored the source filter")
            if request.table_id is not None and hit.chunk.table_id != request.table_id:
                raise RetrievalError(f"{expected_retriever.value} ignored the table filter")
            if request.row_start is not None and not _overlaps_requested_rows(
                hit.chunk,
                request.row_start,
                request.row_end,
            ):
                raise RetrievalError(f"{expected_retriever.value} ignored the row filter")


def _overlaps_requested_rows(
    chunk: DocumentChunk,
    row_start: int,
    row_end: int | None,
) -> bool:
    chunk_start = chunk.metadata.get("row_start")
    chunk_end = chunk.metadata.get("row_end")
    if not isinstance(chunk_start, int) or not isinstance(chunk_end, int):
        return False
    requested_end = row_end if row_end is not None else row_start
    return not (chunk_end < row_start or chunk_start > requested_end)
