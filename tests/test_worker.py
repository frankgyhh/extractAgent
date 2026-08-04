"""Worker ingestion, task orchestration, locking, and ACK boundary tests."""

from __future__ import annotations

import asyncio
from pathlib import Path

from chemextract.core import ProjectPaths
from chemextract.core.errors import DocumentProcessingError, ExportError, PersistenceError
from chemextract.database import PaperManifest, PaperUpload, PersistedDocument
from chemextract.exporters import ExportArtifacts, export_paths
from chemextract.rag import CHUNK_SCHEMA_VERSION
from chemextract.runtime import RedisRuntimeStore
from chemextract.schemas import (
    AgentState,
    AgentTraceEvent,
    DocumentChunk,
    Evidence,
    ExperimentRecord,
    ExtractedField,
    ExtractionTask,
    FieldName,
    FieldStatus,
    ParsedDocument,
    QuantityValue,
    SourceType,
    TaskStatus,
    TextValue,
)
from chemextract.worker import (
    DocumentIngestionService,
    IngestedPaper,
    ProcessOutcome,
    TaskProcessor,
    TaskWorker,
    WorkerConfig,
)
from tests.test_mcp_tools import make_document
from tests.test_redis_runtime import FakeRedisClient


def make_upload() -> PaperUpload:
    return PaperUpload(
        paper_id="paper-1",
        file_name="paper-1.pdf",
        source_path="inputs/dev/paper-1.pdf",
        file_sha256="a" * 64,
    )


def make_task() -> ExtractionTask:
    return ExtractionTask(
        task_id="task-1",
        paper_id="paper-1",
        instruction="Extract conversion",
        requested_fields=[FieldName.CONVERSION],
    )


class FakeParser:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def parse(self, pdf_path: str | Path, *, paper_id: str | None = None) -> ParsedDocument:
        self.calls += 1
        if self.fail:
            raise ValueError("broken PDF")
        assert str(pdf_path).replace("\\", "/") == "inputs/dev/paper-1.pdf"
        assert paper_id == "paper-1"
        return make_document()


class FakeIndexWriter:
    def __init__(self) -> None:
        self.versions: list[str] = []

    def get_index_version(self, paper_id: str) -> str | None:
        assert paper_id == "paper-1"
        return self.versions[-1] if self.versions else None

    def replace_paper(
        self,
        *,
        paper_id: str,
        chunks: list[DocumentChunk],
        index_version: str,
    ) -> None:
        assert paper_id == "paper-1"
        assert chunks
        self.versions.append(index_version)


class FakeWorkerRepository:
    def __init__(self) -> None:
        self.task = make_task()
        self.upload = make_upload()
        self.persisted: PersistedDocument | None = None
        self.chunks: list[DocumentChunk] = []
        self.states: list[AgentState] = []
        self.records: list[ExperimentRecord] = []
        self.events: list[str] = []
        self.fail_records = False

    async def get_task(self, task_id: str) -> ExtractionTask | None:
        return self.task if task_id == self.task.task_id else None

    async def get_paper_upload(self, paper_id: str) -> PaperUpload | None:
        return self.upload if paper_id == self.upload.paper_id else None

    async def get_persisted_document(self, paper_id: str) -> PersistedDocument | None:
        return self.persisted if paper_id == self.upload.paper_id else None

    async def get_document_chunks(
        self,
        *,
        paper_id: str,
        index_version: str,
    ) -> list[DocumentChunk]:
        if self.persisted is None:
            return []
        assert paper_id == self.persisted.upload.paper_id
        assert index_version == self.persisted.manifest.index_version
        return self.chunks

    async def upsert_document(
        self,
        manifest: PaperManifest,
        chunks: list[DocumentChunk],
        document: ParsedDocument,
    ) -> None:
        self.persisted = PersistedDocument(
            upload=self.upload,
            manifest=manifest,
            document=document,
        )
        self.chunks = chunks

    async def save_agent_state(self, state: AgentState) -> None:
        self.events.append("state")
        self.states.append(state)
        self.task = self.task.model_copy(update={"status": state.status})

    async def save_experiment_records(
        self,
        *,
        task_id: str,
        records: list[ExperimentRecord],
    ) -> None:
        if self.fail_records:
            raise PersistenceError("MySQL unavailable")
        assert task_id == self.task.task_id
        self.events.append("records")
        self.records = records


class FakeIngestor:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls = 0
        chunk = DocumentChunk(
            chunk_id="chunk-1",
            paper_id="paper-1",
            pages=[1],
            source_type=SourceType.TEXT,
            content="87% conversion",
        )
        self.result = IngestedPaper(
            document=make_document(),
            chunks=(chunk,),
            index_version="v1",
            reused_snapshot=False,
        )

    async def ensure_ingested(self, upload: PaperUpload) -> IngestedPaper:
        self.calls += 1
        assert upload == make_upload()
        if self.error is not None:
            raise self.error
        return self.result


