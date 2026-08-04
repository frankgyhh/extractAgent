"""Runtime-state tests without requiring a developer-local Redis server."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any
from unittest.mock import patch

from redis.exceptions import RedisError, ResponseError

from chemextract.conversation import ConversationStage, ConversationState
from chemextract.core.errors import RuntimeStateError
from chemextract.core.settings import Settings
from chemextract.runtime import (
    RedisRuntimeStore,
    TaskLease,
    TaskProgress,
    create_redis_runtime,
)
from chemextract.schemas import (
    AgentState,
    DocumentChunk,
    ExtractionTask,
    RetrievalHit,
    RetrievalRequest,
    RetrieverType,
    SourceType,
    TaskStatus,
)


class FakeRedisClient:
    def __init__(self) -> None:
        self.strings: dict[str, str] = {}
        self.ttls: dict[str, tuple[str, int]] = {}
        self.stream: list[tuple[str, dict[str, str]]] = []
        self.delivered: set[str] = set()
        self.pending: dict[str, dict[str, str]] = {}
        self.group_exists = False
        self.closed = False

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        self.closed = True

    async def eval(self, script: str, numkeys: int, *keys_and_args: str) -> Any:
        del numkeys
        if "XADD" in script:
            stream_key, marker, task_id, paper_id, enqueued_at, _, ttl = keys_and_args
            del stream_key
            if "redis.call('DEL', KEYS[2])" in script:
                self.strings.pop(marker, None)
                self.ttls.pop(marker, None)
            if marker in self.strings:
                return self.strings[marker]
            message_id = f"{len(self.stream) + 1}-0"
            self.stream.append(
                (
                    message_id,
                    {
                        "task_id": task_id,
                        "paper_id": paper_id,
                        "enqueued_at": enqueued_at,
                    },
                )
            )
            self.strings[marker] = message_id
            self.ttls[marker] = ("ex", int(ttl))
            return message_id
        key, token, *remaining = keys_and_args
        if "PEXPIRE" in script:
            if self.strings.get(key) != token:
                return 0
            self.ttls[key] = ("px", int(remaining[0]))
            return 1
        if self.strings.get(key) != token:
            return 0
        del self.strings[key]
        self.ttls.pop(key, None)
        return 1

    async def set(
        self,
        name: str,
        value: str,
        *,
        ex: int | None = None,
        px: int | None = None,
        nx: bool = False,
    ) -> bool:
        if nx and name in self.strings:
            return False
        self.strings[name] = value
        if ex is not None:
            self.ttls[name] = ("ex", ex)
        if px is not None:
            self.ttls[name] = ("px", px)
        return True

    async def get(self, name: str) -> str | None:
        return self.strings.get(name)

    async def delete(self, *names: str) -> int:
        deleted = 0
        for name in names:
            if name in self.strings:
                deleted += 1
                del self.strings[name]
                self.ttls.pop(name, None)
        return deleted

    async def xgroup_create(
        self,
        name: str,
        groupname: str,
        id: str,
        *,
        mkstream: bool,
    ) -> bool:
        del name, groupname, id, mkstream
        if self.group_exists:
            raise ResponseError("BUSYGROUP Consumer Group name already exists")
        self.group_exists = True
        return True

    async def xreadgroup(
        self,
        groupname: str,
        consumername: str,
        streams: Mapping[str, str],
        *,
        count: int,
        block: int,
        noack: bool,
    ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        del groupname, consumername, block, noack
        entries = [item for item in self.stream if item[0] not in self.delivered][:count]
        for message_id, fields in entries:
            self.delivered.add(message_id)
            self.pending[message_id] = fields
        return [(next(iter(streams)), entries)] if entries else []

    async def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str,
        *,
        count: int,
    ) -> list[Any]:
        del name, groupname, consumername, min_idle_time, start_id
        entries = list(self.pending.items())[:count]
        return ["0-0", entries, []]

    async def xack(self, name: str, groupname: str, *ids: str) -> int:
        del name, groupname
        acknowledged = 0
        for message_id in ids:
            if message_id in self.pending:
                acknowledged += 1
                del self.pending[message_id]
        return acknowledged


class BrokenRedisClient(FakeRedisClient):
    async def get(self, name: str) -> str | None:
        del name
        raise RedisError("connection lost")


def test_redis_factory_keeps_socket_timeout_above_queue_block_window() -> None:
    settings = Settings(
        _env_file=None,
        REDIS_SOCKET_TIMEOUT_SECONDS=15,
    )
    with patch("chemextract.runtime.redis_store.Redis.from_url") as from_url:
        from_url.return_value = FakeRedisClient()
        create_redis_runtime(settings)

    _, kwargs = from_url.call_args
    assert kwargs["socket_timeout"] == 15
    assert kwargs["socket_timeout"] > 1


def make_task() -> ExtractionTask:
    return ExtractionTask(
        task_id="task-1",
        paper_id="paper-1",
        instruction="Extract conversion",
    )


def make_hit() -> RetrievalHit:
    chunk = DocumentChunk(
        chunk_id="chunk-1",
        paper_id="paper-1",
        pages=[2],
        source_type=SourceType.TEXT,
        content="Conversion reached 87%.",
    )
    return RetrievalHit(
        chunk=chunk,
        score=0.8,
        rank=1,
        retriever=RetrieverType.HYBRID,
        component_scores={"dense": 0.7, "bm25": 0.9},
    )


def test_stream_queue_is_idempotent_and_supports_stale_claims() -> None:
    async def scenario() -> None:
        client = FakeRedisClient()
        store = RedisRuntimeStore(client)
        await store.ensure_consumer_group()
        await store.ensure_consumer_group()

        first_id = await store.enqueue(make_task())
        repeated_id = await store.enqueue(make_task())
        assert first_id == repeated_id
        assert len(client.stream) == 1

        messages = await store.read_new(consumer_name="worker-a")
        assert len(messages) == 1
        assert messages[0].task_id == "task-1"
        assert await store.read_new(consumer_name="worker-a") == []

        claimed = await store.claim_stale(consumer_name="worker-b", min_idle_ms=60_000)
        assert claimed == messages
        assert await store.acknowledge(first_id) is True
        assert await store.acknowledge(first_id) is False

    asyncio.run(scenario())


def test_explicit_retry_creates_a_fresh_stream_delivery() -> None:
    async def scenario() -> None:
        client = FakeRedisClient()
        store = RedisRuntimeStore(client)

        first_id = await store.enqueue(make_task())
        retry_id = await store.reenqueue(make_task().model_copy(update={"attempt_count": 1}))

        assert first_id != retry_id
        assert len(client.stream) == 2
        assert client.strings["chemextract:queued:task-1"] == retry_id

    asyncio.run(scenario())


def test_progress_and_agent_checkpoint_round_trip_with_ttl() -> None:
    async def scenario() -> None:
        client = FakeRedisClient()
        store = RedisRuntimeStore(client, task_ttl_seconds=3600)
        progress = TaskProgress(
            task_id="task-1",
            status=TaskStatus.EXTRACTING,
            stage="agent_extract",
            percent=60,
            message="Extracting conversion",
        )
        checkpoint = AgentState(
            task=make_task(),
            status=TaskStatus.EXTRACTING,
            retrieval_round=2,
        )

        await store.save_progress(progress)
        await store.save_checkpoint(checkpoint)
        assert await store.get_progress("task-1") == progress
        assert await store.get_checkpoint("task-1") == checkpoint
        assert client.ttls["chemextract:progress:task-1"] == ("ex", 3600)
        assert client.ttls["chemextract:checkpoint:task-1"] == ("ex", 3600)
        assert await store.delete_checkpoint("task-1") is True
        assert await store.get_checkpoint("task-1") is None

    asyncio.run(scenario())


def test_conversation_state_round_trip_uses_task_ttl() -> None:
    async def scenario() -> None:
        client = FakeRedisClient()
        store = RedisRuntimeStore(client, task_ttl_seconds=3600)
        state = ConversationState(
            session_id="session-memory-0001",
            stage=ConversationStage.AWAITING_CONFIRMATION,
            active_paper_id="paper-1",
        )

        await store.save_conversation_state(state)
        assert await store.get_conversation_state(state.session_id) == state
        key = "chemextract:conversation:session-memory-0001"
        assert client.ttls[key] == ("ex", 3600)
        assert await store.delete_conversation_state(state.session_id) is True
        assert await store.get_conversation_state(state.session_id) is None

    asyncio.run(scenario())


def test_retrieval_cache_is_scoped_by_complete_request() -> None:
    async def scenario() -> None:
        client = FakeRedisClient()
        store = RedisRuntimeStore(client, cache_ttl_seconds=120)
        request = RetrievalRequest(
            paper_id="paper-1",
            query="ethanol conversion",
            top_k=5,
            index_version="v1",
        )
        another_version = request.model_copy(update={"index_version": "v2"})
        reordered = request.model_copy(
            update={"pages": [2, 1], "source_types": [SourceType.TABLE, SourceType.TEXT]}
        )
        canonical = request.model_copy(
            update={"pages": [1, 2], "source_types": [SourceType.TEXT, SourceType.TABLE]}
        )

        assert store.retrieval_cache_key(request) != store.retrieval_cache_key(another_version)
        assert store.retrieval_cache_key(reordered) == store.retrieval_cache_key(canonical)
        assert await store.get_retrieval_cache(request) is None
        await store.save_retrieval_cache(request, [make_hit()])
        assert await store.get_retrieval_cache(request) == [make_hit()]
        assert client.ttls[store.retrieval_cache_key(request)] == ("ex", 120)

    asyncio.run(scenario())


def test_task_lock_requires_its_ownership_token() -> None:
    async def scenario() -> None:
        client = FakeRedisClient()
        store = RedisRuntimeStore(client, lock_ttl_seconds=30)
        lease = await store.acquire_task_lock("task-1")
        assert lease is not None
        assert await store.acquire_task_lock("task-1") is None
        wrong = TaskLease(task_id="task-1", token="another-worker")
        assert await store.refresh_task_lock(wrong) is False
        assert await store.release_task_lock(wrong) is False
        assert await store.refresh_task_lock(lease) is True
        assert await store.release_task_lock(lease) is True
        assert await store.acquire_task_lock("task-1") is not None

    asyncio.run(scenario())


def test_redis_errors_and_corrupt_state_use_stable_domain_error() -> None:
    async def scenario() -> None:
        broken = RedisRuntimeStore(BrokenRedisClient())
        try:
            await broken.get_progress("task-1")
        except RuntimeStateError as error:
            assert isinstance(error.__cause__, RedisError)
        else:
            raise AssertionError("Redis connection failure escaped the runtime boundary")

        client = FakeRedisClient()
        client.strings["chemextract:progress:task-1"] = "not-json"
        store = RedisRuntimeStore(client)
        try:
            await store.get_progress("task-1")
        except RuntimeStateError:
            pass
        else:
            raise AssertionError("Corrupt transient state was accepted")

    asyncio.run(scenario())
