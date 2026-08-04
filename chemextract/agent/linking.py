"""Build evidence-bounded catalytic experiment records from Agent field results."""

from __future__ import annotations

from collections.abc import Iterable
from hashlib import sha256

from chemextract.core.errors import CatalystRequiredError
from chemextract.schemas import (
    AgentState,
    Evidence,
    ExperimentAnchor,
    ExperimentRecord,
    ExtractedField,
    FieldName,
    FieldStatus,
    SourceType,
    TextValue,
)


def link_catalytic_experiment(state: AgentState) -> ExperimentRecord:
    """Create one strict record without joining evidence outside its catalyst anchor.

    The current Agent produces one candidate value per field. This linker makes that
    limitation explicit: it emits one record only when catalyst evidence exists and
    quarantines extracted values that cannot be related to the catalyst's table or page.
    Multi-record discovery can build on the same anchor contract.
    """

    catalyst = _extracted_catalyst(state.extracted_fields)
    primary = _primary_catalyst_evidence(catalyst)
    anchor = build_catalyst_anchor(primary, catalyst.evidence)

    linked: list[ExtractedField] = []
    unlinked: list[ExtractedField] = []
    relationship_issues: list[str] = []
    for field in state.extracted_fields:
        if field.status != FieldStatus.EXTRACTED or any(
            anchor.matches(evidence) for evidence in field.evidence
        ):
            linked.append(field)
            continue
        issue = f"{field.field_name.value} evidence is outside catalyst anchor {anchor.anchor_id}"
        unlinked.append(field.model_copy(update={"issues": [*field.issues, issue]}))
        relationship_issues.append(issue)

    record_evidence = _unique_evidence(
        evidence for field in linked for evidence in field.evidence if anchor.matches(evidence)
    )
    label = _experiment_label(linked)
    confidences = [
        field.confidence
        for field in linked
        if field.status == FieldStatus.EXTRACTED and field.confidence is not None
    ]
    fingerprint = sha256(anchor.anchor_id.encode("utf-8")).hexdigest()[:12]
    return ExperimentRecord(
        schema_version="2.0",
        experiment_id=f"{state.task.task_id}:experiment:{fingerprint}",
        paper_id=state.task.paper_id,
        experiment_label=label,
        anchor=anchor,
        fields=linked,
        unlinked_fields=unlinked,
        record_evidence=record_evidence,
        relationship_issues=relationship_issues,
        confidence=sum(confidences) / len(confidences) if confidences else None,
        needs_review=bool(
            unlinked
            or relationship_issues
            or any(field.status != FieldStatus.EXTRACTED for field in linked)
        ),
    )


def _extracted_catalyst(fields: list[ExtractedField]) -> ExtractedField:
    catalysts = [
        field
        for field in fields
        if field.field_name == FieldName.CATALYST
        and field.status == FieldStatus.EXTRACTED
        and field.evidence
    ]
    if len(catalysts) != 1:
        raise CatalystRequiredError(
            "A final catalytic experiment record requires exactly one catalyst with evidence"
        )
    return catalysts[0]


def _primary_catalyst_evidence(catalyst: ExtractedField) -> Evidence:
    return sorted(
        catalyst.evidence,
        key=lambda item: (
            item.table_id is not None,
            item.confidence if item.confidence is not None else 0.0,
        ),
        reverse=True,
    )[0]


def build_catalyst_anchor(
    primary: Evidence,
    catalyst_evidence: list[Evidence],
) -> ExperimentAnchor:
    """Create the table/page boundary that all fields in one record must share."""

    if primary.table_id is not None:
        if primary.row_start is None or primary.row_end is None:
            raise CatalystRequiredError(
                "Catalyst table evidence is missing its canonical row boundary"
            )
        pages = sorted(
            {
                item.page
                for item in catalyst_evidence
                if item.table_id == primary.table_id
                and item.row_start == primary.row_start
                and item.row_end == primary.row_end
            }
        )
        anchor_id = f"table:{primary.table_id}:rows:{primary.row_start}-{primary.row_end}"
        source_type = SourceType.TABLE
    else:
        pages = [primary.page]
        anchor_id = f"page:{primary.page}:chunk:{primary.chunk_id}"
        source_type = primary.source_type
    return ExperimentAnchor(
        anchor_id=anchor_id,
        source_type=source_type,
        pages=pages,
        table_id=primary.table_id,
        row_start=primary.row_start,
        row_end=primary.row_end,
        catalyst_evidence_id=primary.evidence_id,
    )


def _experiment_label(fields: list[ExtractedField]) -> str | None:
    for field in fields:
        if field.field_name == FieldName.EXPERIMENT_LABEL and isinstance(field.value, TextValue):
            return field.value.normalized_value or field.value.raw_value
    return None


def _unique_evidence(items: Iterable[Evidence]) -> list[Evidence]:
    unique: dict[str, Evidence] = {}
    for item in items:
        unique.setdefault(item.evidence_id, item)
    return list(unique.values())