class FakeAgent:
    async def execute(self, initial_state: AgentState, *, checkpoint: object) -> AgentState:
        evidence = Evidence(
            evidence_id="evidence-1",
            paper_id="paper-1",
            chunk_id="chunk-1",
            page=1,
            source_type=SourceType.TEXT,
            evidence_text="87% conversion",
        )
        field = ExtractedField(
            field_name=FieldName.CONVERSION,
            value=QuantityValue(raw_value="87%", value=87, unit="%"),
            status=FieldStatus.EXTRACTED,
            evidence=[evidence],
            confidence=0.9,
        )
        catalyst = ExtractedField(
            field_name=FieldName.CATALYST,
            value=TextValue(raw_value="Cu/ZnO", normalized_value="Cu/ZnO"),
            status=FieldStatus.EXTRACTED,
            evidence=[
                evidence.model_copy(
                    update={
                        "evidence_id": "catalyst-evidence-1",
                        "evidence_text": "Cu/ZnO catalyst gave 87% conversion",
                    }
                )
            ],
            confidence=0.95,
        )
        running = initial_state.model_copy(update={"status": TaskStatus.EXTRACTING})
        await checkpoint(running)  # type: ignore[operator]
        return AgentState(
            task=initial_state.task,
            status=TaskStatus.COMPLETED,
            index_version=initial_state.index_version,
            extracted_fields=[catalyst, field],
            stop_reason="all_required_fields_validated",
            trace=[AgentTraceEvent(step="assess_coverage", detail="complete")],
        )


class FakeExporter:
    def __init__(self, events: list[str], *, fail: bool = False) -> None:
        self._events = events
        self._fail = fail

    async def export(
        self,
        *,
        task: ExtractionTask,
        status: TaskStatus,
        records: list[ExperimentRecord],
    ) -> ExportArtifacts:
        assert status in {TaskStatus.COMPLETED, TaskStatus.COMPLETED_WITH_REVIEW}
        assert records
        self._events.append("exports")
        if self._fail:
            raise ExportError("disk unavailable")
        paths = ProjectPaths.from_root(Path.cwd(), "data/test-worker-exports")
        return ExportArtifacts(
            task_id=task.task_id,
            source_fingerprint="a" * 64,
            paths=export_paths(paths, task.task_id),
        )


class FixedOutcomeProcessor:
    def __init__(self, outcome: ProcessOutcome) -> None:
        self.outcome = outcome
        self.calls: list[str] = []

    async def process(self, task_id: str) -> ProcessOutcome:
        self.calls.append(task_id)
        return self.outcome


def test_document_ingestion_reuses_snapshot_and_rebuilds_indexes() -> None:
    async def scenario() -> None:
        repository = FakeWorkerRepository()
        parser = FakeParser()
        writer = FakeIndexWriter()
        service = DocumentIngestionService(
            repository=repository,
            parser=parser,
            index_writers=[writer],
        )

        first = await service.ensure_ingested(make_upload())
        second = await service.ensure_ingested(make_upload())
        assert first.reused_snapshot is False
        assert second.reused_snapshot is True
        assert parser.calls == 1
        assert writer.versions == [first.index_version]
        assert repository.persisted is not None

    asyncio.run(scenario())


def test_ingestion_rechunks_legacy_snapshot_without_reparsing_pdf() -> None:
    async def scenario() -> None:
        repository = FakeWorkerRepository()
        document = make_document()
        upload = make_upload()
        repository.persisted = PersistedDocument(
            upload=upload,
            manifest=PaperManifest(
                **upload.model_dump(mode="json"),
                page_count=document.page_count,
                parse_status="completed",
                index_version="legacy-v1",
            ),
            document=document,
        )
        repository.chunks = [
            DocumentChunk(
                chunk_id="legacy-chunk",
                paper_id="paper-1",
                pages=[1],
                source_type=SourceType.TEXT,
                content="legacy grouped content",
                metadata={},
            )
        ]
        parser = FakeParser()
        writer = FakeIndexWriter()
        service = DocumentIngestionService(
            repository=repository,
            parser=parser,
            index_writers=[writer],
        )

        ingested = await service.ensure_ingested(upload)

        assert ingested.reused_snapshot is True
        assert parser.calls == 0
        assert ingested.index_version != "legacy-v1"
        assert all(
            chunk.metadata.get("chunk_schema_version") == CHUNK_SCHEMA_VERSION
            for chunk in ingested.chunks
        )
        assert repository.persisted is not None
        assert repository.persisted.manifest.index_version == ingested.index_version

    asyncio.run(scenario())


