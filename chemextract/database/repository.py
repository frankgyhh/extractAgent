"""Transactional SQLAlchemy repository for papers, tasks, results, and evidence."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from chemextract.conversation import (
    DEFAULT_CONVERSATION_TITLE,
    ConversationIntent,
    ConversationRole,
    ConversationSessionSummary,
    ConversationStage,
    ConversationState,
    ConversationTurn,
    ExtractionRequestDraft,
)
from chemextract.core.errors import PersistenceConflictError, PersistenceError
from chemextract.database.contracts import PaperManifest, PaperUpload, PersistedDocument
from chemextract.database.models import (
    AgentEventRow,
    ConversationMessageRow,
    ConversationSessionRow,
    DocumentChunkRow,
    ExperimentRecordRow,
    ExtractedFieldRow,
    ExtractionTaskRow,
    FieldEvidenceRow,
    PaperRow,
)
from chemextract.database.session import transactional_session
from chemextract.schemas import (
    AgentState,
    DocumentChunk,
    Evidence,
    ExperimentRecord,
    ExtractedField,
    ExtractionTask,
    FieldName,
    ParsedDocument,
    SourceType,
    TaskFilter,
    TaskStatus,
)

_TERMINAL_TASK_STATUSES = {
    TaskStatus.COMPLETED,
    TaskStatus.COMPLETED_WITH_REVIEW,
    TaskStatus.NEEDS_CLARIFICATION,
    TaskStatus.UNSUPPORTED,
    TaskStatus.FAILED,
}


class SqlAlchemyRepository:
    """Expose use-case-sized transactions instead of leaking ORM sessions upward."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def ping(self) -> None:
        """Fail fast when the durable store is unavailable."""

        try:
            async with self._session_factory() as session:
                await session.execute(select(1))
        except SQLAlchemyError as error:
            raise PersistenceError("Could not ping database") from error

    async def register_paper_upload(self, upload: PaperUpload) -> bool:
        """Register an immutable file identity before parsing or task creation."""

        async with transactional_session(self._session_factory) as session:
            hash_owner = await session.scalar(
                select(PaperRow).where(PaperRow.file_sha256 == upload.file_sha256)
            )
            if hash_owner is not None:
                if hash_owner.paper_id == upload.paper_id and _upload_identity(
                    hash_owner
                ) == upload.model_dump(mode="json"):
                    return False
                raise PersistenceConflictError(
                    f"PDF hash already belongs to paper '{hash_owner.paper_id}'"
                )
            existing = await session.get(PaperRow, upload.paper_id)
            if existing is not None:
                if _upload_identity(existing) == upload.model_dump(mode="json"):
                    return False
                raise PersistenceConflictError(
                    f"Paper ID '{upload.paper_id}' has conflicting content"
                )
            session.add(
                PaperRow(
                    paper_id=upload.paper_id,
                    file_name=upload.file_name,
                    source_path=upload.source_path,
                    file_sha256=upload.file_sha256,
                    page_count=0,
                    parse_status="uploaded",
                    index_version=None,
                    warnings_json=[],
                    parsed_document_json=None,
                )
            )
        return True

    async def get_paper_upload(self, paper_id: str) -> PaperUpload | None:
        async with self._session_factory() as session:
            row = await session.get(PaperRow, paper_id)
            return PaperUpload.model_validate(_upload_identity(row)) if row is not None else None

    async def upsert_document(
        self,
        manifest: PaperManifest,
        chunks: list[DocumentChunk],
        document: ParsedDocument,
    ) -> None:
        if not chunks:
            raise PersistenceError("A persisted paper requires at least one chunk")
        if any(chunk.paper_id != manifest.paper_id for chunk in chunks):
            raise PersistenceError("A document chunk belongs to another paper")
        chunk_ids = [chunk.chunk_id for chunk in chunks]
        if len(chunk_ids) != len(set(chunk_ids)):
            raise PersistenceError("Document chunk IDs must be unique")
        if document.paper_id != manifest.paper_id:
            raise PersistenceError("Parsed document belongs to another paper")
        if document.page_count != manifest.page_count:
            raise PersistenceError("Parsed document page count differs from its manifest")
        if document.source_path != manifest.source_path:
            raise PersistenceError("Parsed document source path differs from its manifest")

        async with transactional_session(self._session_factory) as session:
            hash_owner = await session.scalar(
                select(PaperRow).where(PaperRow.file_sha256 == manifest.file_sha256)
            )
            if hash_owner is not None and hash_owner.paper_id != manifest.paper_id:
                raise PersistenceError(f"PDF hash already belongs to paper '{hash_owner.paper_id}'")
            paper = await session.get(PaperRow, manifest.paper_id)
            if paper is None:
                paper = PaperRow(
                    paper_id=manifest.paper_id,
                    file_name=manifest.file_name,
                    source_path=manifest.source_path,
                    file_sha256=manifest.file_sha256,
                    page_count=manifest.page_count,
                    parse_status=manifest.parse_status,
                    index_version=manifest.index_version,
                    warnings_json=manifest.warnings,
                    parsed_document_json=document.model_dump(mode="json"),
                )
                session.add(paper)
            else:
                manifest_upload = {
                    "paper_id": manifest.paper_id,
                    "file_name": manifest.file_name,
                    "source_path": manifest.source_path,
                    "file_sha256": manifest.file_sha256,
                }
                if _upload_identity(paper) != manifest_upload:
                    raise PersistenceError("Parsed document differs from its registered upload")
                paper.file_name = manifest.file_name
                paper.source_path = manifest.source_path
                paper.file_sha256 = manifest.file_sha256
                paper.page_count = manifest.page_count
                paper.parse_status = manifest.parse_status
                paper.index_version = manifest.index_version
                paper.warnings_json = manifest.warnings
                paper.parsed_document_json = document.model_dump(mode="json")

            # No ORM relationships are declared intentionally, so make the
            # parent row visible before child chunk foreign keys are checked.
            await session.flush()
            for chunk in chunks:
                row = await session.get(DocumentChunkRow, chunk.chunk_id)
                values = _chunk_values(chunk, manifest.index_version)
                if row is None:
                    session.add(DocumentChunkRow(**values))
                else:
                    if row.paper_id != manifest.paper_id:
                        raise PersistenceError("Chunk ID collision across papers")
                    for name, value in values.items():
                        setattr(row, name, value)

    async def get_persisted_document(self, paper_id: str) -> PersistedDocument | None:
        async with self._session_factory() as session:
            row = await session.get(PaperRow, paper_id)
            if row is None or row.parsed_document_json is None or row.index_version is None:
                return None
            upload = PaperUpload.model_validate(_upload_identity(row))
            manifest = PaperManifest(
                **upload.model_dump(mode="json"),
                page_count=row.page_count,
                parse_status=row.parse_status,
                index_version=row.index_version,
                warnings=row.warnings_json,
            )
            return PersistedDocument(
                upload=upload,
                manifest=manifest,
                document=ParsedDocument.model_validate(row.parsed_document_json),
            )

    async def get_document_chunks(
        self,
        *,
        paper_id: str,
        index_version: str,
    ) -> list[DocumentChunk]:
        async with self._session_factory() as session:
            rows = list(
                await session.scalars(
                    select(DocumentChunkRow)
                    .where(
                        DocumentChunkRow.paper_id == paper_id,
                        DocumentChunkRow.index_version == index_version,
                    )
                    .order_by(DocumentChunkRow.first_page, DocumentChunkRow.chunk_id)
                )
            )
        return [_chunk_from_row(row) for row in rows]

    async def create_task(self, task: ExtractionTask) -> bool:
        async with transactional_session(self._session_factory) as session:
            if await session.get(PaperRow, task.paper_id) is None:
                raise PersistenceError(f"Paper '{task.paper_id}' is not registered")
            existing = await session.get(ExtractionTaskRow, task.task_id)
            if existing is not None:
                if _task_identity(existing) == _domain_task_identity(task):
                    return False
                raise PersistenceConflictError(f"Task ID '{task.task_id}' has conflicting content")
            session.add(
                ExtractionTaskRow(
                    task_id=task.task_id,
                    paper_id=task.paper_id,
                    instruction=task.instruction,
                    requested_fields_json=[item.value for item in task.requested_fields],
                    filters_json=[item.model_dump(mode="json") for item in task.filters],
                    status=task.status.value,
                    attempt_count=task.attempt_count,
                )
            )
        return True

    async def get_task(self, task_id: str) -> ExtractionTask | None:
        async with self._session_factory() as session:
            row = await session.get(ExtractionTaskRow, task_id)
            if row is None:
                return None
            return _task_from_row(row)

    async def prepare_task_retry(self, task_id: str) -> ExtractionTask:
        """Atomically reset one failed task while preserving its original request."""

        async with transactional_session(self._session_factory) as session:
            row = await session.scalar(
                select(ExtractionTaskRow)
                .where(ExtractionTaskRow.task_id == task_id)
                .with_for_update()
            )
            if row is None:
                raise PersistenceError(f"Task '{task_id}' is not registered")
            status = TaskStatus(row.status)
            if status == TaskStatus.FAILED:
                row.status = TaskStatus.QUEUED.value
                row.attempt_count += 1
                row.plan_json = None
                row.current_field = None
                row.index_version = None
                row.tool_call_count = 0
                row.retrieval_round = 0
                row.stop_reason = None
                row.error = None
                row.completed_at = None
            elif status != TaskStatus.QUEUED or row.attempt_count == 0:
                raise PersistenceConflictError(
                    f"Task '{task_id}' cannot be retried from status '{status.value}'"
                )
            return _task_from_row(row)

    async def save_conversation_state(self, state: ConversationState) -> None:
        """Upsert the durable conversation projection without duplicating messages."""

        async with transactional_session(self._session_factory) as session:
            row = await session.get(ConversationSessionRow, state.session_id)
            values = {
                "title": state.title,
                "stage": state.stage.value,
                "active_paper_id": state.active_paper_id,
                "active_task_id": state.active_task_id,
                "draft_json": state.draft.model_dump(mode="json") if state.draft else None,
                "confirmed_plan_json": (
                    state.last_confirmed_plan.model_dump(mode="json")
                    if state.last_confirmed_plan
                    else None
                ),
                "summary": state.summary,
                "updated_at": state.updated_at,
            }
            if row is None:
                session.add(ConversationSessionRow(session_id=state.session_id, **values))
            else:
                for name, value in values.items():
                    setattr(row, name, value)

    async def get_conversation_state(self, session_id: str) -> ConversationState | None:
        async with self._session_factory() as session:
            row = await session.get(ConversationSessionRow, session_id)
            if row is None:
                return None
            message_rows = list(
                await session.scalars(
                    select(ConversationMessageRow)
                    .where(ConversationMessageRow.session_id == session_id)
                    .order_by(ConversationMessageRow.created_at.desc())
                    .limit(20)
                )
            )
            return ConversationState(
                session_id=row.session_id,
                title=(
                    _conversation_title(row.title, message_rows)
                    if row.title == DEFAULT_CONVERSATION_TITLE
                    else row.title
                ),
                stage=ConversationStage(row.stage),
                active_paper_id=row.active_paper_id,
                active_task_id=row.active_task_id,
                draft=(
                    ExtractionRequestDraft.model_validate(row.draft_json)
                    if row.draft_json is not None
                    else None
                ),
                last_confirmed_plan=(
                    ExtractionRequestDraft.model_validate(row.confirmed_plan_json)
                    if row.confirmed_plan_json is not None
                    else None
                ),
                summary=row.summary,
                recent_messages=[_conversation_turn(item) for item in reversed(message_rows)],
                updated_at=row.updated_at,
            )

    async def list_conversation_sessions(
        self,
        *,
        limit: int = 50,
    ) -> list[ConversationSessionSummary]:
        """Return recent durable sessions for the local single-user workspace."""

        async with self._session_factory() as session:
            last_message = (
                select(ConversationMessageRow.content)
                .where(ConversationMessageRow.session_id == ConversationSessionRow.session_id)
                .order_by(
                    ConversationMessageRow.created_at.desc(),
                    ConversationMessageRow.message_id.desc(),
                )
                .limit(1)
                .correlate(ConversationSessionRow)
                .scalar_subquery()
            )
            first_user_message = (
                select(ConversationMessageRow.content)
                .where(
                    ConversationMessageRow.session_id == ConversationSessionRow.session_id,
                    ConversationMessageRow.role == ConversationRole.USER.value,
                )
                .order_by(
                    ConversationMessageRow.created_at,
                    ConversationMessageRow.message_id,
                )
                .limit(1)
                .correlate(ConversationSessionRow)
                .scalar_subquery()
            )
            result = await session.execute(
                select(ConversationSessionRow)
                .add_columns(ExtractionTaskRow.status, last_message, first_user_message)
                .outerjoin(
                    ExtractionTaskRow,
                    ConversationSessionRow.active_task_id == ExtractionTaskRow.task_id,
                )
                .order_by(ConversationSessionRow.updated_at.desc())
                .limit(limit)
            )
            session_results = list(result.all())
            rows = [result[0] for result in session_results]
            if not rows:
                return []
            task_statuses = {result[0].session_id: result[1] for result in session_results}
            last_messages = {result[0].session_id: result[2] for result in session_results}
            first_user_messages = {result[0].session_id: result[3] for result in session_results}
        return [
            ConversationSessionSummary(
                session_id=row.session_id,
                title=(
                    _title_from_text(first_user_messages[row.session_id])
                    if row.title == DEFAULT_CONVERSATION_TITLE
                    and first_user_messages[row.session_id]
                    else row.title
                ),
                stage=_effective_conversation_stage(row.stage, task_statuses[row.session_id]),
                active_paper_id=row.active_paper_id,
                active_task_id=row.active_task_id,
                last_message=(
                    _preview_text(last_messages[row.session_id])
                    if last_messages[row.session_id]
                    else ""
                ),
                updated_at=_aware_datetime(row.updated_at),
            )
            for row in rows
        ]

    async def append_conversation_message(self, turn: ConversationTurn) -> bool:
        async with transactional_session(self._session_factory) as session:
            if await session.get(ConversationSessionRow, turn.session_id) is None:
                raise PersistenceError(f"Conversation '{turn.session_id}' is not registered")
            existing = await session.get(ConversationMessageRow, turn.message_id)
            if existing is not None:
                if _conversation_identity(_conversation_turn(existing)) == _conversation_identity(
                    turn
                ):
                    return False
                raise PersistenceConflictError(
                    f"Message ID '{turn.message_id}' has conflicting content"
                )
            session.add(
                ConversationMessageRow(
                    message_id=turn.message_id,
                    session_id=turn.session_id,
                    role=turn.role.value,
                    content=turn.content,
                    intent=turn.intent.value if turn.intent is not None else None,
                    skill=turn.skill,
                    created_at=turn.created_at,
                )
            )
        return True

    async def list_conversation_messages(self, session_id: str) -> list[ConversationTurn]:
        async with self._session_factory() as session:
            rows = list(
                await session.scalars(
                    select(ConversationMessageRow)
                    .where(ConversationMessageRow.session_id == session_id)
                    .order_by(ConversationMessageRow.created_at, ConversationMessageRow.message_id)
                )
            )
        return [_conversation_turn(row) for row in rows]

    async def save_agent_state(self, state: AgentState) -> None:
        async with transactional_session(self._session_factory) as session:
            row = await session.get(ExtractionTaskRow, state.task.task_id)
            if row is None:
                raise PersistenceError(f"Task '{state.task.task_id}' is not registered")
            if row.paper_id != state.task.paper_id:
                raise PersistenceError("Agent state belongs to another paper")
            row.plan_json = state.plan.model_dump(mode="json") if state.plan is not None else None
            row.status = state.status.value
            row.current_field = state.current_field.value if state.current_field else None
            row.index_version = state.index_version
            row.tool_call_count = state.tool_call_count
            row.retrieval_round = state.retrieval_round
            row.stop_reason = state.stop_reason
            row.error = state.error
            row.completed_at = (
                datetime.now(UTC) if state.status in _TERMINAL_TASK_STATUSES else None
            )
            await session.execute(
                delete(AgentEventRow).where(AgentEventRow.task_id == state.task.task_id)
            )
            session.add_all(
                [
                    AgentEventRow(
                        event_id=f"{state.task.task_id}:{sequence}",
                        task_id=state.task.task_id,
                        sequence=sequence,
                        step=event.step,
                        detail=event.detail,
                        created_at=event.created_at,
                    )
                    for sequence, event in enumerate(state.trace)
                ]
            )

    async def save_experiment_records(
        self,
        *,
        task_id: str,
        records: list[ExperimentRecord],
    ) -> None:
        async with transactional_session(self._session_factory) as session:
            task = await session.get(ExtractionTaskRow, task_id)
            if task is None:
                raise PersistenceError(f"Task '{task_id}' is not registered")
            if any(record.paper_id != task.paper_id for record in records):
                raise PersistenceError("An experiment record belongs to another paper")
            record_ids = [record.experiment_id for record in records]
            if len(record_ids) != len(set(record_ids)):
                raise PersistenceError("Experiment IDs must be unique within a task")
            await session.execute(
                delete(ExperimentRecordRow).where(ExperimentRecordRow.task_id == task_id)
            )
            await session.flush()
            for record in records:
                await self._add_record(session, task_id, record)

    async def get_experiment_records(self, task_id: str) -> list[ExperimentRecord]:
        async with self._session_factory() as session:
            record_rows = list(
                await session.scalars(
                    select(ExperimentRecordRow)
                    .where(ExperimentRecordRow.task_id == task_id)
                    .order_by(ExperimentRecordRow.experiment_id)
                )
            )
            records: list[ExperimentRecord] = []
            for record_row in record_rows:
                field_rows = list(
                    await session.scalars(
                        select(ExtractedFieldRow)
                        .where(ExtractedFieldRow.experiment_id == record_row.experiment_id)
                        .order_by(ExtractedFieldRow.field_name)
                    )
                )
                fields = [await _field_from_row(session, row) for row in field_rows]
                records.append(
                    ExperimentRecord(
                        experiment_id=record_row.experiment_id,
                        paper_id=record_row.paper_id,
                        experiment_label=record_row.experiment_label,
                        fields=fields,
                        linked_local_record_ids=record_row.linked_local_record_ids_json,
                        confidence=record_row.confidence,
                        needs_review=record_row.needs_review,
                    )
                )
            return records

    @staticmethod
    async def _add_record(
        session: AsyncSession,
        task_id: str,
        record: ExperimentRecord,
    ) -> None:
        session.add(
            ExperimentRecordRow(
                experiment_id=record.experiment_id,
                task_id=task_id,
                paper_id=record.paper_id,
                experiment_label=record.experiment_label,
                confidence=record.confidence,
                needs_review=record.needs_review,
                linked_local_record_ids_json=record.linked_local_record_ids,
            )
        )
        await session.flush()
        for field in record.fields:
            field_id = f"{record.experiment_id}:{field.field_name.value}"
            value_json = field.value.model_dump(mode="json") if field.value is not None else None
            session.add(
                ExtractedFieldRow(
                    field_id=field_id,
                    experiment_id=record.experiment_id,
                    field_name=field.field_name.value,
                    value_kind=field.value.kind if field.value is not None else None,
                    raw_value=field.value.raw_value if field.value is not None else None,
                    value_json=value_json,
                    status=field.status.value,
                    confidence=field.confidence,
                    extractor=field.extractor,
                    issues_json=field.issues,
                )
            )
            await session.flush()
            for evidence in field.evidence:
                session.add(_evidence_row(field_id, evidence))


