"""Conversion helpers from legacy evidence dictionaries to strict contracts."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from typing import Any

from chemextract.schemas.enums import FieldStatus, SourceType, ValueKind
from chemextract.schemas.evidence import Evidence, ExtractedField
from chemextract.schemas.fields import FIELD_REGISTRY, resolve_field_name
from chemextract.schemas.values import (
    CompositionValue,
    FieldValue,
    FlowValue,
    GasComponent,
    QuantityValue,
    TextValue,
)


def _stable_evidence_id(record: Mapping[str, Any]) -> str:
    provided = record.get("evidence_id")
    if provided:
        return str(provided)
    payload = "|".join(
        str(record.get(key) or "")
        for key in ("paper_id", "field_name", "page", "source_id", "evidence_text")
    )
    return f"legacy-{hashlib.sha1(payload.encode('utf-8')).hexdigest()[:16]}"


def _numeric_value(raw: str) -> float | None:
    match = re.search(r"[-+]?\d+(?:\.\d+)?", raw.replace(",", ""))
    return float(match.group(0)) if match else None


def adapt_legacy_field_evidence(record: Mapping[str, Any]) -> ExtractedField:
    """Convert one legacy ``FieldEvidence.to_dict()`` result.

    The adapter preserves the legacy value and provenance. Unit conversion is
    intentionally deferred to the deterministic validation layer.
    """

    field_name = resolve_field_name(str(record.get("field_name") or ""))
    if field_name is None:
        raise ValueError(f"Unsupported legacy field: {record.get('field_name')!r}")

    raw_candidate = record.get("raw_value")
    value_candidate = record.get("value")
    raw_value = str(raw_candidate if raw_candidate is not None else value_candidate or "").strip()
    if not raw_value:
        return ExtractedField(
            field_name=field_name,
            status=FieldStatus.NOT_FOUND,
            extractor=str(record.get("extractor") or "legacy"),
        )

    definition = FIELD_REGISTRY[field_name]
    value: FieldValue
    if definition.value_kind == ValueKind.TEXT:
        value = TextValue(raw_value=raw_value, normalized_value=str(value_candidate or raw_value))
    elif definition.value_kind == ValueKind.QUANTITY:
        number = _numeric_value(str(value_candidate or raw_value))
        value = QuantityValue(
            raw_value=raw_value,
            value=number,
            unit=definition.default_unit,
            normalized_value=number,
            normalized_unit=definition.default_unit if number is not None else None,
        )
    elif definition.value_kind == ValueKind.COMPOSITION:
        value = CompositionValue(
            raw_value=raw_value,
            components=[GasComponent(name=raw_value)],
        )
    else:
        value = FlowValue(
            raw_value=raw_value,
            value=_numeric_value(str(value_candidate or raw_value)),
            unit=definition.default_unit,
        )

    evidence_id = _stable_evidence_id(record)
    page = record.get("page")
    if page is None:
        raise ValueError("Legacy extracted evidence requires a page number")
    source_value = str(record.get("source_type") or SourceType.TEXT.value)
    try:
        source_type = SourceType(source_value)
    except ValueError:
        source_type = SourceType.TEXT

    evidence = Evidence(
        evidence_id=evidence_id,
        paper_id=str(record.get("paper_id") or ""),
        chunk_id=str(record.get("source_id") or f"legacy:{evidence_id}"),
        page=int(page),
        source_type=source_type,
        evidence_text=str(record.get("evidence_text") or raw_value),
        confidence=record.get("confidence"),
        parser="legacy",
    )
    return ExtractedField(
        field_name=field_name,
        value=value,
        status=FieldStatus.EXTRACTED,
        evidence=[evidence],
        confidence=record.get("confidence"),
        extractor=str(record.get("extractor") or "legacy"),
    )
