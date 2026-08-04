"""Field-level provenance and validation contracts."""

from __future__ import annotations

from pydantic import Field, model_validator

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.document import BoundingBox
from chemextract.schemas.enums import FieldStatus, SourceType
from chemextract.schemas.fields import FIELD_REGISTRY, FieldName
from chemextract.schemas.values import FieldValue


class Evidence(StrictSchema):
    evidence_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    chunk_id: str = Field(min_length=1)
    page: int = Field(ge=1)
    source_type: SourceType
    evidence_text: str = Field(min_length=1)
    confidence: float | None = Field(default=None, ge=0, le=1)
    parser: str | None = None
    table_id: str | None = None
    row_start: int | None = Field(default=None, ge=0)
    row_end: int | None = Field(default=None, ge=0)
    bbox: BoundingBox | None = None

    @model_validator(mode="after")
    def validate_table_row_boundary(self) -> Evidence:
        if (self.row_start is None) != (self.row_end is None):
            raise ValueError("Evidence row_start and row_end must be provided together")
        if self.row_start is not None and self.row_end is not None:
            if self.row_start > self.row_end:
                raise ValueError("Evidence row_start cannot exceed row_end")
            if self.source_type != SourceType.TABLE or self.table_id is None:
                raise ValueError("Evidence row boundaries require a table source and table_id")
        return self


class ExtractedField(StrictSchema):
    field_name: FieldName
    value: FieldValue | None = None
    status: FieldStatus
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    issues: list[str] = Field(default_factory=list)
    extractor: str | None = None

    @model_validator(mode="after")
    def enforce_value_and_evidence_contract(self) -> ExtractedField:
        if self.status == FieldStatus.EXTRACTED:
            if self.value is None:
                raise ValueError("An extracted field requires a value")
            if not self.evidence:
                raise ValueError("An extracted field requires evidence")

        empty_value_statuses = {
            FieldStatus.NOT_FOUND,
            FieldStatus.UNSUPPORTED,
            FieldStatus.EXTRACTION_FAILED,
        }
        if self.status in empty_value_statuses and self.value is not None:
            raise ValueError(f"{self.status.value} fields cannot contain a value")

        if self.value is not None:
            expected_kind = FIELD_REGISTRY[self.field_name].value_kind.value
            if self.value.kind != expected_kind:
                raise ValueError(
                    f"{self.field_name.value} requires {expected_kind!r} value, "
                    f"received {self.value.kind!r}"
                )
        return self
