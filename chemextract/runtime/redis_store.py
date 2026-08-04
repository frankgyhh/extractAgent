"""Redis Streams queue plus TTL-backed task state, cache, and leases."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Mapping
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Protocol, TypeVar, cast
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError, ResponseError

from chemextract.conversation import ConversationState
from chemextract.core.errors import RuntimeStateError
from chemextract.core.settings import Settings
from chemextract.runtime.contracts import QueueMessage, TaskLease, TaskProgress
from chemextract.schemas import AgentState, ExtractionTask, RetrievalHit, RetrievalRequest

_T = TypeVar("_T")
_HIT_LIST = TypeAdapter(list[RetrievalHit])

_ENQUEUE_SCRIPT = """
local existing = redis.call('GET', KEYS[2])
if existing then
    return existing
end
local message_id = redis.call(
    'XADD', KEYS[1], 'MAXLEN', '~', ARGV[4], '*',
    'task_id', ARGV[1], 'paper_id', ARGV[2], 'enqueued_at', ARGV[3]
)
redis.call('SET', KEYS[2], message_id, 'EX', ARGV[5])
return message_id
"""

_REENQUEUE_SCRIPT = """
redis.call('DEL', KEYS[2])
local message_id = redis.call(
    'XADD', KEYS[1], 'MAXLEN', '~', ARGV[4], '*',
    'task_id', ARGV[1], 'paper_id', ARGV[2], 'enqueued_at', ARGV[3]
)
redis.call('SET', KEYS[2], message_id, 'EX', ARGV[5])
return message_id
"""

_REFRESH_LOCK_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
return 0
"""

_RELEASE_LOCK_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


class AsyncRedisClient(Protocol):
    """Narrow redis-py surface used by the runtime adapter."""

    def ping(self) -> Awaitable[bool]: ...

    def aclose(self) -> Awaitable[None]: ...

    def eval(self, script: str, numkeys: int, *keys_and_args: str) -> Awaitable[Any]: ...

    def set(
        self,
        name: str,
        value: str,
        *,
        ex: int | None = None,
        px: int | None = None,
        nx: bool = False,
    ) -> Awaitable[Any]: ...

    def get(self, name: str) -> Awaitable[str | bytes | None]: ...

    def delete(self, *names: str) -> Awaitable[int]: ...

    def xgroup_create(
        self,
        name: str,
        groupname: str,
        id: str,
        *,
        mkstream: bool,
    ) -> Awaitable[Any]: ...

    def xreadgroup(
        self,
        groupname: str,
        consumername: str,
        streams: Mapping[str, str],
        *,
        count: int,
        block: int,
        noack: bool,
    ) -> Awaitable[Any]: ...

    def xautoclaim(
        self,
        name: str,
        groupname: str,
        consumername: str,
        min_idle_time: int,
        start_id: str,
        *,
        count: int,
    ) -> Awaitable[Any]: ...

    def xack(self, name: str, groupname: str, *ids: str) -> Awaitable[int]: ...


