"""Narrow ports consumed by the HTTP service layer."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from chemextract.conversation import (
    ConversationSessionSummary,
    ConversationState,
    ConversationTurn,
    SemanticInterpreter,
)
from chemextract.core import ProjectPaths, Settings
from chemextract.database import PaperUpload, PersistedDocument
from chemextract.runtime import TaskProgress
from chemextract.schemas import ExperimentRecord, ExtractionTask


class ApiRepository(Protocol):
    async def ping(self) -> None: ...

    async def register_paper_upload(self, upload: PaperUpload) -> bool: ...

    async def get_paper_upload(self, paper_id: str) -> PaperUpload | None: ...

    async def get_persisted_document(self, paper_id: str) -> PersistedDocument | None: ...

    async def create_task(self, task: ExtractionTask) -> bool: ...

    async def get_task(self, task_id: str) -> ExtractionTask | None: ...

    async def prepare_task_retry(self, task_id: str) -> ExtractionTask: ...

    async def get_experiment_records(self, task_id: str) -> list[ExperimentRecord]: ...

    async def save_conversation_state(self, state: ConversationState) -> None: ...

    async def get_conversation_state(self, session_id: str) -> ConversationState | None: ...

    async def append_conversation_message(self, turn: ConversationTurn) -> bool: ...

    async def list_conversation_messages(self, session_id: str) -> list[ConversationTurn]: ...

    async def list_conversation_sessions(
        self,
        *,
        limit: int = 50,
    ) -> list[ConversationSessionSummary]: ...


class ApiRuntime(Protocol):
    async def ping(self) -> None: ...

    async def enqueue(self, task: ExtractionTask) -> str: ...

    async def reenqueue(self, task: ExtractionTask) -> str: ...

    async def get_progress(self, task_id: str) -> TaskProgress | None: ...

    async def save_progress(self, progress: TaskProgress) -> None: ...

    async def delete_checkpoint(self, task_id: str) -> bool: ...

    async def save_conversation_state(self, state: ConversationState) -> None: ...

    async def get_conversation_state(self, session_id: str) -> ConversationState | None: ...


@dataclass(slots=True)
class ApiServices:
    """Process-lifetime dependencies shared by all HTTP requests."""

    repository: ApiRepository
    runtime: ApiRuntime
    paths: ProjectPaths
    settings: Settings
    conversation_interpreter: SemanticInterpreter | None = None
    close_callback: Callable[[], Awaitable[None]] | None = None

    async def close(self) -> None:
        if self.close_callback is not None:
            await self.close_callback()