def test_ingestion_wraps_parser_failures() -> None:
    async def scenario() -> None:
        service = DocumentIngestionService(
            repository=FakeWorkerRepository(),
            parser=FakeParser(fail=True),
            index_writers=[],
        )
        try:
            await service.ensure_ingested(make_upload())
        except DocumentProcessingError as error:
            assert isinstance(error.__cause__, ValueError)
        else:
            raise AssertionError("Parser failure escaped the ingestion boundary")

    asyncio.run(scenario())


def test_task_processor_persists_results_before_completed_state() -> None:
    async def scenario() -> None:
        repository = FakeWorkerRepository()
        runtime = RedisRuntimeStore(FakeRedisClient())
        processor = TaskProcessor(
            repository=repository,
            runtime=runtime,
            ingestor=FakeIngestor(),
            agent=FakeAgent(),
            exporter=FakeExporter(repository.events),
        )

        assert await processor.process("task-1") == ProcessOutcome.ACK
        assert repository.events == ["records", "exports", "state"]
        assert repository.states[-1].status == TaskStatus.COMPLETED
        assert any(
            field.field_name == FieldName.CONVERSION for field in repository.records[0].fields
        )
        assert repository.records[0].schema_version == "2.0"
        assert repository.records[0].anchor is not None
        progress = await runtime.get_progress("task-1")
        assert progress is not None
        assert progress.percent == 100
        assert progress.status == TaskStatus.COMPLETED

    asyncio.run(scenario())


def test_expected_document_failure_becomes_terminal_failed_task() -> None:
    async def scenario() -> None:
        repository = FakeWorkerRepository()
        runtime = RedisRuntimeStore(FakeRedisClient())
        processor = TaskProcessor(
            repository=repository,
            runtime=runtime,
            ingestor=FakeIngestor(error=DocumentProcessingError("OCR unavailable")),
            agent=FakeAgent(),
            exporter=FakeExporter(repository.events),
        )

        assert await processor.process("task-1") == ProcessOutcome.ACK
        assert repository.states[-1].status == TaskStatus.FAILED
        assert repository.states[-1].stop_reason == "worker_task_failed"

    asyncio.run(scenario())


def test_persistence_failure_is_not_acknowledged() -> None:
    async def scenario() -> None:
        client = FakeRedisClient()
        runtime = RedisRuntimeStore(client)
        await runtime.ensure_consumer_group()
        await runtime.enqueue(make_task())
        repository = FakeWorkerRepository()
        repository.fail_records = True
        processor = TaskProcessor(
            repository=repository,
            runtime=runtime,
            ingestor=FakeIngestor(),
            agent=FakeAgent(),
            exporter=FakeExporter(repository.events),
        )
        worker = TaskWorker(
            runtime=runtime,
            processor=processor,
            config=WorkerConfig(consumer_name="worker-a", block_ms=0),
        )

        assert await worker.run_once() == 1
        assert client.pending
        assert repository.states == []

    asyncio.run(scenario())


def test_export_failure_is_not_acknowledged() -> None:
    async def scenario() -> None:
        client = FakeRedisClient()
        runtime = RedisRuntimeStore(client)
        await runtime.ensure_consumer_group()
        await runtime.enqueue(make_task())
        repository = FakeWorkerRepository()
        processor = TaskProcessor(
            repository=repository,
            runtime=runtime,
            ingestor=FakeIngestor(),
            agent=FakeAgent(),
            exporter=FakeExporter(repository.events, fail=True),
        )
        worker = TaskWorker(
            runtime=runtime,
            processor=processor,
            config=WorkerConfig(consumer_name="worker-a", block_ms=0),
        )

        assert await worker.run_once() == 1
        assert client.pending
        assert repository.events == ["records", "exports"]
        assert repository.states == []

    asyncio.run(scenario())


def test_worker_acknowledges_only_ack_outcome() -> None:
    async def scenario() -> None:
        client = FakeRedisClient()
        runtime = RedisRuntimeStore(client)
        await runtime.ensure_consumer_group()
        await runtime.enqueue(make_task())
        processor = FixedOutcomeProcessor(ProcessOutcome.ACK)
        worker = TaskWorker(
            runtime=runtime,
            processor=processor,
            config=WorkerConfig(consumer_name="worker-a", block_ms=0),
        )

        assert await worker.run_once() == 1
        assert processor.calls == ["task-1"]
        assert client.pending == {}

    asyncio.run(scenario())
