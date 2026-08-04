"""Public versioned HTTP request and response contracts."""

from __future__ import annotations

from pydantic import Field

from chemextract.conversation import (
    ConversationIntent,
    ConversationSessionSummary,
    ConversationStage,
    ConversationTurn,
    ExtractionRequestDraft,
)
from chemextract.schemas import (
    ExperimentRecord,
    FieldName,
    TaskFilter,
    TaskStatus,
)
from chemextract.schemas.base import StrictSchema


class PaperResponse(StrictSchema):
    paper_id: str
    file_name: str
    status: str
    page_count: int | None = None
    index_version: str | None = None
    warnings: list[str] = Field(default_factory=list)
    deduplicated: bool = False


class CreateTaskRequest(StrictSchema):
    paper_id: str = Field(min_length=1, max_length=128)
    instruction: str = Field(min_length=3, max_length=4000)
    requested_fields: list[FieldName] = Field(default_factory=list)
    filters: list[TaskFilter] = Field(default_factory=list)


class TaskAcceptedResponse(StrictSchema):
    task_id: str
    paper_id: str
    status: TaskStatus
    attempt_count: int = Field(default=0, ge=0)
    queue_message_id: str
    deduplicated: bool


class TaskStatusResponse(StrictSchema):
    task_id: str
    paper_id: str
    status: TaskStatus
    attempt_count: int = Field(default=0, ge=0)
    stage: str
    percent: int = Field(ge=0, le=100)
    message: str | None = None


class TaskResultsResponse(StrictSchema):
    task_id: str
    paper_id: str
    status: TaskStatus
    records: list[ExperimentRecord]


class HealthResponse(StrictSchema):
    status: str
    dependencies: dict[str, str] = Field(default_factory=dict)


class AgentMessageRequest(StrictSchema):
    session_id: str = Field(min_length=8, max_length=128)
    message_id: str = Field(min_length=8, max_length=128)
    message: str = Field(min_length=1, max_length=4000)
    paper_id: str | None = Field(default=None, min_length=1, max_length=128)
    task_id: str | None = Field(default=None, min_length=1, max_length=128)


class AgentMessageResponse(StrictSchema):
    session_id: str
    message_id: str
    intent: ConversationIntent
    skill: str
    reply: str
    task: TaskAcceptedResponse | None = None
    stage: ConversationStage
    plan: ExtractionRequestDraft | None = None
    suggestions: list[str] = Field(default_factory=list)


class ConversationSessionResponse(StrictSchema):
    session_id: str
    title: str
    stage: ConversationStage
    active_paper_id: str | None = None
    active_task_id: str | None = None
    plan: ExtractionRequestDraft | None = None
    messages: list[ConversationTurn] = Field(default_factory=list)


class ConversationSessionListResponse(StrictSchema):
    sessions: list[ConversationSessionSummary] = Field(default_factory=list)
