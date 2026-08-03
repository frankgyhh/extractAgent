"""Tests for capability-bounded natural-language task planning."""

from __future__ import annotations

import unittest
from typing import Any

from chemextract.core.errors import AgentExecutionError
from chemextract.llm import TaskPlanner
from chemextract.schemas import (
    ExtractionTask,
    FieldName,
    FilterOperator,
    SourceType,
    TaskFilter,
)


class FakeJsonClient:
    def __init__(self, response: dict[str, Any]) -> None:
        self.response = response
        self.system_prompt = ""
        self.user_prompt = ""

    def complete_json(self, *, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        self.system_prompt = system_prompt
        self.user_prompt = user_prompt
        return self.response


def field_plan(field_name: str) -> dict[str, Any]:
    return {
        "field_name": field_name,
        "search_queries": [f"{field_name} in reaction conditions", field_name],
        "exact_terms": [field_name],
        "preferred_sources": ["table", "text"],
    }


def response_with(*fields: str) -> dict[str, Any]:
    return {
        "field_plans": [field_plan(field) for field in fields],
        "filters": [],
        "unsupported_fields": [],
        "needs_clarification": False,
        "clarification_question": None,
    }


class TaskPlannerTests(unittest.TestCase):
    def test_valid_plan_keeps_server_identity_and_prompts_capabilities(self) -> None:
        client = FakeJsonClient(response_with("catalyst", "temperature", "conversion"))
        task = ExtractionTask(
            task_id="task-1",
            paper_id="paper-1",
            instruction="提取催化剂、反应温度和转化率",
        )

        plan = TaskPlanner(client).plan(task)

        self.assertEqual(plan.task_id, "task-1")
        self.assertEqual(plan.paper_id, "paper-1")
        self.assertEqual(
            [item.field_name for item in plan.field_plans],
            [FieldName.CATALYST, FieldName.TEMPERATURE, FieldName.CONVERSION],
        )
        self.assertIn("SUPPORTED_FIELDS", client.system_prompt)
        self.assertIn("JSON", client.system_prompt)
        self.assertIn("提取催化剂", client.user_prompt)

    def test_explicit_fields_and_filters_cannot_be_dropped_by_model(self) -> None:
        client = FakeJsonClient(response_with("catalyst"))
        explicit_filter = TaskFilter(
            field_name=FieldName.TEMPERATURE,
            operator=FilterOperator.RANGE,
            min_value=450,
            max_value=650,
        )
        task = ExtractionTask(
            task_id="task-2",
            paper_id="paper-1",
            instruction="Extract catalyst information",
            requested_fields=[FieldName.SELECTIVITY],
            filters=[explicit_filter],
        )

        plan = TaskPlanner(client).plan(task)

        names = {item.field_name for item in plan.field_plans}
        self.assertEqual(
            names,
            {FieldName.CATALYST, FieldName.SELECTIVITY, FieldName.TEMPERATURE},
        )
        self.assertEqual(plan.filters, [explicit_filter])
        fallback = next(
            item for item in plan.field_plans if item.field_name == FieldName.SELECTIVITY
        )
        self.assertEqual(fallback.preferred_sources, [SourceType.TABLE, SourceType.TEXT])

    def test_unsupported_and_clarification_states_are_preserved(self) -> None:
        response = response_with("catalyst")
        response.update(
            {
                "unsupported_fields": ["crystal defect density", "crystal defect density"],
                "needs_clarification": True,
                "clarification_question": "Which activity metric should be extracted?",
            }
        )

        plan = TaskPlanner(FakeJsonClient(response)).plan(
            ExtractionTask(
                task_id="task-3",
                paper_id="paper-1",
                instruction="Extract catalyst, activity, and crystal defects",
            )
        )

        self.assertEqual(plan.unsupported_fields, ["crystal defect density"])
        self.assertTrue(plan.needs_clarification)
        self.assertIsNotNone(plan.clarification_question)

    def test_unknown_field_or_invalid_clarification_is_rejected(self) -> None:
        invalid_responses = [
            response_with("band_gap"),
            {
                **response_with("catalyst"),
                "needs_clarification": True,
                "clarification_question": None,
            },
        ]
        task = ExtractionTask(
            task_id="task-4",
            paper_id="paper-1",
            instruction="Extract information",
        )
        for response in invalid_responses:
            with self.subTest(response=response), self.assertRaises(AgentExecutionError):
                TaskPlanner(FakeJsonClient(response)).plan(task)


if __name__ == "__main__":
    unittest.main()
