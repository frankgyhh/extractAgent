"""Thread-safe document context catalog for page and table expansion."""

from __future__ import annotations

from dataclasses import dataclass
from threading import RLock

from chemextract.core.errors import IndexVersionMismatchError, RetrievalError
from chemextract.schemas import (
    ContextBundle,
    ContextKind,
    DocumentChunk,
    PageContextRequest,
    SourceType,
    TableContextRequest,
)

_SOURCE_ORDER = {
    SourceType.TEXT: 0,
    SourceType.TABLE_LIKE_TEXT: 1,
    SourceType.TABLE: 2,
    SourceType.OCR_TEXT: 3,
}


@dataclass(frozen=True, slots=True)
class _PaperContextIndex:
    version: str
    chunks: tuple[DocumentChunk, ...]


def _sequence(chunk: DocumentChunk) -> int:
    value = chunk.metadata.get("sequence")
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _document_order(chunk: DocumentChunk) -> tuple[int, int, str, int, str]:
    return (
        min(chunk.pages),
        _SOURCE_ORDER[chunk.source_type],
        chunk.table_id or "",
        _sequence(chunk),
        chunk.chunk_id,
    )


class ChunkContextCatalog:
    """Store immutable paper snapshots for controlled context expansion."""

    def __init__(self) -> None:
        self._indexes: dict[str, _PaperContextIndex] = {}
        self._lock = RLock()

    def replace_paper(
        self,
        *,
        paper_id: str,
        chunks: list[DocumentChunk],
        index_version: str,
    ) -> None:
        """Atomically replace all context chunks for one paper version."""

        if not paper_id.strip():
            raise RetrievalError("paper_id cannot be empty")
        if not index_version.strip():
            raise RetrievalError("index_version cannot be empty")
        if not chunks:
            raise RetrievalError("Cannot build context for a paper without chunks")
        if any(chunk.paper_id != paper_id for chunk in chunks):
            raise RetrievalError("Every context chunk must belong to the indexed paper")
        chunk_ids = [chunk.chunk_id for chunk in chunks]
        if len(chunk_ids) != len(set(chunk_ids)):
            raise RetrievalError("Context chunk IDs must be unique within a paper")

        stored = tuple(chunk.model_copy(deep=True) for chunk in sorted(chunks, key=_document_order))
        with self._lock:
            self._indexes[paper_id] = _PaperContextIndex(
                version=index_version,
                chunks=stored,
            )

    def get_page_context(self, request: PageContextRequest) -> ContextBundle:
        """Return chunks in document order for a page-centered window."""

        index = self._get_index(request.paper_id, request.index_version)
        requested_pages = list(
            range(max(1, request.page - request.radius), request.page + request.radius + 1)
        )
        page_set = set(requested_pages)
        allowed_sources = set(request.source_types)
        matches = [
            chunk
            for chunk in index.chunks
            if not page_set.isdisjoint(chunk.pages)
            and (not allowed_sources or chunk.source_type in allowed_sources)
        ]
        return self._bundle(
            paper_id=request.paper_id,
            index_version=index.version,
            kind=ContextKind.PAGE,
            matches=matches,
            maximum=request.max_chunks,
            requested_pages=requested_pages,
            page_center=request.page,
        )

    def get_table_context(self, request: TableContextRequest) -> ContextBundle:
        """Return all ordered chunks for one table, subject to an explicit limit."""

        index = self._get_index(request.paper_id, request.index_version)
        matches = [
            chunk
            for chunk in index.chunks
            if chunk.table_id == request.table_id
            and (
                request.row_start is None
                or _overlaps_requested_rows(chunk, request.row_start, request.row_end)
            )
        ]
        return self._bundle(
            paper_id=request.paper_id,
            index_version=index.version,
            kind=ContextKind.TABLE,
            matches=matches,
            maximum=request.max_chunks,
            table_id=request.table_id,
        )

    def delete_paper(self, paper_id: str) -> bool:
        with self._lock:
            return self._indexes.pop(paper_id, None) is not None

    def has_paper(self, paper_id: str) -> bool:
        with self._lock:
            return paper_id in self._indexes

    def get_index_version(self, paper_id: str) -> str | None:
        with self._lock:
            index = self._indexes.get(paper_id)
            return index.version if index is not None else None

    def _get_index(
        self,
        paper_id: str,
        requested_version: str | None,
    ) -> _PaperContextIndex:
        with self._lock:
            index = self._indexes.get(paper_id)
        if index is None:
            raise RetrievalError(f"No context index exists for paper '{paper_id}'")
        if requested_version is not None and requested_version != index.version:
            raise IndexVersionMismatchError(
                f"Requested index version '{requested_version}' does not match "
                f"'{index.version}' for paper '{paper_id}'"
            )
        return index

    @staticmethod
    def _bundle(
        *,
        paper_id: str,
        index_version: str,
        kind: ContextKind,
        matches: list[DocumentChunk],
        maximum: int,
        requested_pages: list[int] | None = None,
        table_id: str | None = None,
        page_center: int | None = None,
    ) -> ContextBundle:
        if page_center is None:
            selected = matches[:maximum]
        else:
            prioritized = sorted(
                matches,
                key=lambda chunk: (
                    min(abs(page - page_center) for page in chunk.pages),
                    _document_order(chunk),
                ),
            )
            selected = sorted(prioritized[:maximum], key=_document_order)
        return ContextBundle(
            paper_id=paper_id,
            index_version=index_version,
            kind=kind,
            chunks=[chunk.model_copy(deep=True) for chunk in selected],
            requested_pages=requested_pages or [],
            table_id=table_id,
            total_chunks=len(matches),
            truncated=len(matches) > len(selected),
        )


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
