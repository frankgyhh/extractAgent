"""Unified document contracts for native PDF, tables, and OCR output."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, model_validator

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.enums import SourceType


class BoundingBox(StrictSchema):
    x0: float
    top: float
    x1: float
    bottom: float

    @model_validator(mode="after")
    def coordinates_are_ordered(self) -> BoundingBox:
        if self.x1 < self.x0 or self.bottom < self.top:
            raise ValueError("Bounding-box coordinates are not ordered")
        return self


class DocumentBlock(StrictSchema):
    block_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    page: int = Field(ge=1)
    source_type: SourceType
    text: str = Field(min_length=1)
    parser: str = Field(min_length=1)
    section: str | None = None
    table_id: str | None = None
    row_index: int | None = Field(default=None, ge=0)
    bbox: BoundingBox | None = None
    ocr_confidence: float | None = Field(default=None, ge=0, le=1)


class DocumentChunk(StrictSchema):
    chunk_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    pages: list[int] = Field(min_length=1)
    source_type: SourceType
    content: str = Field(min_length=1)
    section: str | None = None
    table_id: str | None = None
    block_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)

    @model_validator(mode="after")
    def pages_are_positive_and_unique(self) -> DocumentChunk:
        if any(page < 1 for page in self.pages):
            raise ValueError("Chunk pages must be positive")
        if len(self.pages) != len(set(self.pages)):
            raise ValueError("Chunk pages must be unique")
        return self


class PageContentType(StrEnum):
    """The parsing route selected for one PDF page."""

    DIGITAL = "digital"
    SCANNED = "scanned"
    MIXED = "mixed"
    UNREADABLE = "unreadable"


class PageParseReport(StrictSchema):
    """Observable page-quality signals and the selected parsing route."""

    page: int = Field(ge=1)
    content_type: PageContentType
    native_character_count: int = Field(ge=0)
    alphanumeric_count: int = Field(ge=0)
    printable_ratio: float = Field(ge=0, le=1)
    image_count: int = Field(ge=0)
    image_coverage_ratio: float = Field(ge=0, le=1)
    native_text_reliable: bool
    ocr_required: bool
    ocr_applied: bool = False
    reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ParsedDocument(StrictSchema):
    """Parser output consumed by chunking, retrieval, and evidence tracing."""

    paper_id: str = Field(min_length=1)
    source_path: str = Field(min_length=1)
    page_count: int = Field(ge=1)
    pages: list[PageParseReport] = Field(min_length=1)
    blocks: list[DocumentBlock] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def document_identity_is_consistent(self) -> ParsedDocument:
        page_numbers = [report.page for report in self.pages]
        if len(page_numbers) != len(set(page_numbers)):
            raise ValueError("Page reports must have unique page numbers")
        if self.page_count != len(self.pages):
            raise ValueError("page_count must equal the number of page reports")
        if any(block.paper_id != self.paper_id for block in self.blocks):
            raise ValueError("Every block must belong to the parsed paper")
        if any(block.page > self.page_count for block in self.blocks):
            raise ValueError("A block references a page outside the document")
        return self
