"""Local ChemExtract MCP server entry point."""

from __future__ import annotations

from pathlib import Path

from chemextract.core import ProjectPaths, Settings
from chemextract.document import LazyPaddlePageOcrProcessor
from chemextract.mcp_server.server import create_mcp_server
from chemextract.rag import (
    BM25Index,
    ChromaDefaultEmbeddingProvider,
    ChromaDenseIndex,
    ChunkContextCatalog,
    HybridRetriever,
)
from chemextract.services import InMemoryChemExtractTools


def build_local_backend(settings: Settings | None = None) -> InMemoryChemExtractTools:
    """Build a single-process backend for local learning and protocol testing."""

    resolved_settings = settings or Settings()
    project_root = Path(__file__).resolve().parents[2]
    paths = ProjectPaths.from_root(project_root, resolved_settings.data_dir)
    paths.ensure_runtime_dirs()
    sparse = BM25Index()
    dense = ChromaDenseIndex(
        embedding_provider=ChromaDefaultEmbeddingProvider(),
        persist_directory=paths.indexes / "chroma",
    )
    context = ChunkContextCatalog()
    hybrid = HybridRetriever(sparse_retriever=sparse, dense_retriever=dense)
    return InMemoryChemExtractTools(
        retriever=hybrid,
        context_catalog=context,
        index_writers=[sparse, dense],
        ocr_processor=LazyPaddlePageOcrProcessor(),
    )


def main() -> None:
    server = create_mcp_server(build_local_backend())
    server.run(transport="streamable-http")


if __name__ == "__main__":
    main()
