"""Contract tests for fields, evidence, tasks, and Agent state."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from chemextract.core import Settings
from chemextract.legacy import adapt_legacy_field_evidence
from chemextract.schemas import (
    AgentState,
    BoundingBox,
    Evidence,
    ExperimentRecord,
    ExtractedField,
    ExtractionTask,
    FieldName,
    FieldPlan,
    FieldStatus,
    FilterOperator,
    QuantityValue,
    SourceType,
    TaskFilter,
    TaskPlan,
    TaskStatus,
    TextValue,
    get_field_definition,
    resolve_field_name,
)


def make_evidence(paper_id: str = "paper-1") -> Evidence:
    return Evidence(
        evidence_id="ev-1",
        paper_id=paper_id,
        chunk_id="chunk-1",
        page=2,
        source_type=SourceType.TEXT,
        evidence_text="The reaction was conducted at 453 K.",
        confidence=0.91,
    )


class FieldRegistryTests(unittest.TestCase):
    def test_loading_mass_and_metal_loading_are_distinct(self) -> None:
        self.assertEqual(resolve_field_name("Loading / g"), FieldName.CATALYST_CHARGE)
        self.assertEqual(resolve_field_name("metal loading wt%"), FieldName.METAL_LOADING)

    def test_chinese_alias_is_supported(self) -> None:
        self.assertEqual(resolve_field_name("转化率"), FieldName.CONVERSION)

    def test_unknown_field_is_not_silently_accepted(self) -> None:
        self.assertIsNone(resolve_field_name("crystal unicorn score"))

    def test_reference_fields_have_units(self) -> None:
        self.assertEqual(get_field_definition("temperature").default_unit, "K")
        self.assertEqual(get_field_definition("tof").default_unit, "h-1")


class FieldEvidenceTests(unittest.TestCase):
    def test_extracted_field_requires_evidence(self) -> None:
        with self.assertRaises(ValidationError):
            ExtractedField(
                field_name=FieldName.TEMPERATURE,
                value=QuantityValue(raw_value="453 K", value=453, unit="K"),
                status=FieldStatus.EXTRACTED,
            )

    def test_extracted_field_rejects_wrong_value_kind(self) -> None:
        with self.assertRaises(ValidationError):
            ExtractedField(
                field_name=FieldName.TEMPERATURE,
                value=TextValue(raw_value="hot"),
                status=FieldStatus.EXTRACTED,
                evidence=[make_evidence()],
            )

    def test_not_found_field_cannot_carry_value(self) -> None:
        with self.assertRaises(ValidationError):
            ExtractedField(
                field_name=FieldName.TEMPERATURE,
                value=QuantityValue(raw_value="453 K", value=453, unit="K"),
                status=FieldStatus.NOT_FOUND,
            )

    def test_normalized_quantity_requires_unit(self) -> None:
        with self.assertRaises(ValidationError):
            QuantityValue(raw_value="180 C", normalized_value=453.15)

    def test_extra_llm_output_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            Evidence(
                evidence_id="ev-1",
                paper_id="paper-1",
                chunk_id="chunk-1",
                page=1,
                source_type=SourceType.TEXT,
                evidence_text="evidence",
                invented_by_model=True,
            )


class TaskContractTests(unittest.TestCase):
    def test_invalid_range_filter_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            TaskFilter(
                field_name=FieldName.TEMPERATURE,
                operator=FilterOperator.RANGE,
                min_value=500,
                max_value=400,
            )

    def test_clarification_requires_question(self) -> None:
        with self.assertRaises(ValidationError):
            TaskPlan(
                task_id="task-1",
                paper_id="paper-1",
                needs_clarification=True,
            )

    def test_plan_and_agent_identity_must_match(self) -> None:
        task = ExtractionTask(
            task_id="task-1",
            paper_id="paper-1",
            instruction="Extract the reaction temperature.",
        )
        plan = TaskPlan(
            task_id="task-2",
            paper_id="paper-1",
            field_plans=[
                FieldPlan(
                    field_name=FieldName.TEMPERATURE,
                    search_queries=["reaction temperature"],
                )
            ],
        )
        with self.assertRaises(ValidationError):
            AgentState(task=task, plan=plan)

    def test_failed_agent_requires_error_message(self) -> None:
        task = ExtractionTask(
            task_id="task-1",
            paper_id="paper-1",
            instruction="Extract conversion.",
        )
        with self.assertRaises(ValidationError):
            AgentState(task=task, status=TaskStatus.FAILED)


class ExperimentContractTests(unittest.TestCase):
    def test_needs_review_propagates_to_experiment(self) -> None:
        field = ExtractedField(
            field_name=FieldName.TEMPERATURE,
            value=QuantityValue(raw_value="about 453 K", value=453, unit="K"),
            status=FieldStatus.NEEDS_REVIEW,
            evidence=[make_evidence()],
            issues=["Approximate value"],
        )
        experiment = ExperimentRecord(
            experiment_id="exp-1",
            paper_id="paper-1",
            fields=[field],
        )
        self.assertTrue(experiment.needs_review)

    def test_cross_paper_evidence_is_rejected(self) -> None:
        field = ExtractedField(
            field_name=FieldName.CATALYST,
            value=TextValue(raw_value="Ru/C", normalized_value="Ru/C"),
            status=FieldStatus.EXTRACTED,
            evidence=[make_evidence("paper-2")],
        )
        with self.assertRaises(ValidationError):
            ExperimentRecord(
                experiment_id="exp-1",
                paper_id="paper-1",
                fields=[field],
            )


class LegacyAdapterTests(unittest.TestCase):
    def test_temperature_evidence_is_preserved(self) -> None:
        converted = adapt_legacy_field_evidence(
            {
                "paper_id": "Hanspal 2017",
                "field_name": "Temperature / K",
                "value": "453",
                "raw_value": "453 K",
                "source_type": "table",
                "page": 5,
                "evidence_text": "Temperature / K | 453",
                "evidence_id": "E000100",
                "source_id": "table-2-row-3",
                "confidence": 0.9,
                "extractor": "legacy_table",
            }
        )
        self.assertEqual(converted.field_name, FieldName.TEMPERATURE)
        self.assertEqual(converted.value.normalized_value, 453)
        self.assertEqual(converted.evidence[0].page, 5)


class DocumentAndSettingsTests(unittest.TestCase):
    def test_invalid_bounding_box_is_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            BoundingBox(x0=10, top=10, x1=5, bottom=20)

    def test_settings_read_environment_aliases(self) -> None:
        with patch.dict(
            os.environ,
            {"CHEMEXTRACT_LOG_LEVEL": "DEBUG", "CHROMA_PORT": "9000"},
            clear=False,
        ):
            settings = Settings(_env_file=None)
        self.assertEqual(settings.log_level, "DEBUG")
        self.assertEqual(settings.chroma_port, 9000)


if __name__ == "__main__":
    unittest.main()
