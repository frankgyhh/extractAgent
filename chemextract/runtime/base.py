"""Port consumed by API and worker code instead of concrete Redis commands."""

from __future__ import annotations

from typing import Protocol

from chemextract.conversation import ConversationState
from chemextract.runtime.contracts import QueueMessage, TaskLease, TaskProgress
from chemextract.schemas import AgentState, ExtractionTask, RetrievalHit, RetrievalRequest


class RuntimeStore(Protocol):
    @property
    def lock_refresh_interval_seconds(self) -> float: ...

    async def ping(self) -> None: ...

    async def ensure_consumer_group(self) -> None: ...

    async def enqueue(self, task: ExtractionTask) -> str: ...

    async def reenqueue(self, task: ExtractionTask) -> str: ...

    async def read_new(
        self,
        *,
        consumer_name: str,
        count: int = 1,
        block_ms: int = 1000,
    ) -> list[QueueMessage]: ...

    async def claim_stale(
        self,
        *,
        consumer_name: str,
        min_idle_ms: int,
        count: int = 10,
    ) -> list[QueueMessage]: ...

    async def acknowledge(self, message_id: str) -> bool: ...

    async def save_progress(self, progress: TaskProgress) -> None: ...

    async def get_progress(self, task_id: str) -> TaskProgress | None: ...

    async def save_checkpoint(self, state: AgentState) -> None: ...

    async def get_checkpoint(self, task_id: str) -> AgentState | None: ...

    async def delete_checkpoint(self, task_id: str) -> bool: ...

    async def save_conversation_state(self, state: ConversationState) -> None: ...

    async def get_conversation_state(self, session_id: str) -> ConversationState | None: ...

    async def delete_conversation_state(self, session_id: str) -> bool: ...

    async def get_retrieval_cache(
        self,
        request: RetrievalRequest,
    ) -> list[RetrievalHit] | None: ...

    async def save_retrieval_cache(
        self,
        request: RetrievalRequest,
        hits: list[RetrievalHit],
    ) -> None: ...

    async def acquire_task_lock(self, task_id: str) -> TaskLease | None: ...

    async def refresh_task_lock(self, lease: TaskLease) -> bool: ...

    async def release_task_lock(self, lease: TaskLease) -> bool: ...
