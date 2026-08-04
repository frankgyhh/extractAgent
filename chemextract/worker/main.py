"""Production-style composition root for the independent worker process."""

from __future__ import annotations

import asyncio
import os
import socket
from pathlib import Path

from chemextract.core import ProjectPaths, Settings, configure_logging
from chemextract.database import (
    SqlAlchemyRepository,
    build_mysql_url,
    create_database_engine,
    create_session_factory,
)
from chemextract.document import AdaptivePdfParser, LazyPaddleOcrEngine
from chemextract.exporters import FileResultExporter
from chemextract.rag import ChromaDefaultEmbeddingProvider, ChromaDenseIndex, create_chroma_client
from chemextract.runtime import create_redis_runtime
from chemextract.worker.agent_runner import LiveAgentRunner
from chemextract.worker.consumer import TaskWorker, WorkerConfig
from chemextract.worker.ingestion import DocumentIngestionService
from chemextract.worker.processor import TaskProcessor


async def run_worker(settings: Settings | None = None) -> None:
    resolved = settings or Settings()
    project_root = Path(__file__).resolve().parents[2]
    paths = ProjectPaths.from_root(project_root, resolved.data_dir)
    paths.ensure_runtime_dirs()
    engine = create_database_engine(build_mysql_url(resolved))
    repository = SqlAlchemyRepository(create_session_factory(engine))
    runtime = create_redis_runtime(resolved)
    chroma_client = create_chroma_client(
        mode=resolved.chroma_mode,
        persist_directory=paths.indexes / "chroma",
        host=resolved.chroma_host,
        port=resolved.chroma_port,
        ssl=resolved.chroma_ssl,
    )
    dense_index = ChromaDenseIndex(
        embedding_provider=ChromaDefaultEmbeddingProvider(),
        client=chroma_client,
    )
    ingestor = DocumentIngestionService(
        repository=repository,
        parser=AdaptivePdfParser(ocr_engine=LazyPaddleOcrEngine()),
        index_writers=[dense_index],
    )
    processor = TaskProcessor(
        repository=repository,
        runtime=runtime,
        ingestor=ingestor,
        agent=LiveAgentRunner(resolved),
        exporter=FileResultExporter(paths),
    )
    consumer_name = f"{socket.gethostname()}-{os.getpid()}"
    worker = TaskWorker(
        runtime=runtime,
        processor=processor,
        config=WorkerConfig(consumer_name=consumer_name),
    )
    try:
        await worker.run_forever()
    finally:
        await runtime.close()
        await engine.dispose()


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    asyncio.run(run_worker(settings))


if __name__ == "__main__":
    main()
