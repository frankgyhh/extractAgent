"""Local ChemExtract MCP server entry point."""

from __future__ import annotations

from pathlib import Path

from chemextract.core import ProjectPaths, Settings
from chemextract.database import (
    SqlAlchemyRepository,
    build_mysql_url,
    create_database_engine,
    create_session_factory,
)
from chemextract.document import LazyPaddlePageOcrProcessor
from chemextract.mcp_server.server import create_mcp_server
from chemextract.rag import (
    BM25Index,
    ChromaDefaultEmbeddingProvider,
    ChromaDenseIndex,
    ChunkContextCatalog,
    HybridRetriever,
    create_chroma_client,
)
from chemextract.runtime import create_redis_runtime
from chemextract.services import InMemoryChemExtractTools, PersistentChemExtractTools


def build_local_backend(settings: Settings | None = None) -> InMemoryChemExtractTools:
    """Build a single-process backend for local learning and protocol testing."""

    resolved_settings = settings or Settings()
    project_root = Path(__file__).resolve().parents[2]
    paths = ProjectPaths.from_root(project_root, resolved_settings.data_dir)
    paths.ensure_runtime_dirs()
    sparse = BM25Index()
    dense = ChromaDenseIndex(
        embedding_provider=ChromaDefaultEmbeddingProvider(),
        client=create_chroma_client(
            mode=resolved_settings.chroma_mode,
            persist_directory=paths.indexes / "chroma",
            host=resolved_settings.chroma_host,
            port=resolved_settings.chroma_port,
            ssl=resolved_settings.chroma_ssl,
        ),
    )
    context = ChunkContextCatalog()
    hybrid = HybridRetriever(sparse_retriever=sparse, dense_retriever=dense)
    return InMemoryChemExtractTools(
        retriever=hybrid,
        context_catalog=context,
        index_writers=[sparse, dense],
        ocr_processor=LazyPaddlePageOcrProcessor(),
    )


def build_persistent_backend(
    settings: Settings | None = None,
) -> PersistentChemExtractTools:
    """Build the independent MCP backend over shared MySQL and Chroma state."""

    resolved = settings or Settings()
    repository = SqlAlchemyRepository(
        create_session_factory(create_database_engine(build_mysql_url(resolved)))
    )
    return PersistentChemExtractTools(
        repository=repository,
        backend=build_local_backend(resolved),
        retrieval_cache=create_redis_runtime(resolved),
    )


def main() -> None:
    settings = Settings()
    server = create_mcp_server(
        build_persistent_backend(settings),
        host=settings.mcp_host,
        port=settings.mcp_port,
    )
    server.run(transport="streamable-http")


if __name__ == "__main__":
    main()
