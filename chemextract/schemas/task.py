"""User extraction requests and DeepSeek-generated task plans."""

from __future__ import annotations

from pydantic import Field, model_validator

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.enums import FilterOperator, SourceType, TaskStatus
from chemextract.schemas.fields import FieldName


class TaskFilter(StrictSchema):
    field_name: FieldName
    operator: FilterOperator
    value: str | float | int | bool | None = None
    min_value: float | None = None
    max_value: float | None = None

    @model_validator(mode="after")
    def validate_operator_arguments(self) -> TaskFilter:
        if self.operator in {FilterOperator.EQUALS, FilterOperator.CONTAINS}:
            if self.value is None:
                raise ValueError(f"{self.operator.value} filter requires value")
        elif self.operator == FilterOperator.EXISTS:
            if not isinstance(self.value, bool):
                raise ValueError("exists filter requires a boolean value")
        elif self.operator == FilterOperator.RANGE:
            if self.min_value is None and self.max_value is None:
                raise ValueError("range filter requires min_value or max_value")
            if (
                self.min_value is not None
                and self.max_value is not None
                and self.min_value > self.max_value
            ):
                raise ValueError("range filter min_value cannot exceed max_value")
        return self


class FieldPlan(StrictSchema):
    field_name: FieldName
    search_queries: list[str] = Field(min_length=1)
    exact_terms: list[str] = Field(default_factory=list)
    preferred_sources: list[SourceType] = Field(default_factory=list)


class ExtractionTask(StrictSchema):
    task_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    status: TaskStatus = TaskStatus.QUEUED
    attempt_count: int = Field(default=0, ge=0)
    requested_fields: list[FieldName] = Field(default_factory=list)
    filters: list[TaskFilter] = Field(default_factory=list)


class TaskPlan(StrictSchema):
    task_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    field_plans: list[FieldPlan] = Field(default_factory=list)
    filters: list[TaskFilter] = Field(default_factory=list)
    unsupported_fields: list[str] = Field(default_factory=list)
    needs_clarification: bool = False
    clarification_question: str | None = None

    @model_validator(mode="after")
    def validate_plan(self) -> TaskPlan:
        names = [plan.field_name for plan in self.field_plans]
        if len(names) != len(set(names)):
            raise ValueError("Task plan contains duplicate fields")
        if self.needs_clarification and not self.clarification_question:
            raise ValueError("A clarification question is required")
        if not self.needs_clarification and self.clarification_question:
            raise ValueError("clarification_question requires needs_clarification=true")
        if not self.field_plans and not self.unsupported_fields and not self.needs_clarification:
            raise ValueError("Task plan has no supported or unsupported fields")
        return self
