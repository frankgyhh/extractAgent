"""Async repository tests for durable papers, tasks, records, fields, and evidence."""

from __future__ import annotations

import asyncio
import os
import sqlite3
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.dialects import mysql
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.schema import CreateTable

from chemextract.conversation import (
    ConversationIntent,
    ConversationRole,
    ConversationStage,
    ConversationState,
    ConversationTurn,
    ExtractionRequestDraft,
)
from chemextract.core.errors import PersistenceError
from chemextract.database import (
    Base,
    PaperManifest,
    PaperUpload,
    SqlAlchemyRepository,
    create_database_engine,
    create_session_factory,
)
from chemextract.rag import DocumentChunker
from chemextract.schemas import (
    AgentState,
    AgentTraceEvent,
    Evidence,
    ExperimentRecord,
    ExtractedField,
    ExtractionTask,
    FieldName,
    FieldPlan,
    FieldStatus,
    QuantityValue,
    SourceType,
    TaskPlan,
    TaskStatus,
)
from tests.test_mcp_tools import make_document


def manifest(*, paper_id: str = "paper-1", file_sha256: str = "a" * 64) -> PaperManifest:
    return PaperManifest(
        paper_id=paper_id,
        file_name=f"{paper_id}.pdf",
        source_path=f"inputs/dev/{paper_id}.pdf",
        file_sha256=file_sha256,
        page_count=2,
        parse_status="completed",
        index_version="v1",
        warnings=[],
    )


def task() -> ExtractionTask:
    return ExtractionTask(
        task_id="task-1",
        paper_id="paper-1",
        instruction="Extract the conversion.",
        requested_fields=[FieldName.CONVERSION],
    )


def record(chunk_id: str, *, evidence_chunk_id: str | None = None) -> ExperimentRecord:
    evidence = Evidence(
        evidence_id="evidence-1",
        paper_id="paper-1",
        chunk_id=evidence_chunk_id or chunk_id,
        page=1,
        source_type=SourceType.TEXT,
        evidence_text="87% conversion",
    )
    return ExperimentRecord(
        experiment_id="experiment-1",
        paper_id="paper-1",
        experiment_label="Ru/C at 573 K",
        fields=[
            ExtractedField(
                field_name=FieldName.CONVERSION,
                value=QuantityValue(raw_value="87%", value=87, unit="%"),
                status=FieldStatus.EXTRACTED,
                evidence=[evidence],
                confidence=0.91,
                extractor="test",
            )
        ],
        confidence=0.91,
    )


def upload(*, paper_id: str = "paper-1", file_sha256: str = "a" * 64) -> PaperUpload:
    return PaperUpload(
        paper_id=paper_id,
        file_name=f"{paper_id}.pdf",
        source_path=f"inputs/dev/{paper_id}.pdf",
        file_sha256=file_sha256,
    )


