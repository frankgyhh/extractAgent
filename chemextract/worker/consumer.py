"""Redis Streams consumer loop with explicit acknowledgment semantics."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

from chemextract.runtime import QueueMessage, RuntimeStore
from chemextract.worker.processor import ProcessOutcome

logger = logging.getLogger(__name__)


class QueueTaskProcessor(Protocol):
    async def process(self, task_id: str) -> ProcessOutcome: ...


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    consumer_name: str
    batch_size: int = 1
    block_ms: int = 5_000
    stale_after_ms: int = 15 * 60 * 1_000
    error_backoff_seconds: float = 2.0

    def __post_init__(self) -> None:
        if not self.consumer_name.strip():
            raise ValueError("consumer_name cannot be empty")
        if not 1 <= self.batch_size <= 20:
            raise ValueError("batch_size must be between 1 and 20")
        if self.block_ms < 0 or self.stale_after_ms < 1:
            raise ValueError("Worker queue timeouts are invalid")
        if self.error_backoff_seconds < 0:
            raise ValueError("error_backoff_seconds cannot be negative")


class TaskWorker:
    def __init__(
        self,
        *,
        runtime: RuntimeStore,
        processor: QueueTaskProcessor,
        config: WorkerConfig,
    ) -> None:
        self._runtime = runtime
        self._processor = processor
        self._config = config

    async def run_once(self) -> int:
        messages = await self._runtime.claim_stale(
            consumer_name=self._config.consumer_name,
            min_idle_ms=self._config.stale_after_ms,
            count=self._config.batch_size,
        )
        if not messages:
            messages = await self._runtime.read_new(
                consumer_name=self._config.consumer_name,
                count=self._config.batch_size,
                block_ms=self._config.block_ms,
            )
        for message in messages:
            await self._handle(message)
        return len(messages)

    async def run_forever(self) -> None:
        await self._runtime.ensure_consumer_group()
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Worker queue iteration failed")
                await asyncio.sleep(self._config.error_backoff_seconds)

    async def _handle(self, message: QueueMessage) -> None:
        try:
            outcome = await self._processor.process(message.task_id)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Task processing crashed",
                extra={"task_id": message.task_id, "message_id": message.message_id},
            )
            return
        if outcome == ProcessOutcome.ACK:
            acknowledged = await self._runtime.acknowledge(message.message_id)
            if not acknowledged:
                logger.warning(
                    "Task message was already acknowledged",
                    extra={"task_id": message.task_id, "message_id": message.message_id},
                )
