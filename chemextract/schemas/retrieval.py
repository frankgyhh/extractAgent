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


class RetrievalRequest(StrictSchema):
    """Paper-scoped query with optional evidence metadata filters."""

    paper_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=50)
    pages: list[int] = Field(default_factory=list)
    source_types: list[SourceType] = Field(default_factory=list)
    index_version: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def filters_are_valid(self) -> RetrievalRequest:
        if any(page < 1 for page in self.pages):
            raise ValueError("Page filters must be positive")
        if len(self.pages) != len(set(self.pages)):
            raise ValueError("Page filters must be unique")
        if len(self.source_types) != len(set(self.source_types)):
            raise ValueError("Source filters must be unique")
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