class RedisRuntimeStore:
    """Keep only recoverable, short-lived execution data in Redis."""

    def __init__(
        self,
        client: AsyncRedisClient,
        *,
        namespace: str = "chemextract",
        consumer_group: str = "chemextract-workers",
        task_ttl_seconds: int = 604800,
        cache_ttl_seconds: int = 900,
        lock_ttl_seconds: int = 1800,
        stream_maxlen: int = 10000,
    ) -> None:
        self._client = client
        self._namespace = namespace
        self._consumer_group = consumer_group
        self._task_ttl_seconds = task_ttl_seconds
        self._cache_ttl_seconds = cache_ttl_seconds
        self._lock_ttl_seconds = lock_ttl_seconds
        self._stream_maxlen = stream_maxlen

    @property
    def queue_key(self) -> str:
        return f"{self._namespace}:tasks"

    @property
    def lock_refresh_interval_seconds(self) -> float:
        """Refresh often enough for short test leases without noisy production traffic."""

        return max(1.0, min(float(self._lock_ttl_seconds) / 3.0, 30.0))

    async def ping(self) -> None:
        await self._call(self._client.ping(), "ping Redis")

    async def close(self) -> None:
        await self._call(self._client.aclose(), "close Redis client")

    async def ensure_consumer_group(self) -> None:
        try:
            await self._client.xgroup_create(
                self.queue_key,
                self._consumer_group,
                "0",
                mkstream=True,
            )
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise RuntimeStateError("Could not create Redis consumer group") from error
        except RedisError as error:
            raise RuntimeStateError("Could not create Redis consumer group") from error

    async def enqueue(self, task: ExtractionTask) -> str:
        marker_key = self._key("queued", task.task_id)
        result = await self._call(
            self._client.eval(
                _ENQUEUE_SCRIPT,
                2,
                self.queue_key,
                marker_key,
                task.task_id,
                task.paper_id,
                datetime.now(UTC).isoformat(),
                str(self._stream_maxlen),
                str(self._task_ttl_seconds),
            ),
            "enqueue task",
        )
        return _as_text(result)

    async def reenqueue(self, task: ExtractionTask) -> str:
        """Create a fresh stream delivery after an explicitly requested retry."""

        marker_key = self._key("queued", task.task_id)
        result = await self._call(
            self._client.eval(
                _REENQUEUE_SCRIPT,
                2,
                self.queue_key,
                marker_key,
                task.task_id,
                task.paper_id,
                datetime.now(UTC).isoformat(),
                str(self._stream_maxlen),
                str(self._task_ttl_seconds),
            ),
            "re-enqueue task",
        )
        return _as_text(result)

    async def read_new(
        self,
        *,
        consumer_name: str,
        count: int = 1,
        block_ms: int = 1000,
    ) -> list[QueueMessage]:
        payload = await self._call(
            self._client.xreadgroup(
                self._consumer_group,
                consumer_name,
                {self.queue_key: ">"},
                count=count,
                block=block_ms,
                noack=False,
            ),
            "read queued tasks",
        )
        return self._decode_stream(payload)

    async def claim_stale(
        self,
        *,
        consumer_name: str,
        min_idle_ms: int,
        count: int = 10,
    ) -> list[QueueMessage]:
        payload = await self._call(
            self._client.xautoclaim(
                self.queue_key,
                self._consumer_group,
                consumer_name,
                min_idle_ms,
                "0-0",
                count=count,
            ),
            "claim stale tasks",
        )
        entries = payload[1] if isinstance(payload, (list, tuple)) and len(payload) >= 2 else []
        return self._decode_entries(entries)

    async def acknowledge(self, message_id: str) -> bool:
        acknowledged = await self._call(
            self._client.xack(self.queue_key, self._consumer_group, message_id),
            "acknowledge task",
        )
        return acknowledged == 1

    async def save_progress(self, progress: TaskProgress) -> None:
        await self._set_json(
            self._key("progress", progress.task_id),
            progress.model_dump_json(),
            self._task_ttl_seconds,
        )

    async def get_progress(self, task_id: str) -> TaskProgress | None:
        payload = await self._get(self._key("progress", task_id))
        if payload is None:
            return None
        try:
            return TaskProgress.model_validate_json(payload)
        except ValidationError as error:
            raise RuntimeStateError("Stored task progress is invalid") from error

    async def save_checkpoint(self, state: AgentState) -> None:
        await self._set_json(
            self._key("checkpoint", state.task.task_id),
            state.model_dump_json(),
            self._task_ttl_seconds,
        )

    async def get_checkpoint(self, task_id: str) -> AgentState | None:
        payload = await self._get(self._key("checkpoint", task_id))
        if payload is None:
            return None
        try:
            return AgentState.model_validate_json(payload)
        except ValidationError as error:
            raise RuntimeStateError("Stored Agent checkpoint is invalid") from error

    async def delete_checkpoint(self, task_id: str) -> bool:
        deleted = await self._call(
            self._client.delete(self._key("checkpoint", task_id)),
            "delete Agent checkpoint",
        )
        return deleted == 1

    async def save_conversation_state(self, state: ConversationState) -> None:
        await self._set_json(
            self._key("conversation", state.session_id),
            state.model_dump_json(),
            self._task_ttl_seconds,
        )

    async def get_conversation_state(self, session_id: str) -> ConversationState | None:
        payload = await self._get(self._key("conversation", session_id))
        if payload is None:
            return None
        try:
            return ConversationState.model_validate_json(payload)
        except ValidationError as error:
            raise RuntimeStateError("Stored conversation state is invalid") from error

    async def delete_conversation_state(self, session_id: str) -> bool:
        deleted = await self._call(
            self._client.delete(self._key("conversation", session_id)),
            "delete conversation state",
        )
        return deleted == 1

    async def get_retrieval_cache(
        self,
        request: RetrievalRequest,
    ) -> list[RetrievalHit] | None:
        payload = await self._get(self.retrieval_cache_key(request))
        if payload is None:
            return None
        try:
            return _HIT_LIST.validate_json(payload)
        except ValidationError as error:
            raise RuntimeStateError("Stored retrieval cache entry is invalid") from error

    async def save_retrieval_cache(
        self,
        request: RetrievalRequest,
        hits: list[RetrievalHit],
    ) -> None:
        await self._set_json(
            self.retrieval_cache_key(request),
            _HIT_LIST.dump_json(hits).decode("utf-8"),
            self._cache_ttl_seconds,
        )

    def retrieval_cache_key(self, request: RetrievalRequest) -> str:
        canonical = request.model_dump(mode="json")
        canonical["pages"] = sorted(canonical["pages"])
        canonical["source_types"] = sorted(canonical["source_types"])
        payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
        fingerprint = sha256(payload.encode("utf-8")).hexdigest()
        return self._key("rag", request.paper_id, fingerprint)

    async def acquire_task_lock(self, task_id: str) -> TaskLease | None:
        lease = TaskLease(task_id=task_id, token=uuid4().hex)
        acquired = await self._call(
            self._client.set(
                self._key("lock", task_id),
                lease.token,
                px=self._lock_ttl_seconds * 1000,
                nx=True,
            ),
            "acquire task lock",
        )
        return lease if bool(acquired) else None

    async def refresh_task_lock(self, lease: TaskLease) -> bool:
        refreshed = await self._call(
            self._client.eval(
                _REFRESH_LOCK_SCRIPT,
                1,
                self._key("lock", lease.task_id),
                lease.token,
                str(self._lock_ttl_seconds * 1000),
            ),
            "refresh task lock",
        )
        return int(refreshed) == 1

    async def release_task_lock(self, lease: TaskLease) -> bool:
        released = await self._call(
            self._client.eval(
                _RELEASE_LOCK_SCRIPT,
                1,
                self._key("lock", lease.task_id),
                lease.token,
            ),
            "release task lock",
        )
        return int(released) == 1

    async def _set_json(self, key: str, payload: str, ttl_seconds: int) -> None:
        await self._call(
            self._client.set(key, payload, ex=ttl_seconds),
            f"write Redis key '{key}'",
        )

    async def _get(self, key: str) -> str | None:
        payload = await self._call(self._client.get(key), f"read Redis key '{key}'")
        return _as_text(payload) if payload is not None else None

    async def _call(self, operation: Awaitable[_T], description: str) -> _T:
        try:
            return await operation
        except RedisError as error:
            raise RuntimeStateError(f"Could not {description}") from error

    def _decode_stream(self, payload: Any) -> list[QueueMessage]:
        if not payload:
            return []
        try:
            entries = [entry for _, stream_entries in payload for entry in stream_entries]
            return self._decode_entries(entries)
        except (TypeError, ValueError, KeyError, ValidationError) as error:
            raise RuntimeStateError("Redis task stream contains an invalid message") from error

    def _decode_entries(self, entries: Any) -> list[QueueMessage]:
        messages: list[QueueMessage] = []
        try:
            for message_id, raw_fields in entries:
                fields = {_as_text(key): _as_text(value) for key, value in raw_fields.items()}
                messages.append(
                    QueueMessage(
                        message_id=_as_text(message_id),
                        task_id=fields["task_id"],
                        paper_id=fields["paper_id"],
                        enqueued_at=datetime.fromisoformat(fields["enqueued_at"]),
                    )
                )
        except (TypeError, ValueError, KeyError, ValidationError) as error:
            raise RuntimeStateError("Redis task stream contains an invalid message") from error
        return messages

    def _key(self, *parts: str) -> str:
        return ":".join((self._namespace, *parts))


def create_redis_runtime(settings: Settings | None = None) -> RedisRuntimeStore:
    """Create one pooled async Redis client for a process lifetime."""

    resolved = settings or Settings()
    client = Redis.from_url(
        resolved.redis_url,
        decode_responses=True,
        max_connections=resolved.redis_max_connections,
        socket_timeout=resolved.redis_socket_timeout_seconds,
    )
    return RedisRuntimeStore(
        cast(AsyncRedisClient, client),
        task_ttl_seconds=resolved.redis_task_ttl_seconds,
        cache_ttl_seconds=resolved.redis_cache_ttl_seconds,
        lock_ttl_seconds=resolved.redis_lock_ttl_seconds,
        stream_maxlen=resolved.redis_stream_maxlen,
    )


def _as_text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)