def _chunk_values(chunk: DocumentChunk, index_version: str) -> dict[str, object]:
    return {
        "chunk_id": chunk.chunk_id,
        "paper_id": chunk.paper_id,
        "index_version": index_version,
        "first_page": min(chunk.pages),
        "pages_json": chunk.pages,
        "source_type": chunk.source_type.value,
        "content": chunk.content,
        "section": chunk.section,
        "table_id": chunk.table_id,
        "block_ids_json": chunk.block_ids,
        "chunk_metadata_json": chunk.metadata,
    }


def _conversation_turn(row: ConversationMessageRow) -> ConversationTurn:
    created_at = (
        row.created_at if row.created_at.tzinfo is not None else row.created_at.replace(tzinfo=UTC)
    )
    return ConversationTurn(
        message_id=row.message_id,
        session_id=row.session_id,
        role=ConversationRole(row.role),
        content=row.content,
        intent=ConversationIntent(row.intent) if row.intent is not None else None,
        skill=row.skill,
        created_at=created_at,
    )


def _conversation_title(
    stored_title: str,
    messages_descending: list[ConversationMessageRow],
) -> str:
    first_user = next(
        (
            message.content
            for message in reversed(messages_descending)
            if message.role == ConversationRole.USER.value
        ),
        None,
    )
    return _title_from_text(first_user) if first_user else stored_title


