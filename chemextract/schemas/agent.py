"""Serializable LangGraph state and execution trace events."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import Field, model_validator

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.enums import TaskStatus
from chemextract.schemas.evidence import Evidence, ExtractedField
from chemextract.schemas.experiment import ExperimentAnchor
from chemextract.schemas.fields import FieldName
from chemextract.schemas.task import ExtractionTask, TaskPlan


class AgentTraceEvent(StrictSchema):
    step: str = Field(min_length=1)
    detail: str = Field(min_length=1)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AgentState(StrictSchema):
    task: ExtractionTask
    plan: TaskPlan | None = None
    status: TaskStatus = TaskStatus.QUEUED
    index_version: str | None = Field(default=None, min_length=1)
    current_field: FieldName | None = None
    experiment_anchor: ExperimentAnchor | None = None
    retrieved_evidence: list[Evidence] = Field(default_factory=list)
    extracted_fields: list[ExtractedField] = Field(default_factory=list)
    visited_chunk_ids: list[str] = Field(default_factory=list)
    tool_call_count: int = Field(default=0, ge=0)
    retrieval_round: int = Field(default=0, ge=0)
    stop_reason: str | None = None
    error: str | None = None
    trace: list[AgentTraceEvent] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_terminal_state(self) -> AgentState:
        if self.plan is not None and (
            self.plan.task_id != self.task.task_id or self.plan.paper_id != self.task.paper_id
        ):
            raise ValueError("Task plan identity does not match Agent task")
        if self.status == TaskStatus.FAILED and not self.error:
            raise ValueError("Failed Agent state requires an error message")
        return self
