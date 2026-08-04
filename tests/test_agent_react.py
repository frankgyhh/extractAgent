"""Tests for bounded ReAct execution and the surrounding LangGraph workflow."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.callbacks.manager import CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import Field

from chemextract.agent import (
    ChemExtractAgentWorkflow,
    FieldReActRunner,
    McpToolSet,
    ReActBudget,
)
from chemextract.mcp_server import create_mcp_server
from chemextract.schemas import (
    AgentState,
    Evidence,
    ExtractionTask,
    FieldName,
    FieldPlan,
    FieldStatus,
    FieldValidationRequest,
    PageContextRequest,
    QuantityValue,
    SourceType,
    TaskPlan,
    TaskStatus,
    TextValue,
)
from tests.test_mcp_tools import make_backend, make_document


class SequenceToolModel(BaseChatModel):
    """Deterministic tool-calling model used without network access."""

    responses: list[AIMessage]
    observed_tool_names: list[str] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "sequence-tool-model"

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        del tool_choice, kwargs
        names: list[str] = []
        for tool in tools:
            if isinstance(tool, BaseTool):
                names.append(tool.name)
            elif isinstance(tool, dict):
                function = tool.get("function")
                if isinstance(function, dict) and isinstance(function.get("name"), str):
                    names.append(function["name"])
        self.observed_tool_names = names
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        del messages, stop, run_manager, kwargs
        if not self.responses:
            raise AssertionError("Fake model ran out of responses")
        return ChatResult(generations=[ChatGeneration(message=self.responses.pop(0))])


class FixedPlanner:
    def __init__(self, plan: TaskPlan) -> None:
        self._plan = plan

    def plan(self, task: ExtractionTask) -> TaskPlan:
        if task.task_id != self._plan.task_id:
            raise AssertionError("Unexpected task")
        return self._plan


def tool_call(name: str, arguments: dict[str, Any], call_id: str) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": arguments, "id": call_id, "type": "tool_call"}],
    )


def conversion_fixture() -> tuple[Any, Evidence, dict[str, Any]]:
    backend = make_backend()
    backend.ingest_document(make_document(), index_version="v1")
    chunk = backend.get_page_context(
        PageContextRequest(paper_id="paper-1", page=1, index_version="v1")
    ).chunks[0]
    evidence = Evidence(
        evidence_id="agent-evidence",
        paper_id="paper-1",
        chunk_id=chunk.chunk_id,
        page=1,
        source_type=SourceType.TEXT,
        evidence_text="87% conversion",
    )
    validation_arguments = {
        "paper_id": "paper-1",
        "field_name": "conversion",
        "value": {
            "kind": "quantity",
            "raw_value": "87%",
            "value": 87,
            "unit": "%",
        },
        "evidence": [evidence.model_dump(mode="json")],
        "confidence": 0.91,
    }
    return backend, evidence, validation_arguments


def validated_conversion(backend: Any, evidence: Evidence) -> dict[str, Any]:
    result = backend.validate_field(
        FieldValidationRequest(
            paper_id="paper-1",
            field_name=FieldName.CONVERSION,
            value=QuantityValue(raw_value="87%", value=87, unit="%"),
            evidence=[evidence],
            confidence=0.91,
            index_version="v1",
        )
    )
    assert result.validated_field is not None
    return result.validated_field.model_dump(mode="json")


def conversion_task_and_plan() -> tuple[ExtractionTask, FieldPlan, TaskPlan]:
    task = ExtractionTask(
        task_id="task-1",
        paper_id="paper-1",
        instruction="Extract conversion from the paper.",
        requested_fields=[FieldName.CONVERSION],
    )
    field_plan = FieldPlan(
        field_name=FieldName.CONVERSION,
        search_queries=["ethanol conversion", "conversion / %"],
        exact_terms=["conversion"],
        preferred_sources=[SourceType.TABLE, SourceType.TEXT],
    )
    catalyst_plan = FieldPlan(
        field_name=FieldName.CATALYST,
        search_queries=["catalyst material", "catalyst table"],
        exact_terms=["catalyst"],
        preferred_sources=[SourceType.TABLE, SourceType.TEXT],
    )
    plan = TaskPlan(
        task_id="task-1",
        paper_id="paper-1",
        field_plans=[catalyst_plan, field_plan],
    )
    return task, field_plan, plan


def catalyst_fixture(backend: Any) -> tuple[Evidence, dict[str, Any], dict[str, Any]]:
    chunk = backend.get_page_context(
        PageContextRequest(paper_id="paper-1", page=1, index_version="v1")
    ).chunks[0]
    evidence = Evidence(
        evidence_id="catalyst-evidence",
        paper_id="paper-1",
        chunk_id=chunk.chunk_id,
        page=1,
        source_type=SourceType.TEXT,
        evidence_text="Ru/C catalyst",
    )
    arguments = {
        "paper_id": "paper-1",
        "field_name": "catalyst",
        "value": {
            "kind": "text",
            "raw_value": "Ru/C",
            "normalized_value": "Ru/C",
        },
        "evidence": [evidence.model_dump(mode="json")],
        "confidence": 0.95,
    }
    validated = backend.validate_field(
        FieldValidationRequest(
            paper_id="paper-1",
            field_name=FieldName.CATALYST,
            value=TextValue(raw_value="Ru/C", normalized_value="Ru/C"),
            evidence=[evidence],
            confidence=0.95,
            index_version="v1",
        )
    )
    assert validated.validated_field is not None
    return evidence, arguments, validated.validated_field.model_dump(mode="json")


def happy_responses(validation_arguments: dict[str, Any], field: dict[str, Any]) -> list[AIMessage]:
    return [
        tool_call("inspect_document", {"paper_id": "paper-1"}, "inspect-1"),
        tool_call(
            "search_evidence",
            {"paper_id": "paper-1", "query": "ethanol conversion", "top_k": 5},
            "search-1",
        ),
        tool_call("validate_field", validation_arguments, "validate-1"),
        tool_call("submit_field", {"field": field}, "submit-1"),
    ]


def test_react_runner_accepts_only_mcp_validated_extracted_field() -> None:
    async def scenario() -> None:
        backend, evidence, validation_arguments = conversion_fixture()
        field = validated_conversion(backend, evidence)
        model = SequenceToolModel(responses=happy_responses(validation_arguments, field))
        task, field_plan, _ = conversion_task_and_plan()

        async with create_connected_server_and_client_session(
            create_mcp_server(backend)
        ) as session:
            await session.initialize()
            tools = await McpToolSet.from_session(session)
            result = await FieldReActRunner(model=model, tools=tools).extract(
                task=task,
                field_plan=field_plan,
            )

        assert result.field.status == FieldStatus.EXTRACTED
        assert result.field.value == QuantityValue(raw_value="87%", value=87, unit="%")
        assert result.tool_call_count == 3
        assert result.retrieval_rounds == 1
        assert result.index_version == "v1"
        assert set(model.observed_tool_names) == {
            "inspect_document",
            "search_evidence",
            "get_page_context",
            "get_table_context",
            "ocr_page",
            "validate_field",
            "submit_field",
        }

    asyncio.run(scenario())


def test_react_runner_rejects_cross_paper_call_and_requires_two_not_found_searches() -> None:
    async def scenario() -> None:
        backend, _, _ = conversion_fixture()
        task, field_plan, _ = conversion_task_and_plan()
        not_found = {
            "field_name": "conversion",
            "value": None,
            "status": "not_found",
            "evidence": [],
            "issues": ["No supported conversion evidence found"],
        }
        model = SequenceToolModel(
            responses=[
                tool_call("inspect_document", {"paper_id": "other-paper"}, "bad-id"),
                tool_call("inspect_document", {"paper_id": "paper-1"}, "inspect"),
                tool_call(
                    "search_evidence",
                    {"paper_id": "paper-1", "query": "conversion"},
                    "search-1",
                ),
                tool_call("submit_field", {"field": not_found}, "too-early"),
                tool_call(
                    "search_evidence",
                    {"paper_id": "paper-1", "query": "yield selectivity conversion table"},
                    "search-2",
                ),
                tool_call("submit_field", {"field": not_found}, "accepted"),
            ]
        )
        async with create_connected_server_and_client_session(
            create_mcp_server(backend)
        ) as session:
            await session.initialize()
            tools = await McpToolSet.from_session(session)
            result = await FieldReActRunner(model=model, tools=tools).extract(
                task=task,
                field_plan=field_plan,
            )

        assert result.field.status == FieldStatus.NOT_FOUND
        assert result.tool_call_count == 3
        assert result.retrieval_rounds == 2
        assert "identity_rejected:inspect_document" in result.events
        assert "submit_field_rejected" in result.events

    asyncio.run(scenario())


def test_react_runner_stops_at_tool_budget() -> None:
    async def scenario() -> None:
        backend, _, _ = conversion_fixture()
        task, field_plan, _ = conversion_task_and_plan()
        model = SequenceToolModel(
            responses=[
                tool_call("inspect_document", {"paper_id": "paper-1"}, "inspect"),
                tool_call(
                    "search_evidence",
                    {"paper_id": "paper-1", "query": "conversion"},
                    "over-budget",
                ),
            ]
        )
        async with create_connected_server_and_client_session(
            create_mcp_server(backend)
        ) as session:
            await session.initialize()
            tools = await McpToolSet.from_session(session)
            result = await FieldReActRunner(
                model=model,
                tools=tools,
                budget=ReActBudget(max_mcp_tool_calls=1, max_model_turns=3),
            ).extract(task=task, field_plan=field_plan)

        assert result.field.status == FieldStatus.EXTRACTION_FAILED
        assert result.tool_call_count == 1
        assert result.events[-1] == "budget_exhausted"

    asyncio.run(scenario())


def test_langgraph_runs_plan_react_and_coverage_to_completion() -> None:
    async def scenario() -> None:
        backend, evidence, validation_arguments = conversion_fixture()
        field = validated_conversion(backend, evidence)
        _, catalyst_arguments, catalyst_field = catalyst_fixture(backend)
        task, _, plan = conversion_task_and_plan()
        model = SequenceToolModel(
            responses=[
                tool_call("inspect_document", {"paper_id": "paper-1"}, "inspect-catalyst"),
                tool_call(
                    "search_evidence",
                    {"paper_id": "paper-1", "query": "catalyst material", "top_k": 5},
                    "search-catalyst",
                ),
                tool_call("validate_field", catalyst_arguments, "validate-catalyst"),
                tool_call("submit_field", {"field": catalyst_field}, "submit-catalyst"),
                tool_call(
                    "search_evidence",
                    {"paper_id": "paper-1", "query": "ethanol conversion", "top_k": 5},
                    "search-conversion",
                ),
                tool_call("validate_field", validation_arguments, "validate-conversion"),
                tool_call("submit_field", {"field": field}, "submit-conversion"),
            ]
        )

        async with create_connected_server_and_client_session(
            create_mcp_server(backend)
        ) as session:
            await session.initialize()
            tools = await McpToolSet.from_session(session)
            runner = FieldReActRunner(model=model, tools=tools)
            graph = ChemExtractAgentWorkflow(
                planner=FixedPlanner(plan),
                field_extractor=runner,
                tools=tools,
            ).compile()
            raw_state = await graph.ainvoke(AgentState(task=task))

        state = AgentState.model_validate(raw_state)
        assert state.status == TaskStatus.COMPLETED
        assert state.stop_reason == "all_required_fields_validated"
        assert state.index_version == "v1"
        assert state.tool_call_count == 5
        assert state.retrieval_round == 2
        assert state.experiment_anchor is not None
        assert state.extracted_fields[0].status == FieldStatus.EXTRACTED
        assert [event.step for event in state.trace] == [
            "analyze_task",
            "extract_field",
            "extract_record_field",
            "assess_coverage",
        ]

    asyncio.run(scenario())
