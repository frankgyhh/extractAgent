"""SQLAlchemy 2.0 models for durable ChemExtract business state."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Shared SQLAlchemy metadata root used by Alembic."""


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now, nullable=False
    )


class PaperRow(TimestampMixin, Base):
    __tablename__ = "papers"

    paper_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False)
    parse_status: Mapped[str] = mapped_column(String(32), nullable=False)
    index_version: Mapped[str | None] = mapped_column(String(80))
    warnings_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    parsed_document_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class DocumentChunkRow(TimestampMixin, Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        Index("ix_document_chunks_paper_version", "paper_id", "index_version"),
        Index("ix_document_chunks_paper_page", "paper_id", "first_page"),
    )

    chunk_id: Mapped[str] = mapped_column(String(191), primary_key=True)
    paper_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("papers.paper_id", ondelete="CASCADE"), nullable=False
    )
    index_version: Mapped[str] = mapped_column(String(80), nullable=False)
    first_page: Mapped[int] = mapped_column(Integer, nullable=False)
    pages_json: Mapped[list[int]] = mapped_column(JSON, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    section: Mapped[str | None] = mapped_column(String(255))
    table_id: Mapped[str | None] = mapped_column(String(191))
    block_ids_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    chunk_metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)


class ExtractionTaskRow(TimestampMixin, Base):
    __tablename__ = "extraction_tasks"
    __table_args__ = (Index("ix_extraction_tasks_paper_status", "paper_id", "status"),)

    task_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    paper_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("papers.paper_id", ondelete="RESTRICT"), nullable=False
    )
    instruction: Mapped[str] = mapped_column(Text, nullable=False)
    requested_fields_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    filters_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    plan_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    current_field: Mapped[str | None] = mapped_column(String(64))
    index_version: Mapped[str | None] = mapped_column(String(80))
    tool_call_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    retrieval_round: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stop_reason: Mapped[str | None] = mapped_column(String(255))
    error: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConversationSessionRow(TimestampMixin, Base):
    __tablename__ = "conversation_sessions"
    __table_args__ = (Index("ix_conversation_sessions_stage", "stage"),)

    session_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(String(120), default="新会话", nullable=False)
    stage: Mapped[str] = mapped_column(String(40), nullable=False)
    active_paper_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("papers.paper_id", ondelete="RESTRICT")
    )
    active_task_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("extraction_tasks.task_id", ondelete="RESTRICT")
    )
    draft_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    confirmed_plan_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)


class ConversationMessageRow(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        Index("ix_conversation_messages_session_created", "session_id", "created_at"),
    )

    message_id: Mapped[str] = mapped_column(String(191), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("conversation_sessions.session_id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(String(40))
    skill: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ExperimentRecordRow(TimestampMixin, Base):
    __tablename__ = "experiment_records"
    __table_args__ = (Index("ix_experiment_records_task", "task_id"),)

    experiment_id: Mapped[str] = mapped_column(String(191), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("extraction_tasks.task_id", ondelete="CASCADE"), nullable=False
    )
    paper_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("papers.paper_id", ondelete="RESTRICT"), nullable=False
    )
    experiment_label: Mapped[str | None] = mapped_column(String(255))
    confidence: Mapped[float | None] = mapped_column(Float)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    linked_local_record_ids_json: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False
    )


class ExtractedFieldRow(TimestampMixin, Base):
    __tablename__ = "extracted_fields"
    __table_args__ = (
        UniqueConstraint("experiment_id", "field_name", name="uq_field_experiment_name"),
        Index("ix_extracted_fields_experiment", "experiment_id"),
    )

    field_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    experiment_id: Mapped[str] = mapped_column(
        String(191),
        ForeignKey("experiment_records.experiment_id", ondelete="CASCADE"),
        nullable=False,
    )
    field_name: Mapped[str] = mapped_column(String(64), nullable=False)
    value_kind: Mapped[str | None] = mapped_column(String(32))
    raw_value: Mapped[str | None] = mapped_column(Text)
    value_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    extractor: Mapped[str | None] = mapped_column(String(255))
    issues_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)


class FieldEvidenceRow(TimestampMixin, Base):
    __tablename__ = "field_evidence"
    __table_args__ = (
        UniqueConstraint("field_id", "evidence_id", name="uq_evidence_field_business_id"),
        Index("ix_field_evidence_field", "field_id"),
        Index("ix_field_evidence_paper_page", "paper_id", "page"),
    )

    evidence_row_id: Mapped[str] = mapped_column(String(384), primary_key=True)
    evidence_id: Mapped[str] = mapped_column(String(191), nullable=False)
    field_id: Mapped[str] = mapped_column(
        String(255), ForeignKey("extracted_fields.field_id", ondelete="CASCADE"), nullable=False
    )
    paper_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("papers.paper_id", ondelete="RESTRICT"), nullable=False
    )
    chunk_id: Mapped[str] = mapped_column(
        String(191), ForeignKey("document_chunks.chunk_id", ondelete="RESTRICT"), nullable=False
    )
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    parser: Mapped[str | None] = mapped_column(String(128))
    table_id: Mapped[str | None] = mapped_column(String(191))
    bbox_json: Mapped[dict[str, float] | None] = mapped_column(JSON)


class AgentEventRow(Base):
    __tablename__ = "agent_events"
    __table_args__ = (
        UniqueConstraint("task_id", "sequence", name="uq_agent_event_task_sequence"),
        Index("ix_agent_events_task", "task_id"),
    )

    event_id: Mapped[str] = mapped_column(String(191), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("extraction_tasks.task_id", ondelete="CASCADE"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    step: Mapped[str] = mapped_column(String(128), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