async def repository_fixture() -> tuple[SqlAlchemyRepository, AsyncEngine]:
    engine = create_database_engine("sqlite+aiosqlite:///:memory:", pool_pre_ping=False)

    @event.listens_for(engine.sync_engine, "connect")
    def enable_sqlite_foreign_keys(dbapi_connection: object, _: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return SqlAlchemyRepository(create_session_factory(engine)), engine


def test_repository_round_trip_and_idempotent_task_creation() -> None:
    async def scenario() -> None:
        repository, engine = await repository_fixture()
        chunks = DocumentChunker().chunk(make_document().blocks)
        text_chunk = next(chunk for chunk in chunks if chunk.source_type == SourceType.TEXT)
        document = make_document()
        await repository.upsert_document(manifest(), chunks, document)
        assert (
            await repository.get_document_chunks(paper_id="paper-1", index_version="v1") == chunks
        )
        persisted = await repository.get_persisted_document("paper-1")
        assert persisted is not None
        assert persisted.document == document
        assert persisted.manifest == manifest()

        created = await repository.create_task(task())
        repeated = await repository.create_task(task())
        assert created is True
        assert repeated is False
        assert await repository.get_task("task-1") == task()

        plan = TaskPlan(
            task_id="task-1",
            paper_id="paper-1",
            field_plans=[
                FieldPlan(
                    field_name=FieldName.CONVERSION,
                    search_queries=["ethanol conversion"],
                )
            ],
        )
        state = AgentState(
            task=task(),
            plan=plan,
            status=TaskStatus.COMPLETED,
            index_version="v1",
            extracted_fields=record(text_chunk.chunk_id).fields,
            tool_call_count=4,
            retrieval_round=2,
            stop_reason="all_required_fields_validated",
            trace=[AgentTraceEvent(step="extract_field", detail="conversion: extracted")],
        )
        await repository.save_agent_state(state)
        await repository.save_experiment_records(
            task_id="task-1",
            records=[record(text_chunk.chunk_id)],
        )

        stored = await repository.get_experiment_records("task-1")
        assert stored == [record(text_chunk.chunk_id)]
        assert stored[0].fields[0].evidence[0].chunk_id == text_chunk.chunk_id
        await engine.dispose()

    asyncio.run(scenario())


def test_uploaded_paper_can_receive_a_task_before_parsing() -> None:
    async def scenario() -> None:
        repository, engine = await repository_fixture()
        assert await repository.register_paper_upload(upload()) is True
        assert await repository.register_paper_upload(upload()) is False
        assert await repository.get_paper_upload("paper-1") == upload()
        assert await repository.get_persisted_document("paper-1") is None
        assert await repository.create_task(task()) is True
        assert await repository.get_task("task-1") == task()
        await engine.dispose()

    asyncio.run(scenario())


def test_conversation_state_and_messages_are_durable() -> None:
    async def scenario() -> None:
        repository, engine = await repository_fixture()
        await repository.register_paper_upload(upload())
        state = ConversationState(
            session_id="session-durable-0001",
            title="催化剂和产率抽取",
            stage=ConversationStage.AWAITING_CONFIRMATION,
            active_paper_id="paper-1",
            draft=ExtractionRequestDraft(
                instruction="提取催化剂和产率",
                requested_fields=[FieldName.CATALYST, FieldName.YIELD],
            ),
            last_confirmed_plan=ExtractionRequestDraft(
                instruction="提取催化剂和产率",
                requested_fields=[FieldName.CATALYST, FieldName.YIELD],
            ),
        )
        user_turn = ConversationTurn(
            message_id="message-durable-0001",
            session_id=state.session_id,
            role=ConversationRole.USER,
            content="提取催化剂和产率",
            intent=ConversationIntent.EXTRACTION,
        )
        assistant_turn = ConversationTurn(
            message_id="reply-message-durable-0001",
            session_id=state.session_id,
            role=ConversationRole.ASSISTANT,
            content="请确认抽取计划",
            intent=ConversationIntent.EXTRACTION,
            skill="extraction_plan",
        )

        await repository.save_conversation_state(state)
        assert await repository.append_conversation_message(user_turn) is True
        assert await repository.append_conversation_message(assistant_turn) is True
        assert await repository.append_conversation_message(user_turn) is False

        restored = await repository.get_conversation_state(state.session_id)
        assert restored is not None
        assert restored.title == state.title
        assert restored.draft == state.draft
        assert restored.last_confirmed_plan == state.last_confirmed_plan
        assert restored.recent_messages == [user_turn, assistant_turn]
        assert await repository.list_conversation_messages(state.session_id) == [
            user_turn,
            assistant_turn,
        ]
        summaries = await repository.list_conversation_sessions()
        assert len(summaries) == 1
        assert summaries[0].session_id == state.session_id
        assert summaries[0].title == state.title
        assert summaries[0].last_message == assistant_turn.content
        await engine.dispose()

    asyncio.run(scenario())


def test_failed_task_can_be_atomically_prepared_for_retry() -> None:
    async def scenario() -> None:
        repository, engine = await repository_fixture()
        await repository.register_paper_upload(upload())
        await repository.create_task(task())
        await repository.save_agent_state(
            AgentState(
                task=task(),
                status=TaskStatus.FAILED,
                error="document chunking failed",
                stop_reason="unhandled_error",
                tool_call_count=2,
                retrieval_round=1,
            )
        )

        retried = await repository.prepare_task_retry("task-1")
        repeated = await repository.prepare_task_retry("task-1")

        assert retried.status == TaskStatus.QUEUED
        assert retried.attempt_count == 1
        assert repeated == retried
        assert retried.instruction == task().instruction
        assert retried.requested_fields == task().requested_fields
        await engine.dispose()

    asyncio.run(scenario())


def test_hash_collision_and_conflicting_task_identity_are_rejected() -> None:
    async def scenario() -> None:
        repository, engine = await repository_fixture()
        chunks = DocumentChunker().chunk(make_document().blocks)
        await repository.upsert_document(manifest(), chunks, make_document())
        await repository.create_task(task())

        foreign_chunks = [
            chunk.model_copy(
                update={
                    "chunk_id": chunk.chunk_id.replace("paper-1", "paper-2"),
                    "paper_id": "paper-2",
                }
            )
            for chunk in chunks
        ]
        try:
            await repository.upsert_document(
                manifest(paper_id="paper-2", file_sha256="a" * 64),
                foreign_chunks,
                make_document().model_copy(update={"paper_id": "paper-2"}),
            )
        except PersistenceError:
            pass
        else:
            raise AssertionError("Duplicate PDF hash was accepted")

        conflicting = task().model_copy(update={"instruction": "Different instruction"})
        try:
            await repository.create_task(conflicting)
        except PersistenceError:
            pass
        else:
            raise AssertionError("Conflicting task identity was accepted")
        assert await repository.get_task("task-1") == task()
        await engine.dispose()

    asyncio.run(scenario())


def test_result_replacement_rolls_back_if_evidence_chunk_is_missing() -> None:
    async def scenario() -> None:
        repository, engine = await repository_fixture()
        chunks = DocumentChunker().chunk(make_document().blocks)
        text_chunk = next(chunk for chunk in chunks if chunk.source_type == SourceType.TEXT)
        await repository.upsert_document(manifest(), chunks, make_document())
        await repository.create_task(task())
        valid = record(text_chunk.chunk_id)
        await repository.save_experiment_records(task_id="task-1", records=[valid])

        try:
            await repository.save_experiment_records(
                task_id="task-1",
                records=[record(text_chunk.chunk_id, evidence_chunk_id="missing-chunk")],
            )
        except PersistenceError:
            pass
        else:
            raise AssertionError("Broken evidence foreign key was accepted")

        assert await repository.get_experiment_records("task-1") == [valid]
        await engine.dispose()

    asyncio.run(scenario())


def test_all_models_compile_for_mysql_dialect() -> None:
    statements = {
        table.name: str(CreateTable(table).compile(dialect=mysql.dialect()))
        for table in Base.metadata.sorted_tables
    }

    assert set(statements) == {
        "agent_events",
        "conversation_messages",
        "conversation_sessions",
        "document_chunks",
        "experiment_records",
        "extracted_fields",
        "extraction_tasks",
        "field_evidence",
        "papers",
    }
    assert "JSON" in statements["document_chunks"]
    assert "FOREIGN KEY(chunk_id) REFERENCES document_chunks" in statements["field_evidence"]


def test_alembic_upgrade_and_downgrade() -> None:
    database_path = Path("data/.alembic-test.db").resolve()
    database_path.unlink(missing_ok=True)
    database_url = f"sqlite+aiosqlite:///{database_path.as_posix()}"
    config = Config("alembic.ini")

    with patch.dict(os.environ, {"CHEMEXTRACT_DATABASE_URL": database_url}):
        command.upgrade(config, "head")
        with sqlite3.connect(database_path) as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
        assert {
            "agent_events",
            "document_chunks",
            "experiment_records",
            "extracted_fields",
            "extraction_tasks",
            "field_evidence",
            "papers",
        }.issubset(tables)

        command.downgrade(config, "base")
        with sqlite3.connect(database_path) as connection:
            remaining = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
        assert remaining == {"alembic_version"}
