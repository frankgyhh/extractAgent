"""One-task orchestration outside the HTTP request lifecycle."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Protocol

from chemextract.core.errors import (
    AgentExecutionError,
    ConfigurationError,
    DocumentProcessingError,
    PersistenceError,
)
from chemextract.database import PaperUpload
from chemextract.exporters import ExportArtifacts
from chemextract.runtime import RuntimeStore, TaskProgress
from chemextract.schemas import (
    AgentState,
    AgentTraceEvent,
    ExperimentRecord,
    ExtractionTask,
    FieldName,
    FieldStatus,
    TaskStatus,
    TextValue,
)
from chemextract.worker.ingestion import IngestedPaper

_ACKABLE_TERMINAL_STATUSES = {
    TaskStatus.COMPLETED,
    TaskStatus.COMPLETED_WITH_REVIEW,
    TaskStatus.NEEDS_CLARIFICATION,
    TaskStatus.UNSUPPORTED,
    TaskStatus.FAILED,
}


class ProcessOutcome(StrEnum):
    ACK = "ack"
    RETRY_LATER = "retry_later"


class WorkerRepository(Protocol):
    async def get_task(self, task_id: str) -> ExtractionTask | None: ...

    async def get_paper_upload(self, paper_id: str) -> PaperUpload | None: ...

    async def save_agent_state(self, state: AgentState) -> None: ...

    async def save_experiment_records(
        self,
        *,
        task_id: str,
        records: list[ExperimentRecord],
    ) -> None: ...


class DocumentIngestor(Protocol):
    async def ensure_ingested(self, upload: PaperUpload) -> IngestedPaper: ...


CheckpointCallback = Callable[[AgentState], Awaitable[None]]


class AgentTaskRunner(Protocol):
    async def execute(
        self,
        initial_state: AgentState,
        *,
        checkpoint: CheckpointCallback,
    ) -> AgentState: ...


class ResultExporter(Protocol):
    async def export(
        self,
        *,
        task: ExtractionTask,
        status: TaskStatus,
        records: list[ExperimentRecord],
    ) -> ExportArtifacts: ...


class TaskProcessor:
    """Run deterministic stages around the bounded LangGraph Agent."""

    def __init__(
        self,
        *,
        repository: WorkerRepository,
        runtime: RuntimeStore,
        ingestor: DocumentIngestor,
        agent: AgentTaskRunner,
        exporter: ResultExporter,
    ) -> None:
        self._repository = repository
        self._runtime = runtime
        self._ingestor = ingestor
        self._agent = agent
        self._exporter = exporter

    async def process(self, task_id: str) -> ProcessOutcome:
        lease = await self._runtime.acquire_task_lock(task_id)
        if lease is None:
            return ProcessOutcome.RETRY_LATER
        task: ExtractionTask | None = None
        checkpoint: AgentState | None = None
        try:
            task = await self._repository.get_task(task_id)
            if task is None:
                return ProcessOutcome.ACK
            if task.status in _ACKABLE_TERMINAL_STATUSES:
                return ProcessOutcome.ACK
            upload = await self._repository.get_paper_upload(task.paper_id)
            if upload is None:
                raise DocumentProcessingError(f"Paper '{task.paper_id}' is not registered")

            await self._save_progress(task, TaskStatus.PARSING, "pdf_ingestion", 10)
            ingested = await self._ingestor.ensure_ingested(upload)
            await self._save_progress(task, TaskStatus.INDEXING, "rag_index_ready", 35)

            checkpoint = await self._runtime.get_checkpoint(task_id)
            initial_state = self._initial_state(task, ingested, checkpoint)
            await self._save_progress(task, TaskStatus.EXTRACTING, "agent_extract", 45)
            final_state = await self._agent.execute(
                initial_state,
                checkpoint=self._runtime.save_checkpoint,
            )
            if final_state.status not in _ACKABLE_TERMINAL_STATUSES:
                raise AgentExecutionError("Agent returned a non-terminal task state")

            if final_state.status in {
                TaskStatus.COMPLETED,
                TaskStatus.COMPLETED_WITH_REVIEW,
            }:
                records = [_assemble_experiment_record(final_state)]
                # Results first, task terminal state second: a failed state write
                # remains retryable instead of exposing a completed task without results.
                await self._repository.save_experiment_records(
                    task_id=task_id,
                    records=records,
                )
                await self._exporter.export(
                    task=task,
                    status=final_state.status,
                    records=records,
                )
            await self._repository.save_agent_state(final_state)
            await self._runtime.save_checkpoint(final_state)
            await self._save_progress(
                task,
                final_state.status,
                final_state.status.value,
                100,
                final_state.stop_reason,
            )
            return ProcessOutcome.ACK
        except (DocumentProcessingError, AgentExecutionError, ConfigurationError) as error:
            if task is None:
                return ProcessOutcome.ACK
            failed = _failed_state(task, checkpoint, error)
            try:
                await self._repository.save_agent_state(failed)
                await self._runtime.save_checkpoint(failed)
                await self._save_progress(
                    task,
                    TaskStatus.FAILED,
                    "failed",
                    100,
                    failed.error,
                )
            except PersistenceError:
                return ProcessOutcome.RETRY_LATER
            return ProcessOutcome.ACK
        finally:
            await self._runtime.release_task_lock(lease)

    @staticmethod
    def _initial_state(
        task: ExtractionTask,
        ingested: IngestedPaper,
        checkpoint: AgentState | None,
    ) -> AgentState:
        if checkpoint is None:
            return AgentState(task=task, index_version=ingested.index_version)
        if checkpoint.task.task_id != task.task_id or checkpoint.task.paper_id != task.paper_id:
            raise AgentExecutionError("Agent checkpoint identity differs from the queued task")
        return AgentState.model_validate(
            {
                **checkpoint.model_dump(mode="json"),
                "task": task.model_dump(mode="json"),
                "index_version": ingested.index_version,
            }
        )

    async def _save_progress(
        self,
        task: ExtractionTask,
        status: TaskStatus,
        stage: str,
        percent: int,
        message: str | None = None,
    ) -> None:
        await self._runtime.save_progress(
            TaskProgress(
                task_id=task.task_id,
                status=status,
                stage=stage,
                percent=percent,
                message=message,
            )
        )


def _assemble_experiment_record(state: AgentState) -> ExperimentRecord:
    label: str | None = None
    for field in state.extracted_fields:
        if field.field_name == FieldName.EXPERIMENT_LABEL and isinstance(field.value, TextValue):
            label = field.value.normalized_value or field.value.raw_value
            break
    confidences = [
        field.confidence for field in state.extracted_fields if field.confidence is not None
    ]
    confidence = sum(confidences) / len(confidences) if confidences else None
    needs_review = state.status == TaskStatus.COMPLETED_WITH_REVIEW or any(
        field.status != FieldStatus.EXTRACTED for field in state.extracted_fields
    )
    return ExperimentRecord(
        experiment_id=f"{state.task.task_id}:experiment:1",
        paper_id=state.task.paper_id,
        experiment_label=label,
        fields=state.extracted_fields,
        confidence=confidence,
        needs_review=needs_review,
    )


def _failed_state(
    task: ExtractionTask,
    checkpoint: AgentState | None,
    error: Exception,
) -> AgentState:
    current = checkpoint or AgentState(task=task)
    return AgentState.model_validate(
        {
            **current.model_dump(mode="json"),
            "task": task.model_dump(mode="json"),
            "status": TaskStatus.FAILED.value,
            "error": f"{type(error).__name__}: {error}",
            "stop_reason": "worker_task_failed",
            "trace": [
                *[item.model_dump(mode="json") for item in current.trace],
                AgentTraceEvent(step="worker", detail="task failed").model_dump(mode="json"),
            ],
        }
    )
