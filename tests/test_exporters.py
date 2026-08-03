"""JSON/Excel artifacts preserve evidence while remaining safe to open."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from chemextract.core import ProjectPaths
from chemextract.core.errors import ExportError
from chemextract.exporters import ExportFormat, FileResultExporter, export_paths
from chemextract.schemas import (
    Evidence,
    ExperimentRecord,
    ExtractedField,
    ExtractionTask,
    FieldName,
    FieldStatus,
    QuantityValue,
    SourceType,
    TaskStatus,
    TextValue,
)


def make_export_data() -> tuple[ExtractionTask, list[ExperimentRecord]]:
    task = ExtractionTask(
        task_id="task-export-1",
        paper_id="paper-1",
        instruction="=Extract catalyst and temperature",
        requested_fields=[FieldName.CATALYST, FieldName.TEMPERATURE],
    )
    catalyst_evidence = Evidence(
        evidence_id="ev-catalyst",
        paper_id="paper-1",
        chunk_id="chunk-1",
        page=3,
        source_type=SourceType.TABLE,
        evidence_text="=2+3\x00 catalyst was used",
        confidence=0.93,
        parser="camelot",
        table_id="table-1",
    )
    temperature_evidence = Evidence(
        evidence_id="ev-temperature",
        paper_id="paper-1",
        chunk_id="chunk-2",
        page=4,
        source_type=SourceType.TEXT,
        evidence_text="The reaction was maintained at 473 K.",
    )
    record = ExperimentRecord(
        experiment_id="experiment-1",
        paper_id="paper-1",
        experiment_label="Entry 1",
        confidence=0.91,
        fields=[
            ExtractedField(
                field_name=FieldName.CATALYST,
                value=TextValue(raw_value="=2+3", normalized_value="Ni/Al2O3"),
                status=FieldStatus.EXTRACTED,
                evidence=[catalyst_evidence],
                confidence=0.93,
                extractor="deepseek",
            ),
            ExtractedField(
                field_name=FieldName.TEMPERATURE,
                value=QuantityValue(
                    raw_value="473 K",
                    value=473,
                    unit="K",
                    normalized_value=473,
                    normalized_unit="K",
                ),
                status=FieldStatus.EXTRACTED,
                evidence=[temperature_evidence],
                confidence=0.89,
                extractor="deepseek",
            ),
        ],
    )
    return task, [record]


def test_exporter_writes_traceable_json_and_reviewable_excel() -> None:
    runtime_root = Path("data") / "test-exporters" / uuid4().hex
    paths = ProjectPaths.from_root(Path.cwd(), runtime_root)
    task, records = make_export_data()
    try:
        artifacts = asyncio.run(
            FileResultExporter(paths).export(
                task=task,
                status=TaskStatus.COMPLETED,
                records=records,
            )
        )

        payload = json.loads(artifacts.paths.json.read_text(encoding="utf-8"))
        assert payload["schema_version"] == "1.0"
        assert payload["source_fingerprint"] == artifacts.source_fingerprint
        assert payload["record_count"] == 1
        assert payload["records"][0]["fields"][0]["evidence"][0]["page"] == 3

        workbook = load_workbook(artifacts.paths.xlsx, data_only=False)
        try:
            assert workbook.sheetnames == ["Experiments", "Fields", "Evidence", "Metadata"]
            experiments = workbook["Experiments"]
            headers = {cell.value: cell.column for cell in experiments[1]}
            assert experiments.cell(2, headers["catalyst"]).value == "Ni/Al2O3"
            assert experiments.cell(2, headers["temperature"]).value == "473.0 K"

            evidence = workbook["Evidence"]
            evidence_headers = {cell.value: cell.column for cell in evidence[1]}
            evidence_cell = evidence.cell(2, evidence_headers["evidence_text"])
            assert evidence_cell.data_type == "s"
            assert str(evidence_cell.value).startswith("'=2+3")
            assert "\x00" not in str(evidence_cell.value)

            metadata = workbook["Metadata"]
            metadata_values = {row[0].value: row[1] for row in metadata.iter_rows(min_row=2)}
            assert metadata_values["instruction"].data_type == "s"
            assert str(metadata_values["instruction"].value).startswith("'=Extract")
        finally:
            workbook.close()
    finally:
        if runtime_root.exists():
            shutil.rmtree(runtime_root)


def test_export_paths_hash_untrusted_task_ids() -> None:
    paths = ProjectPaths.from_root(Path.cwd(), "data/test-export-paths")
    artifacts = export_paths(paths, "../../outside")

    assert artifacts.directory.parent == paths.exports
    assert "outside" not in str(artifacts.directory)
    assert artifacts.for_format(ExportFormat.JSON).name == "results.json"
    assert artifacts.for_format(ExportFormat.XLSX).name == "results.xlsx"


def test_exporter_rejects_non_terminal_status() -> None:
    task, records = make_export_data()
    paths = ProjectPaths.from_root(Path.cwd(), "data/test-export-rejected")

    with pytest.raises(ExportError, match="not exportable"):
        asyncio.run(
            FileResultExporter(paths).export(
                task=task,
                status=TaskStatus.EXTRACTING,
                records=records,
            )
        )
