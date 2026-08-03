"""Derived JSON and human-reviewable Excel result artifacts."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterable
from hashlib import sha256
from io import BytesIO
from typing import TypeAlias

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from chemextract.core import ProjectPaths
from chemextract.core.errors import ExportError
from chemextract.exporters.contracts import ExportArtifacts, export_paths
from chemextract.schemas import (
    FIELD_REGISTRY,
    CompositionValue,
    ExperimentRecord,
    ExtractedField,
    ExtractionTask,
    FlowValue,
    QuantityValue,
    TaskStatus,
    TextValue,
)

_SCHEMA_VERSION = "1.0"
_ILLEGAL_EXCEL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_FORMULA_PREFIXES = ("=", "+", "-", "@")
_MAX_CELL_LENGTH = 32_767
_HEADER_FILL = PatternFill(fill_type="solid", fgColor="173F5F")
_HEADER_FONT = Font(color="FFFFFF", bold=True)
CellValue: TypeAlias = str | int | float | bool | None


class FileResultExporter:
    """Generate derived artifacts before a task becomes durably terminal."""

    def __init__(self, paths: ProjectPaths) -> None:
        self._paths = paths

    async def export(
        self,
        *,
        task: ExtractionTask,
        status: TaskStatus,
        records: list[ExperimentRecord],
    ) -> ExportArtifacts:
        try:
            return await asyncio.to_thread(
                self._export_sync,
                task=task,
                status=status,
                records=records,
            )
        except ExportError:
            raise
        except (OSError, ValueError) as error:
            raise ExportError(
                f"Could not generate result artifacts for '{task.task_id}'"
            ) from error

    def _export_sync(
        self,
        *,
        task: ExtractionTask,
        status: TaskStatus,
        records: list[ExperimentRecord],
    ) -> ExportArtifacts:
        if status not in {TaskStatus.COMPLETED, TaskStatus.COMPLETED_WITH_REVIEW}:
            raise ExportError(f"Task status '{status.value}' is not exportable")
        if any(record.paper_id != task.paper_id for record in records):
            raise ExportError("A result record belongs to another paper")

        canonical_source = {
            "task": task.model_dump(mode="json"),
            "status": status.value,
            "records": [record.model_dump(mode="json") for record in records],
        }
        canonical_json = json.dumps(
            canonical_source,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        source_fingerprint = sha256(canonical_json.encode("utf-8")).hexdigest()
        artifact_paths = export_paths(self._paths, task.task_id)
        artifact_paths.directory.mkdir(parents=True, exist_ok=True)

        json_payload = {
            "schema_version": _SCHEMA_VERSION,
            "source_fingerprint": source_fingerprint,
            **canonical_source,
            "record_count": len(records),
        }
        artifact_paths.json.write_text(
            json.dumps(json_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        artifact_paths.xlsx.write_bytes(
            _build_workbook_bytes(
                task=task,
                status=status,
                records=records,
                source_fingerprint=source_fingerprint,
            )
        )
        return ExportArtifacts(
            task_id=task.task_id,
            source_fingerprint=source_fingerprint,
            paths=artifact_paths,
        )


def _build_workbook_bytes(
    *,
    task: ExtractionTask,
    status: TaskStatus,
    records: list[ExperimentRecord],
    source_fingerprint: str,
) -> bytes:
    workbook = Workbook()
    experiments = workbook.active
    if not isinstance(experiments, Worksheet):
        raise ExportError("Workbook did not create a worksheet")
    experiments.title = "Experiments"
    fields = workbook.create_sheet("Fields")
    evidence = workbook.create_sheet("Evidence")
    metadata = workbook.create_sheet("Metadata")

    field_names = [name.value for name in FIELD_REGISTRY]
    experiment_rows: list[list[CellValue]] = []
    field_rows: list[list[CellValue]] = []
    evidence_rows: list[list[CellValue]] = []
    for record in records:
        by_name = {field.field_name.value: _field_display_value(field) for field in record.fields}
        experiment_rows.append(
            [
                record.experiment_id,
                record.paper_id,
                record.experiment_label,
                record.confidence,
                record.needs_review,
                *[by_name.get(name) for name in field_names],
            ]
        )
        for field in record.fields:
            raw_value, normalized_value, unit = _field_value_parts(field)
            field_rows.append(
                [
                    task.task_id,
                    record.experiment_id,
                    record.paper_id,
                    record.experiment_label,
                    field.field_name.value,
                    field.status.value,
                    raw_value,
                    normalized_value,
                    unit,
                    field.confidence,
                    field.extractor,
                    record.needs_review,
                    json.dumps(field.issues, ensure_ascii=False),
                    len(field.evidence),
                ]
            )
            for item in field.evidence:
                evidence_rows.append(
                    [
                        task.task_id,
                        record.experiment_id,
                        field.field_name.value,
                        item.evidence_id,
                        item.paper_id,
                        item.page,
                        item.source_type.value,
                        item.chunk_id,
                        item.evidence_text,
                        item.confidence,
                        item.parser,
                        item.table_id,
                        json.dumps(item.bbox.model_dump(mode="json")) if item.bbox else None,
                    ]
                )

    _write_sheet(
        experiments,
        [
            "experiment_id",
            "paper_id",
            "experiment_label",
            "confidence",
            "needs_review",
            *field_names,
        ],
        experiment_rows,
    )
    _write_sheet(
        fields,
        [
            "task_id",
            "experiment_id",
            "paper_id",
            "experiment_label",
            "field_name",
            "status",
            "raw_value",
            "normalized_value",
            "unit",
            "confidence",
            "extractor",
            "needs_review",
            "issues",
            "evidence_count",
        ],
        field_rows,
    )
    _write_sheet(
        evidence,
        [
            "task_id",
            "experiment_id",
            "field_name",
            "evidence_id",
            "paper_id",
            "page",
            "source_type",
            "chunk_id",
            "evidence_text",
            "confidence",
            "parser",
            "table_id",
            "bbox",
        ],
        evidence_rows,
    )
    _write_sheet(
        metadata,
        ["key", "value"],
        [
            ["schema_version", _SCHEMA_VERSION],
            ["source_fingerprint", source_fingerprint],
            ["task_id", task.task_id],
            ["paper_id", task.paper_id],
            ["instruction", task.instruction],
            ["task_status", status.value],
            ["requested_fields", json.dumps([item.value for item in task.requested_fields])],
            [
                "filters",
                json.dumps(
                    [item.model_dump(mode="json") for item in task.filters],
                    ensure_ascii=False,
                ),
            ],
            ["record_count", len(records)],
        ],
    )

    output = BytesIO()
    try:
        workbook.save(output)
        return output.getvalue()
    finally:
        workbook.close()


def _write_sheet(
    worksheet: Worksheet,
    headers: list[str],
    rows: Iterable[list[CellValue]],
) -> None:
    worksheet.append(headers)
    for row in rows:
        worksheet.append([_safe_excel_value(value) for value in row])
    for cell in worksheet[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = worksheet.dimensions
    for column_index, column in enumerate(worksheet.columns, start=1):
        letter = get_column_letter(column_index)
        width = max(len(str(cell.value or "")) for cell in column)
        worksheet.column_dimensions[letter].width = min(max(width + 2, 12), 60)


def _safe_excel_value(value: CellValue) -> CellValue:
    if not isinstance(value, str):
        return value
    sanitized = _ILLEGAL_EXCEL_CHARACTERS.sub("", value)
    if len(sanitized) > _MAX_CELL_LENGTH:
        sanitized = f"{sanitized[: _MAX_CELL_LENGTH - 1]}…"
    if sanitized.startswith(_FORMULA_PREFIXES):
        sanitized = f"'{sanitized}"
    return sanitized


def _field_display_value(field: ExtractedField) -> CellValue:
    _raw, normalized, unit = _field_value_parts(field)
    if normalized is None:
        return _raw
    return f"{normalized} {unit}".strip() if unit else normalized


def _field_value_parts(field: ExtractedField) -> tuple[str | None, CellValue, str | None]:
    value = field.value
    if value is None:
        return None, None, None
    if isinstance(value, TextValue):
        return value.raw_value, value.normalized_value or value.raw_value, None
    if isinstance(value, QuantityValue):
        quantity_value = (
            value.normalized_value if value.normalized_value is not None else value.value
        )
        unit = value.normalized_unit or value.unit
        return (
            value.raw_value,
            quantity_value if quantity_value is not None else value.raw_value,
            unit,
        )
    if isinstance(value, CompositionValue):
        components = [item.model_dump(mode="json") for item in value.components]
        return value.raw_value, json.dumps(components, ensure_ascii=False), value.basis
    if isinstance(value, FlowValue):
        flow_value = value.value if value.value is not None else value.raw_value
        return value.raw_value, flow_value, value.unit