def _title_from_text(content: str) -> str:
    normalized = " ".join(content.split())
    if not normalized:
        return DEFAULT_CONVERSATION_TITLE
    return normalized if len(normalized) <= 28 else f"{normalized[:28]}…"


def _preview_text(content: str) -> str:
    normalized = " ".join(content.split())
    return normalized if len(normalized) <= 80 else f"{normalized[:80]}…"


def _aware_datetime(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _effective_conversation_stage(
    stored_stage: str,
    task_status: str | None,
) -> ConversationStage:
    if task_status == TaskStatus.FAILED.value:
        return ConversationStage.RETRYABLE_FAILED
    if task_status in {TaskStatus.COMPLETED.value, TaskStatus.COMPLETED_WITH_REVIEW.value}:
        return ConversationStage.COMPLETED
    if task_status in {TaskStatus.NEEDS_CLARIFICATION.value, TaskStatus.UNSUPPORTED.value}:
        return ConversationStage.NEEDS_REVIEW
    return ConversationStage(stored_stage)


def _conversation_identity(turn: ConversationTurn) -> tuple[object, ...]:
    return (
        turn.message_id,
        turn.session_id,
        turn.role,
        turn.content,
        turn.intent,
        turn.skill,
    )


def _upload_identity(row: PaperRow) -> dict[str, str]:
    return {
        "paper_id": row.paper_id,
        "file_name": row.file_name,
        "source_path": row.source_path,
        "file_sha256": row.file_sha256,
    }


def _chunk_from_row(row: DocumentChunkRow) -> DocumentChunk:
    return DocumentChunk(
        chunk_id=row.chunk_id,
        paper_id=row.paper_id,
        pages=row.pages_json,
        source_type=SourceType(row.source_type),
        content=row.content,
        section=row.section,
        table_id=row.table_id,
        block_ids=row.block_ids_json,
        metadata=row.chunk_metadata_json,
    )


def _task_identity(row: ExtractionTaskRow) -> dict[str, object]:
    return {
        "task_id": row.task_id,
        "paper_id": row.paper_id,
        "instruction": row.instruction,
        "requested_fields": row.requested_fields_json,
        "filters": row.filters_json,
    }


def _task_from_row(row: ExtractionTaskRow) -> ExtractionTask:
    return ExtractionTask(
        task_id=row.task_id,
        paper_id=row.paper_id,
        instruction=row.instruction,
        status=TaskStatus(row.status),
        attempt_count=row.attempt_count,
        requested_fields=[FieldName(value) for value in row.requested_fields_json],
        filters=[TaskFilter.model_validate(value) for value in row.filters_json],
    )


def _domain_task_identity(task: ExtractionTask) -> dict[str, object]:
    return {
        "task_id": task.task_id,
        "paper_id": task.paper_id,
        "instruction": task.instruction,
        "requested_fields": [item.value for item in task.requested_fields],
        "filters": [item.model_dump(mode="json") for item in task.filters],
    }


def _evidence_row(field_id: str, evidence: Evidence) -> FieldEvidenceRow:
    return FieldEvidenceRow(
        evidence_row_id=f"{field_id}:{evidence.evidence_id}",
        evidence_id=evidence.evidence_id,
        field_id=field_id,
        paper_id=evidence.paper_id,
        chunk_id=evidence.chunk_id,
        page=evidence.page,
        source_type=evidence.source_type.value,
        evidence_text=evidence.evidence_text,
        confidence=evidence.confidence,
        parser=evidence.parser,
        table_id=evidence.table_id,
        bbox_json=evidence.bbox.model_dump(mode="json") if evidence.bbox else None,
    )


async def _field_from_row(
    session: AsyncSession,
    row: ExtractedFieldRow,
) -> ExtractedField:
    evidence_rows = list(
        await session.scalars(
            select(FieldEvidenceRow)
            .where(FieldEvidenceRow.field_id == row.field_id)
            .order_by(FieldEvidenceRow.evidence_row_id)
        )
    )
    return ExtractedField.model_validate(
        {
            "field_name": row.field_name,
            "value": row.value_json,
            "status": row.status,
            "evidence": [
                {
                    "evidence_id": evidence.evidence_id,
                    "paper_id": evidence.paper_id,
                    "chunk_id": evidence.chunk_id,
                    "page": evidence.page,
                    "source_type": evidence.source_type,
                    "evidence_text": evidence.evidence_text,
                    "confidence": evidence.confidence,
                    "parser": evidence.parser,
                    "table_id": evidence.table_id,
                    "bbox": evidence.bbox_json,
                }
                for evidence in evidence_rows
            ],
            "confidence": row.confidence,
            "issues": row.issues_json,
            "extractor": row.extractor,
        }
    )
