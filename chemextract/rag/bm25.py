"""Thread-safe, paper-scoped Okapi BM25 evidence retrieval."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from threading import RLock

from chemextract.core.errors import IndexVersionMismatchError, RetrievalError
from chemextract.rag.tokenization import tokenize_chemical_text
from chemextract.schemas import (
    DocumentChunk,
    RetrievalHit,
    RetrievalRequest,
    RetrieverType,
)


@dataclass(frozen=True, slots=True)
class _PaperIndex:
    version: str
    chunks: tuple[DocumentChunk, ...]
    term_frequencies: tuple[Counter[str], ...]
    document_frequencies: Counter[str]
    document_lengths: tuple[int, ...]
    average_document_length: float


class BM25Index:
    """In-memory sparse index replaced atomically at paper granularity."""

    def __init__(self, *, k1: float = 1.5, b: float = 0.75) -> None:
        if k1 <= 0:
            raise ValueError("k1 must be positive")
        if not 0 <= b <= 1:
            raise ValueError("b must be between 0 and 1")
        self._k1 = k1
        self._b = b
        self._indexes: dict[str, _PaperIndex] = {}
        self._lock = RLock()

    def replace_paper(
        self,
        *,
        paper_id: str,
        chunks: list[DocumentChunk],
        index_version: str,
    ) -> None:
        """Build then atomically replace one paper's complete sparse index."""

        if not paper_id.strip():
            raise RetrievalError("paper_id cannot be empty")
        if not index_version.strip():
            raise RetrievalError("index_version cannot be empty")
        if not chunks:
            raise RetrievalError("Cannot index a paper without chunks")
        if any(chunk.paper_id != paper_id for chunk in chunks):
            raise RetrievalError("Every chunk must belong to the indexed paper")

        chunk_ids = [chunk.chunk_id for chunk in chunks]
        if len(chunk_ids) != len(set(chunk_ids)):
            raise RetrievalError("Chunk IDs must be unique within a paper index")

        stored_chunks = tuple(chunk.model_copy(deep=True) for chunk in chunks)
        frequencies = tuple(
            Counter(tokenize_chemical_text(chunk.content)) for chunk in stored_chunks
        )
        document_frequencies: Counter[str] = Counter()
        for frequency in frequencies:
            document_frequencies.update(frequency.keys())
        lengths = tuple(sum(frequency.values()) for frequency in frequencies)
        average_length = sum(lengths) / len(lengths)
        new_index = _PaperIndex(
            version=index_version,
            chunks=stored_chunks,
            term_frequencies=frequencies,
            document_frequencies=document_frequencies,
            document_lengths=lengths,
            average_document_length=average_length,
        )
        with self._lock:
            self._indexes[paper_id] = new_index

    def search(self, request: RetrievalRequest) -> list[RetrievalHit]:
        """Search one immutable paper snapshot with optional metadata filters."""

        with self._lock:
            index = self._indexes.get(request.paper_id)
        if index is None:
            raise RetrievalError(f"No BM25 index exists for paper '{request.paper_id}'")
        if request.index_version is not None and request.index_version != index.version:
            raise IndexVersionMismatchError(
                f"Requested index version '{request.index_version}' does not match "
                f"'{index.version}' for paper '{request.paper_id}'"
            )

        query_terms = Counter(tokenize_chemical_text(request.query))
        if not query_terms:
            return []

        allowed_pages = set(request.pages)
        allowed_sources = set(request.source_types)
        scored: list[tuple[float, DocumentChunk]] = []
        for chunk, frequency, document_length in zip(
            index.chunks,
            index.term_frequencies,
            index.document_lengths,
            strict=True,
        ):
            if allowed_pages and allowed_pages.isdisjoint(chunk.pages):
                continue
            if allowed_sources and chunk.source_type not in allowed_sources:
                continue
            if request.table_id is not None and chunk.table_id != request.table_id:
                continue
            if request.row_start is not None and not _overlaps_requested_rows(
                chunk,
                request.row_start,
                request.row_end,
            ):
                continue
            score = self._score_document(
                query_terms=query_terms,
                term_frequency=frequency,
                document_length=document_length,
                index=index,
            )
            if score > 0:
                scored.append((score, chunk))

        scored.sort(key=lambda item: (-item[0], item[1].chunk_id))
        return [
            RetrievalHit(
                chunk=chunk.model_copy(deep=True),
                score=score,
                rank=rank,
                retriever=RetrieverType.BM25,
                component_scores={"bm25": score},
            )
            for rank, (score, chunk) in enumerate(scored[: request.top_k], start=1)
        ]

    def delete_paper(self, paper_id: str) -> bool:
        """Delete one paper index and report whether it existed."""

        with self._lock:
            return self._indexes.pop(paper_id, None) is not None

    def has_paper(self, paper_id: str) -> bool:
        with self._lock:
            return paper_id in self._indexes

    def get_index_version(self, paper_id: str) -> str | None:
        with self._lock:
            index = self._indexes.get(paper_id)
            return index.version if index is not None else None

    def _score_document(
        self,
        *,
        query_terms: Counter[str],
        term_frequency: Counter[str],
        document_length: int,
        index: _PaperIndex,
    ) -> float:
        score = 0.0
        document_count = len(index.chunks)
        average_length = index.average_document_length or 1.0
        length_normalization = 1 - self._b + self._b * document_length / average_length
        for term, query_frequency in query_terms.items():
            frequency = term_frequency.get(term, 0)
            if frequency == 0:
                continue
            document_frequency = index.document_frequencies[term]
            inverse_document_frequency = math.log(
                1 + (document_count - document_frequency + 0.5) / (document_frequency + 0.5)
            )
            numerator = frequency * (self._k1 + 1)
            denominator = frequency + self._k1 * length_normalization
            score += query_frequency * inverse_document_frequency * numerator / denominator
        return score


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
