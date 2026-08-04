"""Serializable short- and long-term conversation memory contracts."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import Field

from chemextract.conversation.skills import ConversationIntent
from chemextract.schemas import FieldName, TaskFilter
from chemextract.schemas.base import StrictSchema

DEFAULT_CONVERSATION_TITLE = "新会话"


class ConversationRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class ConversationStage(StrEnum):
    IDLE = "idle"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    RUNNING = "running"
    RETRYABLE_FAILED = "retryable_failed"
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"


DEFAULT_EXTRACTION_FIELDS: tuple[FieldName, ...] = (
    FieldName.EXPERIMENT_LABEL,
    FieldName.REACTANT,
    FieldName.PRODUCT,
    FieldName.CATALYST,
    FieldName.CATALYST_CHARGE,
    FieldName.METAL_LOADING,
    FieldName.SOLVENT,
    FieldName.REACTION_TIME,
    FieldName.TEMPERATURE,
    FieldName.PRESSURE,
    FieldName.GAS_COMPOSITION,
    FieldName.FLOW_RATE,
    FieldName.YIELD,
    FieldName.CONVERSION,
    FieldName.SELECTIVITY,
)


class ExtractionRequestDraft(StrictSchema):
    """User-confirmable extraction request before a durable task is enqueued."""

    instruction: str = Field(min_length=1, max_length=4000)
    requested_fields: list[FieldName] = Field(min_length=1)
    filters: list[TaskFilter] = Field(default_factory=list)
    uses_default_fields: bool = False


class ConversationTurn(StrictSchema):
    message_id: str = Field(min_length=1, max_length=191)
    session_id: str = Field(min_length=8, max_length=128)
    role: ConversationRole
    content: str = Field(min_length=1, max_length=8000)
    intent: ConversationIntent | None = None
    skill: str | None = Field(default=None, max_length=128)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ConversationState(StrictSchema):
    """Redis projection used to understand and resume the active conversation."""

    session_id: str = Field(min_length=8, max_length=128)
    title: str = Field(default=DEFAULT_CONVERSATION_TITLE, min_length=1, max_length=120)
    stage: ConversationStage = ConversationStage.IDLE
    active_paper_id: str | None = Field(default=None, max_length=128)
    active_task_id: str | None = Field(default=None, max_length=128)
    draft: ExtractionRequestDraft | None = None
    last_confirmed_plan: ExtractionRequestDraft | None = None
    summary: str = Field(default="", max_length=8000)
    recent_messages: list[ConversationTurn] = Field(default_factory=list, max_length=20)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def with_turn(self, turn: ConversationTurn) -> ConversationState:
        """Return a copy retaining only the most recent bounded message window."""

        return self.model_copy(
            update={
                "recent_messages": [*self.recent_messages, turn][-20:],
                "updated_at": datetime.now(UTC),
            }
        )


class ConversationSessionSummary(StrictSchema):
    """Compact durable session projection for the conversation sidebar."""

    session_id: str = Field(min_length=8, max_length=128)
    title: str = Field(min_length=1, max_length=120)
    stage: ConversationStage
    active_paper_id: str | None = None
    active_task_id: str | None = None
    last_message: str = Field(default="", max_length=240)
    updated_at: datetime
