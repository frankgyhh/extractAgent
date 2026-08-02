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
    bbox: BoundingBox | None = None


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
