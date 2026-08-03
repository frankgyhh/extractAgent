"""Narrow ports consumed by the HTTP service layer."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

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

    async def get_experiment_records(self, task_id: str) -> list[ExperimentRecord]: ...


class ApiRuntime(Protocol):
    async def ping(self) -> None: ...

    async def enqueue(self, task: ExtractionTask) -> str: ...

    async def get_progress(self, task_id: str) -> TaskProgress | None: ...


@dataclass(slots=True)
class ApiServices:
    """Process-lifetime dependencies shared by all HTTP requests."""

    repository: ApiRepository
    runtime: ApiRuntime
    paths: ProjectPaths
    settings: Settings
    close_callback: Callable[[], Awaitable[None]] | None = None

    async def close(self) -> None:
        if self.close_callback is not None:
            await self.close_callback()
