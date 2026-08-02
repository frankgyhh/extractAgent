"""Structured experiment records assembled from field-level evidence."""

from __future__ import annotations

from pydantic import Field, model_validator

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.enums import FieldStatus
from chemextract.schemas.evidence import ExtractedField


class ExperimentRecord(StrictSchema):
    experiment_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    experiment_label: str | None = None
    fields: list[ExtractedField] = Field(default_factory=list)
    linked_local_record_ids: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    needs_review: bool = False

    @model_validator(mode="after")
    def validate_field_identity_and_provenance(self) -> ExperimentRecord:
        names = [field.field_name for field in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("An experiment cannot contain duplicate field names")

        for field in self.fields:
            for evidence in field.evidence:
                if evidence.paper_id != self.paper_id:
                    raise ValueError("Experiment evidence belongs to another paper")

        if any(field.status == FieldStatus.NEEDS_REVIEW for field in self.fields):
            object.__setattr__(self, "needs_review", True)
        return self
