# Database boundary

MySQL is ChemExtract's durable source of truth. Chroma owns vector embeddings,
Redis will own short-lived execution state and cache entries, and neither one
replaces the relational audit record.

## Durable entities

- `papers`: one immutable PDF identity, upload/parse lifecycle, current index
  version, and normalized `ParsedDocument` snapshot. The snapshot lets the
  independent MCP process rebuild sparse/context state after a restart.
- `document_chunks`: normalized text/table/OCR chunks. These rows let another
  process rebuild the in-memory BM25 index after a restart without reparsing the
  PDF; Chroma stores the corresponding dense vectors separately.
- `extraction_tasks`: the user instruction, field plan, lifecycle state, retry
  counters, and terminal reason.
- `agent_events`: an ordered, inspectable execution trace for each task.
- `experiment_records`: the experiment-level records assembled by the Agent.
- `extracted_fields`: typed Pydantic field values, confidence, and review state.
- `field_evidence`: page-, chunk-, and source-level provenance for every field.

The repository exposes use-case-sized transactions instead of ORM sessions.
API, worker, MCP, and Agent code depend on this boundary and do not issue SQL.
Failed evidence or foreign-key writes roll back the entire result replacement,
so users never observe partially persisted experiments.

## Schema lifecycle

Alembic owns schema revisions. Local and deployed services run:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
```

For local migration testing with SQLite, set `CHEMEXTRACT_DATABASE_URL` to an
`sqlite+aiosqlite` URL. Production uses the `mysql+asyncmy` URL assembled from
the existing `MYSQL_*` environment variables.
