"""Bounded DeepSeek ReAct loop over allow-listed ChemExtract MCP tools."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from chemextract.agent.mcp_tools import McpToolSet
from chemextract.agent.prompts import REACT_SYSTEM_PROMPT, build_field_request
from chemextract.core.errors import AgentExecutionError
from chemextract.schemas import (
    ExperimentAnchor,
    ExtractedField,
    ExtractionTask,
    FieldPlan,
    FieldStatus,
    SourceType,
)
from chemextract.schemas.base import StrictSchema

_AGENT_MCP_TOOLS = {
    "inspect_document",
    "search_evidence",
    "get_page_context",
    "get_table_context",
    "ocr_page",
    "validate_field",
}
_SUBMIT_TOOL_NAME = "submit_field"


class FieldSubmission(StrictSchema):
    """Synthetic terminal tool used to return one typed field from ReAct."""

    field: ExtractedField


@dataclass(frozen=True, slots=True)
class ReActBudget:
    max_mcp_tool_calls: int = 8
    max_model_turns: int = 12
    minimum_searches_before_not_found: int = 2

    def __post_init__(self) -> None:
        if self.max_mcp_tool_calls < 1:
            raise ValueError("max_mcp_tool_calls must be positive")
        if self.max_model_turns < 1:
            raise ValueError("max_model_turns must be positive")
        if self.minimum_searches_before_not_found < 1:
            raise ValueError("minimum searches must be positive")


@dataclass(frozen=True, slots=True)
class FieldRunResult:
    field: ExtractedField
    tool_call_count: int
    retrieval_rounds: int
    index_version: str | None
    events: tuple[str, ...]


class FieldReActRunner:
    """Let the model choose evidence tools while code enforces identity and budgets."""

    def __init__(
        self,
        *,
        model: BaseChatModel,
        tools: McpToolSet,
        budget: ReActBudget | None = None,
    ) -> None:
        self._tools = tools
        self._budget = budget or ReActBudget()
        agent_tools = tools.select(_AGENT_MCP_TOOLS)
        self._bound_model = model.bind_tools([*agent_tools, _submit_tool_schema()])

    async def extract(
        self,
        *,
        task: ExtractionTask,
        field_plan: FieldPlan,
        index_version: str | None = None,
        anchor: ExperimentAnchor | None = None,
    ) -> FieldRunResult:
        messages: list[BaseMessage] = [
            SystemMessage(content=REACT_SYSTEM_PROMPT),
            HumanMessage(
                content=build_field_request(task=task, field_plan=field_plan, anchor=anchor)
            ),
        ]
        tool_calls = 0
        searches = 0
        inspected = anchor is not None
        current_version = index_version
        validated_fields: list[ExtractedField] = []
        events: list[str] = []

        for _ in range(self._budget.max_model_turns):
            raw_response = await self._bound_model.ainvoke(messages)
            if not isinstance(raw_response, AIMessage):
                raise AgentExecutionError("Tool-calling model returned a non-AI message")
            messages.append(raw_response)
            if not raw_response.tool_calls:
                messages.append(
                    HumanMessage(
                        content="Call one allowed tool or submit_field; prose is not final."
                    )
                )
                events.append("model_returned_no_tool_call")
                continue

            for call in raw_response.tool_calls:
                name = call["name"]
                arguments = call["args"]
                call_id = call["id"]
                if name == _SUBMIT_TOOL_NAME:
                    submission, error = _validate_submission(
                        arguments=arguments,
                        field_plan=field_plan,
                        validated_fields=validated_fields,
                        inspected=inspected,
                        searches=searches,
                        minimum_searches=self._budget.minimum_searches_before_not_found,
                    )
                    if submission is not None:
                        events.append(f"submitted:{submission.field.status.value}")
                        return FieldRunResult(
                            field=submission.field,
                            tool_call_count=tool_calls,
                            retrieval_rounds=searches,
                            index_version=current_version,
                            events=tuple(events),
                        )
                    messages.append(
                        ToolMessage(content=error, tool_call_id=call_id, name=name, status="error")
                    )
                    events.append("submit_field_rejected")
                    continue

                if name not in _AGENT_MCP_TOOLS:
                    messages.append(
                        ToolMessage(
                            content=f"Tool '{name}' is not allowed in field extraction.",
                            tool_call_id=call_id,
                            name=name,
                            status="error",
                        )
                    )
                    events.append(f"tool_rejected:{name}")
                    continue
                if tool_calls >= self._budget.max_mcp_tool_calls:
                    return _budget_failure(
                        field_plan=field_plan,
                        tool_calls=tool_calls,
                        searches=searches,
                        index_version=current_version,
                        events=events,
                    )

                safe_arguments, identity_error = _bind_tool_identity(
                    name=name,
                    arguments=arguments,
                    paper_id=task.paper_id,
                    index_version=current_version,
                    anchor=anchor,
                )
                if identity_error is not None:
                    messages.append(
                        ToolMessage(
                            content=identity_error,
                            tool_call_id=call_id,
                            name=name,
                            status="error",
                        )
                    )
                    events.append(f"identity_rejected:{name}")
                    continue

                try:
                    result = await self._tools.call_structured(name, safe_arguments)
                except (
                    Exception
                ) as error:  # Tool failures become observations for bounded recovery.
                    messages.append(
                        ToolMessage(
                            content=f"Tool failed: {type(error).__name__}: {error}",
                            tool_call_id=call_id,
                            name=name,
                            status="error",
                        )
                    )
                    tool_calls += 1
                    events.append(f"tool_failed:{name}")
                    continue

                tool_calls += 1
                if name == "search_evidence":
                    searches += 1
                if name == "inspect_document":
                    inspected = True
                if isinstance(result.get("index_version"), str):
                    current_version = result["index_version"]
                if name == "validate_field" and result.get("valid") is True:
                    validated = result.get("validated_field")
                    if isinstance(validated, dict):
                        validated_field = ExtractedField.model_validate(validated)
                        if anchor is not None and not any(
                            anchor.matches(evidence) for evidence in validated_field.evidence
                        ):
                            result = {
                                **result,
                                "valid": False,
                                "validated_field": None,
                                "issues": [
                                    *result.get("issues", []),
                                    "Evidence is outside the catalyst-established "
                                    "experiment anchor",
                                ],
                            }
                            events.append("anchor_rejected:validate_field")
                        else:
                            validated_fields.append(validated_field)
                messages.append(
                    ToolMessage(
                        content=json.dumps(result, ensure_ascii=False),
                        tool_call_id=call_id,
                        name=name,
                    )
                )
                events.append(f"tool_called:{name}")

        return _budget_failure(
            field_plan=field_plan,
            tool_calls=tool_calls,
            searches=searches,
            index_version=current_version,
            events=events,
        )


def _submit_tool_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": _SUBMIT_TOOL_NAME,
            "description": (
                "Submit the final typed result for the current field. Extracted values must "
                "exactly match a successful validate_field result."
            ),
            "parameters": FieldSubmission.model_json_schema(),
        },
    }


def _bind_tool_identity(
    *,
    name: str,
    arguments: dict[str, Any],
    paper_id: str,
    index_version: str | None,
    anchor: ExperimentAnchor | None = None,
) -> tuple[dict[str, Any], str | None]:
    supplied_paper = arguments.get("paper_id")
    if supplied_paper is not None and supplied_paper != paper_id:
        return arguments, "paper_id cannot be changed by the model"
    safe = {**arguments, "paper_id": paper_id}
    if index_version is not None and name != "inspect_document":
        supplied_version = safe.get("index_version")
        if supplied_version is not None and supplied_version != index_version:
            return arguments, "index_version cannot be changed by the model"
        safe["index_version"] = index_version
    if anchor is not None:
        if name == "search_evidence":
            safe["pages"] = anchor.pages
            if anchor.table_id is not None:
                safe["source_types"] = [SourceType.TABLE.value]
                safe["table_id"] = anchor.table_id
                safe["row_start"] = anchor.row_start
                safe["row_end"] = anchor.row_end
        elif name == "get_page_context":
            if anchor.table_id is not None:
                return arguments, "use table context for a table-anchored experiment"
            requested_page = safe.get("page")
            if requested_page not in anchor.pages:
                return arguments, "page context must stay inside the experiment anchor"
            safe["radius"] = 0
        elif name == "get_table_context":
            if anchor.table_id is None or safe.get("table_id") != anchor.table_id:
                return arguments, "table context must match the experiment anchor"
            safe["row_start"] = anchor.row_start
            safe["row_end"] = anchor.row_end
    return safe, None


def _validate_submission(
    *,
    arguments: dict[str, Any],
    field_plan: FieldPlan,
    validated_fields: list[ExtractedField],
    inspected: bool,
    searches: int,
    minimum_searches: int,
) -> tuple[FieldSubmission | None, str]:
    try:
        submission = FieldSubmission.model_validate(arguments)
    except ValidationError as error:
        return None, f"submit_field schema validation failed: {error.errors()[0]['msg']}"
    field = submission.field
    if field.field_name != field_plan.field_name:
        return None, "Submitted field_name does not match the current target field"
    if not inspected:
        return None, "inspect_document must succeed before submitting a field"
    if field.status == FieldStatus.EXTRACTED:
        if not any(field == validated for validated in validated_fields):
            return None, "Extracted field must exactly match a successful validate_field result"
    elif field.status == FieldStatus.NOT_FOUND:
        if searches < minimum_searches:
            return None, f"not_found requires at least {minimum_searches} evidence searches"
    elif field.status not in {FieldStatus.NEEDS_REVIEW, FieldStatus.EXTRACTION_FAILED}:
        return None, f"Status '{field.status.value}' is not valid for a supported target field"
    return submission, ""


def _budget_failure(
    *,
    field_plan: FieldPlan,
    tool_calls: int,
    searches: int,
    index_version: str | None,
    events: list[str],
) -> FieldRunResult:
    events.append("budget_exhausted")
    return FieldRunResult(
        field=ExtractedField(
            field_name=field_plan.field_name,
            status=FieldStatus.EXTRACTION_FAILED,
            issues=["ReAct tool or model-turn budget exhausted"],
            extractor="chemextract.agent.react",
        ),
        tool_call_count=tool_calls,
        retrieval_rounds=searches,
        index_version=index_version,
        events=tuple(events),
    )
