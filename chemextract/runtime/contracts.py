"""Serializable contracts for transient task execution state."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import Field

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.enums import TaskStatus


class QueueMessage(StrictSchema):
    """One at-least-once task delivery from the Redis stream."""

    message_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    paper_id: str = Field(min_length=1)
    enqueued_at: datetime


class TaskProgress(StrictSchema):
    """Small, frequently updated API projection of a running task."""

    task_id: str = Field(min_length=1)
    status: TaskStatus
    stage: str = Field(min_length=1)
    percent: int = Field(ge=0, le=100)
    message: str | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TaskLease(StrictSchema):
    """Ownership token required to refresh or release a task lock."""

    task_id: str = Field(min_length=1)
    token: str = Field(min_length=1)
