"""Structured experiment records assembled from field-level evidence."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.enums import FieldStatus, SourceType
from chemextract.schemas.evidence import Evidence, ExtractedField
from chemextract.schemas.fields import FieldName


class ExperimentAnchor(StrictSchema):
    """Evidence boundary used to prove that fields belong to one catalytic run."""

    anchor_id: str = Field(min_length=1)
    source_type: SourceType
    pages: list[int] = Field(min_length=1)
    catalyst_evidence_id: str = Field(min_length=1)
    table_id: str | None = None
    row_start: int | None = Field(default=None, ge=0)
    row_end: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_anchor(self) -> ExperimentAnchor:
        if len(self.pages) != len(set(self.pages)):
            raise ValueError("Experiment anchor contains duplicate pages")
        if self.source_type == SourceType.TABLE and not self.table_id:
            raise ValueError("A table experiment anchor requires table_id")
        if self.source_type == SourceType.TABLE and (
            self.row_start is None or self.row_end is None
        ):
            raise ValueError("A table experiment anchor requires a bounded row range")
        if (self.row_start is None) != (self.row_end is None):
            raise ValueError("Experiment anchor row boundaries must be provided together")
        if (
            self.row_start is not None
            and self.row_end is not None
            and self.row_start > self.row_end
        ):
            raise ValueError("Experiment anchor row_start cannot exceed row_end")
        return self

    def matches(self, evidence: Evidence) -> bool:
        """Return whether evidence is inside this record's bounded source context."""

        if self.table_id is not None:
            if evidence.table_id != self.table_id:
                return False
            if self.row_start is None or self.row_end is None:
                return False
            if evidence.row_start is None or evidence.row_end is None:
                return False
            return not (evidence.row_end < self.row_start or evidence.row_start > self.row_end)
        return evidence.page in self.pages


class ExperimentRecord(StrictSchema):
    schema_version: Literal["1.0", "2.0"] = "1.0"
    experiment_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    experiment_label: str | None = None
    anchor: ExperimentAnchor | None = None
    fields: list[ExtractedField] = Field(default_factory=list)
    unlinked_fields: list[ExtractedField] = Field(default_factory=list)
    record_evidence: list[Evidence] = Field(default_factory=list)
    relationship_issues: list[str] = Field(default_factory=list)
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

        for evidence in self.record_evidence:
            if evidence.paper_id != self.paper_id:
                raise ValueError("Record-level evidence belongs to another paper")

        if self.schema_version == "2.0":
            if self.anchor is None:
                raise ValueError("A catalytic experiment record requires an evidence anchor")
            catalysts = [
                field
                for field in self.fields
                if field.field_name == FieldName.CATALYST and field.status == FieldStatus.EXTRACTED
            ]
            if len(catalysts) != 1:
                raise ValueError("A catalytic experiment record requires one extracted catalyst")
            catalyst = catalysts[0]
            if not any(
                evidence.evidence_id == self.anchor.catalyst_evidence_id
                and self.anchor.matches(evidence)
                for evidence in catalyst.evidence
            ):
                raise ValueError("Catalyst evidence does not establish the experiment anchor")
            for field in self.fields:
                if field.status == FieldStatus.EXTRACTED and not any(
                    self.anchor.matches(evidence) for evidence in field.evidence
                ):
                    raise ValueError(
                        f"{field.field_name.value} evidence is outside the experiment anchor"
                    )

        if (
            self.unlinked_fields
            or self.relationship_issues
            or any(field.status == FieldStatus.NEEDS_REVIEW for field in self.fields)
        ):
            object.__setattr__(self, "needs_review", True)
        return self
