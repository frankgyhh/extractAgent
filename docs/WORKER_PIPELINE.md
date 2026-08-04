# Independent Worker pipeline

The Worker is the only process authorized to execute expensive PDF, OCR, RAG,
and Agent work. FastAPI will validate uploads, create MySQL rows, enqueue task
IDs, and return immediately.

## Processing order

1. Claim one Redis Stream message and acquire its token-owned task lease.
2. Load the immutable task and uploaded-PDF identity from MySQL.
3. Reuse an existing parsed snapshot or run adaptive PDF/OCR parsing.
   Legacy chunk snapshots are re-chunked in place when the chunk schema changes;
   the source PDF is not parsed or OCRed again.
4. Build normalized chunks, compute a content-derived index version, and only
   replace the Chroma paper index when that version is not already available.
5. Persist the parsed snapshot and chunks so the MCP process can lazily rebuild
   BM25 and page/table context without sharing Python memory with the Worker.
6. Execute LangGraph + DeepSeek ReAct against the HTTP MCP Server. Extract the
   mandatory catalyst first, establish a table-row/page anchor, then extract the
   remaining fields concurrently inside that anchor while saving graph states
   to Redis checkpoints.
7. Persist experiment records and evidence, then generate the derived JSON and
   Excel artifacts before marking the MySQL task as completed. This prevents a
   visible completed task without either database results or downloads.
8. Update terminal Redis progress and ACK only after the database writes and
   both export artifacts succeed.

Expected document or Agent failures become durable `failed` tasks and are
acknowledged. MySQL/Redis outages, export write failures, and unexpected crashes
leave the stream entry pending, allowing another Worker to recover it with
`XAUTOCLAIM`. A random lock token prevents the original and recovery Workers
from processing concurrently.

The current version assembles one evidence-bounded experiment record per task.
Fields outside its catalyst anchor are quarantined instead of being joined.
Multi-experiment segmentation is deliberately deferred until the single-record
evidence chain is measured on the development PDF set.
