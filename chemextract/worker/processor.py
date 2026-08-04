"""One-task orchestration outside the HTTP request lifecycle."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Protocol

from chemextract.agent import link_catalytic_experiment
from chemextract.core.errors import (
    AgentExecutionError,
    ConfigurationError,
    DocumentProcessingError,
    PersistenceError,
)
from chemextract.database import PaperUpload
from chemextract.exporters import ExportArtifacts
from chemextract.runtime import RuntimeStore, TaskLease, TaskProgress
from chemextract.schemas import (
    AgentState,
    AgentTraceEvent,
    ExperimentRecord,
    ExtractionTask,
    TaskStatus,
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
        renewal = asyncio.create_task(self._renew_lease(lease))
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
            await self._raise_if_lease_lost(renewal)
            await self._save_progress(task, TaskStatus.INDEXING, "rag_index_ready", 35)

            checkpoint = await self._runtime.get_checkpoint(task_id)
            initial_state = self._initial_state(task, ingested, checkpoint)
            await self._save_progress(task, TaskStatus.EXTRACTING, "agent_extract", 45)
            final_state = await self._agent.execute(
                initial_state,
                checkpoint=lambda state: self._save_agent_checkpoint(task, state),
            )
            await self._raise_if_lease_lost(renewal)
            if final_state.status not in _ACKABLE_TERMINAL_STATUSES:
                raise AgentExecutionError("Agent returned a non-terminal task state")

            if final_state.status in {
                TaskStatus.COMPLETED,
                TaskStatus.COMPLETED_WITH_REVIEW,
            }:
                records = [link_catalytic_experiment(final_state)]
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
            renewal.cancel()
            await asyncio.gather(renewal, return_exceptions=True)
            await self._runtime.release_task_lock(lease)

    async def _renew_lease(self, lease: TaskLease) -> None:
        while True:
            await asyncio.sleep(self._runtime.lock_refresh_interval_seconds)
            if not await self._runtime.refresh_task_lock(lease):
                raise AgentExecutionError(f"Task lock for '{lease.task_id}' was lost")

    @staticmethod
    async def _raise_if_lease_lost(renewal: asyncio.Task[None]) -> None:
        if renewal.done():
            await renewal

    async def _save_agent_checkpoint(
        self,
        task: ExtractionTask,
        state: AgentState,
    ) -> None:
        await self._runtime.save_checkpoint(state)
        if state.plan is None:
            return
        total = max(len(state.plan.field_plans), 1)
        completed = min(len(state.extracted_fields), total)
        percent = min(85, 45 + round(40 * completed / total))
        current = state.current_field.value if state.current_field is not None else None
        message = f"已完成 {completed}/{total} 个字段"
        if current is not None and completed < total:
            message = f"正在处理 {current}; {message}"
        await self._save_progress(
            task,
            state.status,
            f"agent_extract:{current or 'planning'}",
            percent,
            message,
        )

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
