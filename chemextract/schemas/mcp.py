"""Structured input and output contracts exposed by ChemExtract MCP tools."""

from __future__ import annotations

from pydantic import Field, model_validator

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.document import DocumentBlock, PageContentType
from chemextract.schemas.enums import SourceType
from chemextract.schemas.evidence import Evidence, ExtractedField
from chemextract.schemas.fields import FieldName
from chemextract.schemas.retrieval import RetrievalHit
from chemextract.schemas.values import FieldValue


class DocumentInspection(StrictSchema):
    paper_id: str = Field(min_length=1)
    file_name: str = Field(min_length=1)
    page_count: int = Field(ge=1)
    block_count: int = Field(ge=0)
    chunk_count: int = Field(ge=0)
    page_type_counts: dict[PageContentType, int]
    block_type_counts: dict[SourceType, int]
    ocr_required_pages: list[int] = Field(default_factory=list)
    ocr_applied_pages: list[int] = Field(default_factory=list)
    table_ids: list[str] = Field(default_factory=list)
    index_version: str = Field(min_length=1)
    warnings: list[str] = Field(default_factory=list)


class SearchEvidenceResult(StrictSchema):
    paper_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    index_version: str = Field(min_length=1)
    hits: list[RetrievalHit] = Field(default_factory=list)

    @model_validator(mode="after")
    def hits_belong_to_paper(self) -> SearchEvidenceResult:
        if any(hit.chunk.paper_id != self.paper_id for hit in self.hits):
            raise ValueError("Search result contains evidence from another paper")
        return self


class OcrPageRequest(StrictSchema):
    paper_id: str = Field(min_length=1)
    page: int = Field(ge=1)
    force: bool = False
    index_version: str | None = Field(default=None, min_length=1)


class OcrPageResult(StrictSchema):
    paper_id: str = Field(min_length=1)
    page: int = Field(ge=1)
    applied: bool
    blocks: list[DocumentBlock] = Field(default_factory=list)
    index_version: str = Field(min_length=1)
    reason: str | None = None

    @model_validator(mode="after")
    def blocks_match_request(self) -> OcrPageResult:
        if any(
            block.paper_id != self.paper_id
            or block.page != self.page
            or block.source_type != SourceType.OCR_TEXT
            for block in self.blocks
        ):
            raise ValueError("OCR result contains a block outside the requested page")
        return self


class FieldValidationRequest(StrictSchema):
    paper_id: str = Field(min_length=1)
    field_name: FieldName
    value: FieldValue
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    index_version: str | None = Field(default=None, min_length=1)


class FieldValidationResult(StrictSchema):
    valid: bool
    validated_field: ExtractedField | None = None
    issues: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def status_matches_payload(self) -> FieldValidationResult:
        if self.valid and (self.validated_field is None or self.issues):
            raise ValueError("Valid field result requires a field and no issues")
        if not self.valid and not self.issues:
            raise ValueError("Invalid field result requires at least one issue")
        return self


class CoverageAssessmentRequest(StrictSchema):
    paper_id: str = Field(min_length=1)
    required_fields: list[FieldName] = Field(min_length=1)
    extracted_fields: list[ExtractedField] = Field(default_factory=list)
    minimum_confidence: float = Field(default=0.5, ge=0, le=1)

    @model_validator(mode="after")
    def fields_are_unique(self) -> CoverageAssessmentRequest:
        if len(self.required_fields) != len(set(self.required_fields)):
            raise ValueError("Required coverage fields must be unique")
        names = [field.field_name for field in self.extracted_fields]
        if len(names) != len(set(names)):
            raise ValueError("Extracted coverage fields must be unique")
        return self


class CoverageAssessmentResult(StrictSchema):
    paper_id: str = Field(min_length=1)
    covered_fields: list[FieldName] = Field(default_factory=list)
    missing_fields: list[FieldName] = Field(default_factory=list)
    review_fields: list[FieldName] = Field(default_factory=list)
    unsupported_fields: list[FieldName] = Field(default_factory=list)
    coverage_ratio: float = Field(ge=0, le=1)
    complete: bool
