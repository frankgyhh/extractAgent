"""Stable contracts shared by sparse, dense, and hybrid retrieval."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.document import DocumentChunk
from chemextract.schemas.enums import SourceType


class RetrieverType(StrEnum):
    """Retrieval path responsible for a result or final fused ranking."""

    BM25 = "bm25"
    DENSE = "dense"
    HYBRID = "hybrid"


class ContextKind(StrEnum):
    """Document context expansion mode requested after evidence retrieval."""

    PAGE = "page"
    TABLE = "table"


class RetrievalRequest(StrictSchema):
    """Paper-scoped query with optional evidence metadata filters."""

    paper_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=50)
    pages: list[int] = Field(default_factory=list)
    source_types: list[SourceType] = Field(default_factory=list)
    table_id: str | None = Field(default=None, min_length=1)
    row_start: int | None = Field(default=None, ge=0)
    row_end: int | None = Field(default=None, ge=0)
    index_version: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def filters_are_valid(self) -> RetrievalRequest:
        if any(page < 1 for page in self.pages):
            raise ValueError("Page filters must be positive")
        if len(self.pages) != len(set(self.pages)):
            raise ValueError("Page filters must be unique")
        if len(self.source_types) != len(set(self.source_types)):
            raise ValueError("Source filters must be unique")
        if (self.row_start is None) != (self.row_end is None):
            raise ValueError("Row filters must be provided together")
        if self.row_start is not None and self.row_end is not None:
            if self.table_id is None:
                raise ValueError("Row filters require table_id")
            if self.row_start > self.row_end:
                raise ValueError("row_start cannot exceed row_end")
        return self


class RetrievalHit(StrictSchema):
    """Ranked evidence candidate returned by any retriever."""

    chunk: DocumentChunk
    score: float = Field(ge=0)
    rank: int = Field(ge=1)
    retriever: RetrieverType
    component_scores: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def component_scores_are_non_negative(self) -> RetrievalHit:
        if any(score < 0 for score in self.component_scores.values()):
            raise ValueError("Component scores must be non-negative")
        return self


class PageContextRequest(StrictSchema):
    """Request chunks intersecting a page and an optional adjacent-page window."""

    paper_id: str = Field(min_length=1)
    page: int = Field(ge=1)
    radius: int = Field(default=0, ge=0, le=3)
    max_chunks: int = Field(default=20, ge=1, le=50)
    source_types: list[SourceType] = Field(default_factory=list)
    index_version: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def sources_are_unique(self) -> PageContextRequest:
        if len(self.source_types) != len(set(self.source_types)):
            raise ValueError("Source filters must be unique")
        return self


class TableContextRequest(StrictSchema):
    """Request every indexed chunk belonging to one table."""

    paper_id: str = Field(min_length=1)
    table_id: str = Field(min_length=1)
    row_start: int | None = Field(default=None, ge=0)
    row_end: int | None = Field(default=None, ge=0)
    max_chunks: int = Field(default=50, ge=1, le=50)
    index_version: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def row_range_is_valid(self) -> TableContextRequest:
        if (self.row_start is None) != (self.row_end is None):
            raise ValueError("Table context row filters must be provided together")
        if (
            self.row_start is not None
            and self.row_end is not None
            and self.row_start > self.row_end
        ):
            raise ValueError("row_start cannot exceed row_end")
        return self


class ContextBundle(StrictSchema):
    """Ordered, bounded context returned to an MCP tool or Agent node."""

    paper_id: str = Field(min_length=1)
    index_version: str = Field(min_length=1)
    kind: ContextKind
    chunks: list[DocumentChunk] = Field(default_factory=list)
    requested_pages: list[int] = Field(default_factory=list)
    table_id: str | None = None
    total_chunks: int = Field(ge=0)
    truncated: bool

    @model_validator(mode="after")
    def context_is_consistent(self) -> ContextBundle:
        chunk_ids = [chunk.chunk_id for chunk in self.chunks]
        if len(chunk_ids) != len(set(chunk_ids)):
            raise ValueError("Context chunks must be unique")
        if any(chunk.paper_id != self.paper_id for chunk in self.chunks):
            raise ValueError("Every context chunk must belong to the requested paper")
        if self.total_chunks < len(self.chunks):
            raise ValueError("total_chunks cannot be smaller than the returned chunk count")
        if self.truncated != (self.total_chunks > len(self.chunks)):
            raise ValueError("truncated must reflect whether context chunks were omitted")
        if self.kind == ContextKind.PAGE:
            if not self.requested_pages or self.table_id is not None:
                raise ValueError("Page context requires pages and cannot set table_id")
            requested = set(self.requested_pages)
            if any(requested.isdisjoint(chunk.pages) for chunk in self.chunks):
                raise ValueError("A page-context chunk does not intersect requested pages")
        elif self.table_id is None or self.requested_pages:
            raise ValueError("Table context requires table_id and cannot set requested pages")
        elif any(chunk.table_id != self.table_id for chunk in self.chunks):
            raise ValueError("A table-context chunk belongs to another table")
        return self
