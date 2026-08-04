# Redis runtime boundary

Redis stores transient, reconstructable execution data. MySQL remains the
durable business source of truth, and Chroma remains the dense-vector store.

## Data structures

- `chemextract:tasks`: Redis Stream used as an at-least-once worker queue.
- `chemextract:queued:{task_id}`: enqueue idempotency marker with a task TTL.
- `chemextract:progress:{task_id}`: compact API-facing progress projection.
- `chemextract:checkpoint:{task_id}`: serialized `AgentState` recovery point.
- `chemextract:rag:{paper_id}:{request_hash}`: Hybrid RAG result cache.
- `chemextract:lock:{task_id}`: expiring task lease with a random owner token.

The worker acknowledges a stream message only after durable results have been
committed to MySQL. A delivered but unacknowledged entry stays pending and can
be reassigned with `XAUTOCLAIM` after its idle timeout. Task locks prevent two
workers from executing a redelivered task concurrently.

Lock refresh and release compare the random owner token inside a Lua script.
This prevents a slow worker from deleting a lease that expired and was later
acquired by another worker.

The MCP backend reads and writes the RAG cache only for requests carrying an
explicit `index_version`. The version participates in the request hash, so OCR
or re-indexing cannot return stale evidence from an older paper snapshot.

## Lifetime rules

Progress and checkpoints default to seven days, retrieval cache entries to 15
minutes, and locks to 30 minutes with worker heartbeat refresh. Expiration may
affect recovery speed but must never delete completed experiment records or
field evidence because those belong in MySQL.
