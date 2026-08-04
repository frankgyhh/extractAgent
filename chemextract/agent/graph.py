"""Deterministic LangGraph workflow surrounding the bounded ReAct extractor."""

from __future__ import annotations

import asyncio
from typing import Literal, Protocol, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from chemextract.agent.linking import build_catalyst_anchor
from chemextract.agent.mcp_tools import McpToolSet
from chemextract.agent.react import FieldReActRunner, FieldRunResult
from chemextract.schemas import (
    AgentState,
    AgentTraceEvent,
    CoverageAssessmentResult,
    ExperimentAnchor,
    ExtractedField,
    ExtractionTask,
    FieldName,
    FieldPlan,
    FieldStatus,
    TaskPlan,
    TaskStatus,
)


class ExtractionTaskPlanner(Protocol):
    def plan(self, task: ExtractionTask) -> TaskPlan: ...


class FieldExtractor(Protocol):
    async def extract(
        self,
        *,
        task: ExtractionTask,
        field_plan: FieldPlan,
        index_version: str | None = None,
        anchor: ExperimentAnchor | None = None,
    ) -> FieldRunResult: ...


class ChemExtractAgentWorkflow:
    """Compile the inspect/search/validate loop into an explicit state machine."""

    def __init__(
        self,
        *,
        planner: ExtractionTaskPlanner,
        field_extractor: FieldExtractor,
        tools: McpToolSet,
        max_parallel_fields: int = 3,
    ) -> None:
        if max_parallel_fields < 1:
            raise ValueError("max_parallel_fields must be positive")
        self._planner = planner
        self._field_extractor = field_extractor
        self._tools = tools
        self._max_parallel_fields = max_parallel_fields

    def compile(self) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:
        builder = StateGraph(AgentState)
        builder.add_node("analyze_task", self._analyze_task)
        builder.add_node("extract_field", self._extract_field)
        builder.add_node("extract_record_fields", self._extract_record_fields)
        builder.add_node("assess_coverage", self._assess_coverage)
        builder.add_edge(START, "analyze_task")
        builder.add_conditional_edges(
            "analyze_task",
            self._route_after_plan,
            {
                "extract": "extract_field",
                "extract_record": "extract_record_fields",
                "assess": "assess_coverage",
                "end": END,
            },
        )
        builder.add_conditional_edges(
            "extract_field",
            self._route_after_field,
            {"extract_record": "extract_record_fields", "assess": "assess_coverage", "end": END},
        )
        builder.add_edge("extract_record_fields", "assess_coverage")
        builder.add_edge("assess_coverage", END)
        return builder.compile()

    def _analyze_task(self, state: AgentState) -> dict[str, object]:
        try:
            plan = self._planner.plan(state.task)
        except Exception as error:
            return {
                "status": TaskStatus.FAILED,
                "error": f"Task planning failed: {type(error).__name__}: {error}",
                "stop_reason": "task_planning_failed",
                "trace": [
                    *state.trace,
                    AgentTraceEvent(step="analyze_task", detail="task planning failed"),
                ],
            }
        if not any(item.field_name == FieldName.CATALYST for item in plan.field_plans):
            return {
                "plan": plan,
                "status": TaskStatus.FAILED,
                "error": "Task plan is missing the mandatory catalyst identity field",
                "stop_reason": "mandatory_catalyst_plan_missing",
                "trace": [
                    *state.trace,
                    AgentTraceEvent(
                        step="analyze_task",
                        detail="mandatory catalyst field missing from plan",
                    ),
                ],
            }
        if plan.needs_clarification:
            status = TaskStatus.NEEDS_CLARIFICATION
            stop_reason = "user_clarification_required"
        elif not plan.field_plans:
            status = TaskStatus.UNSUPPORTED
            stop_reason = "no_supported_fields"
        else:
            status = TaskStatus.EXTRACTING
            stop_reason = None
        return {
            "plan": plan,
            "status": status,
            "stop_reason": stop_reason,
            "trace": [
                *state.trace,
                AgentTraceEvent(
                    step="analyze_task",
                    detail=f"planned {len(plan.field_plans)} supported fields",
                ),
            ],
        }

    @staticmethod
    def _route_after_plan(
        state: AgentState,
    ) -> Literal["extract", "extract_record", "assess", "end"]:
        if state.status != TaskStatus.EXTRACTING:
            return "end"
        plan = cast(TaskPlan, state.plan)
        completed = {field.field_name for field in state.extracted_fields}
        if plan.field_plans and all(item.field_name in completed for item in plan.field_plans):
            return "assess"
        if state.experiment_anchor is not None and FieldName.CATALYST in completed:
            return "extract_record"
        return "extract"

    async def _extract_field(self, state: AgentState) -> dict[str, object]:
        plan = cast(TaskPlan, state.plan)
        completed = {field.field_name for field in state.extracted_fields}
        field_plan = next(item for item in plan.field_plans if item.field_name not in completed)
        try:
            result = await self._field_extractor.extract(
                task=state.task,
                field_plan=field_plan,
                index_version=state.index_version,
                anchor=state.experiment_anchor,
            )
        except Exception as error:
            return {
                "current_field": field_plan.field_name,
                "status": TaskStatus.FAILED,
                "error": f"Field extraction failed: {type(error).__name__}: {error}",
                "stop_reason": "field_extraction_failed",
                "trace": [
                    *state.trace,
                    AgentTraceEvent(
                        step="extract_field",
                        detail=f"{field_plan.field_name.value}: execution failed",
                    ),
                ],
            }
        update: dict[str, object] = {
            "current_field": field_plan.field_name,
            "index_version": result.index_version,
            "extracted_fields": [*state.extracted_fields, result.field],
            "tool_call_count": state.tool_call_count + result.tool_call_count,
            "retrieval_round": state.retrieval_round + result.retrieval_rounds,
            "trace": [
                *state.trace,
                AgentTraceEvent(
                    step="extract_field",
                    detail=(
                        f"{field_plan.field_name.value}: {result.field.status.value}; "
                        f"tools={result.tool_call_count}, searches={result.retrieval_rounds}"
                    ),
                ),
            ],
        }
        if (
            field_plan.field_name == FieldName.CATALYST
            and result.field.status != FieldStatus.EXTRACTED
        ):
            update.update(
                {
                    "status": TaskStatus.NEEDS_CLARIFICATION,
                    "stop_reason": "catalyst_evidence_required",
                }
            )
        elif field_plan.field_name == FieldName.CATALYST:
            primary = sorted(
                result.field.evidence,
                key=lambda item: (
                    item.table_id is not None,
                    item.confidence if item.confidence is not None else 0.0,
                ),
                reverse=True,
            )[0]
            update["experiment_anchor"] = build_catalyst_anchor(
                primary,
                result.field.evidence,
            )
        return update

    @staticmethod
    def _route_after_field(state: AgentState) -> Literal["extract_record", "assess", "end"]:
        if state.status != TaskStatus.EXTRACTING:
            return "end"
        plan = cast(TaskPlan, state.plan)
        completed = {field.field_name for field in state.extracted_fields}
        if any(item.field_name not in completed for item in plan.field_plans):
            return "extract_record"
        return "assess"

    async def _extract_record_fields(self, state: AgentState) -> dict[str, object]:
        plan = cast(TaskPlan, state.plan)
        completed = {field.field_name for field in state.extracted_fields}
        remaining = [item for item in plan.field_plans if item.field_name not in completed]
        semaphore = asyncio.Semaphore(self._max_parallel_fields)

        async def extract_one(
            field_plan: FieldPlan,
        ) -> tuple[FieldPlan, FieldRunResult | Exception]:
            try:
                async with semaphore:
                    result = await self._field_extractor.extract(
                        task=state.task,
                        field_plan=field_plan,
                        index_version=state.index_version,
                        anchor=state.experiment_anchor,
                    )
                return field_plan, result
            except Exception as error:
                return field_plan, error

        outcomes = await asyncio.gather(*(extract_one(item) for item in remaining))
        extracted_fields = list(state.extracted_fields)
        trace = list(state.trace)
        tool_calls = state.tool_call_count
        retrieval_rounds = state.retrieval_round
        index_version = state.index_version
        for field_plan, outcome in outcomes:
            if isinstance(outcome, Exception):
                field = ExtractedField(
                    field_name=field_plan.field_name,
                    status=FieldStatus.EXTRACTION_FAILED,
                    issues=[f"{type(outcome).__name__}: {outcome}"],
                    extractor="chemextract.agent.react",
                )
                detail = f"{field_plan.field_name.value}: execution failed"
            else:
                field = outcome.field
                tool_calls += outcome.tool_call_count
                retrieval_rounds += outcome.retrieval_rounds
                index_version = outcome.index_version or index_version
                detail = (
                    f"{field_plan.field_name.value}: {field.status.value}; "
                    f"tools={outcome.tool_call_count}, searches={outcome.retrieval_rounds}"
                )
            extracted_fields.append(field)
            trace.append(AgentTraceEvent(step="extract_record_field", detail=detail))
        return {
            "current_field": None,
            "index_version": index_version,
            "extracted_fields": extracted_fields,
            "tool_call_count": tool_calls,
            "retrieval_round": retrieval_rounds,
            "trace": trace,
        }

    async def _assess_coverage(self, state: AgentState) -> dict[str, object]:
        plan = cast(TaskPlan, state.plan)
        required = [item.field_name for item in plan.field_plans]
        try:
            payload = await self._tools.call_structured(
                "assess_coverage",
                {
                    "paper_id": state.task.paper_id,
                    "required_fields": [item.value for item in required],
                    "extracted_fields": [
                        item.model_dump(mode="json") for item in state.extracted_fields
                    ],
                    "minimum_confidence": 0.5,
                },
            )
            coverage = CoverageAssessmentResult.model_validate(payload)
        except Exception as error:
            return {
                "status": TaskStatus.FAILED,
                "error": f"Coverage assessment failed: {type(error).__name__}: {error}",
                "stop_reason": "coverage_assessment_failed",
                "trace": [
                    *state.trace,
                    AgentTraceEvent(step="assess_coverage", detail="coverage tool failed"),
                ],
            }
        complete = coverage.complete and not plan.unsupported_fields
        status = TaskStatus.COMPLETED if complete else TaskStatus.COMPLETED_WITH_REVIEW
        return {
            "current_field": None,
            "status": status,
            "stop_reason": (
                "all_required_fields_validated" if complete else "coverage_requires_review"
            ),
            "trace": [
                *state.trace,
                AgentTraceEvent(
                    step="assess_coverage",
                    detail=(
                        f"coverage={coverage.coverage_ratio:.3f}; complete={str(complete).lower()}"
                    ),
                ),
            ],
        }


def build_workflow(
    *,
    planner: ExtractionTaskPlanner,
    field_runner: FieldReActRunner,
    tools: McpToolSet,
    max_parallel_fields: int = 3,
) -> CompiledStateGraph[AgentState, None, AgentState, AgentState]:
    """Convenience factory used by the worker composition root."""

    return ChemExtractAgentWorkflow(
        planner=planner,
        field_extractor=field_runner,
        tools=tools,
        max_parallel_fields=max_parallel_fields,
    ).compile()
