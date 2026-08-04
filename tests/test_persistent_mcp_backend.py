"""Cross-process MCP hydration through a durable parsed-document snapshot."""

from __future__ import annotations

import asyncio

from mcp.shared.memory import create_connected_server_and_client_session

from chemextract.database import PaperManifest, PaperUpload, PersistedDocument
from chemextract.mcp_server import create_mcp_server
from chemextract.rag import DocumentChunker
from chemextract.schemas import DocumentChunk, ParsedDocument, RetrievalHit, RetrievalRequest
from chemextract.services import PersistentChemExtractTools
from tests.test_mcp_tools import make_backend, make_document


class FakeSnapshotRepository:
    def __init__(self) -> None:
        document = make_document()
        upload = PaperUpload(
            paper_id=document.paper_id,
            file_name="paper-1.pdf",
            source_path=document.source_path,
            file_sha256="a" * 64,
        )
        self.persisted = PersistedDocument(
            upload=upload,
            manifest=PaperManifest(
                **upload.model_dump(mode="json"),
                page_count=document.page_count,
                parse_status="completed",
                index_version="v1",
            ),
            document=document,
        )
        self.reads = 0
        self.writes = 0

    async def get_persisted_document(self, paper_id: str) -> PersistedDocument | None:
        self.reads += 1
        return self.persisted if paper_id == self.persisted.upload.paper_id else None

    async def upsert_document(
        self,
        manifest: PaperManifest,
        chunks: list[DocumentChunk],
        document: ParsedDocument,
    ) -> None:
        assert chunks == DocumentChunker().chunk(document.blocks)
        self.persisted = PersistedDocument(
            upload=self.persisted.upload,
            manifest=manifest,
            document=document,
        )
        self.writes += 1


class FakeRetrievalCache:
    def __init__(self) -> None:
        self.entries: dict[str, list[RetrievalHit]] = {}
        self.hits = 0
        self.writes = 0

    async def get_retrieval_cache(
        self,
        request: RetrievalRequest,
    ) -> list[RetrievalHit] | None:
        cached = self.entries.get(request.model_dump_json())
        if cached is not None:
            self.hits += 1
        return cached

    async def save_retrieval_cache(
        self,
        request: RetrievalRequest,
        hits: list[RetrievalHit],
    ) -> None:
        self.entries[request.model_dump_json()] = hits
        self.writes += 1


def test_async_mcp_backend_hydrates_and_persists_ocr_updates() -> None:
    async def scenario() -> None:
        repository = FakeSnapshotRepository()
        backend = PersistentChemExtractTools(
            repository=repository,
            backend=make_backend(),
        )
        server = create_mcp_server(backend)

        async with create_connected_server_and_client_session(server) as session:
            await session.initialize()
            inspection = await session.call_tool("inspect_document", {"paper_id": "paper-1"})
            assert inspection.isError is False
            assert inspection.structuredContent is not None
            assert inspection.structuredContent["index_version"] == "v1"

            search = await session.call_tool(
                "search_evidence",
                {"paper_id": "paper-1", "query": "conversion", "index_version": "v1"},
            )
            assert search.isError is False
            assert search.structuredContent is not None
            assert search.structuredContent["hits"]

            ocr = await session.call_tool(
                "ocr_page",
                {"paper_id": "paper-1", "page": 2, "index_version": "v1"},
            )
            assert ocr.isError is False
            assert ocr.structuredContent is not None
            assert ocr.structuredContent["applied"] is True

        assert repository.reads >= 3
        assert repository.writes == 1
        assert repository.persisted.manifest.index_version != "v1"

    asyncio.run(scenario())


def test_versioned_searches_reuse_retrieval_cache() -> None:
    async def scenario() -> None:
        cache = FakeRetrievalCache()
        backend = PersistentChemExtractTools(
            repository=FakeSnapshotRepository(),
            backend=make_backend(),
            retrieval_cache=cache,
        )
        request = RetrievalRequest(
            paper_id="paper-1",
            query="Ru/C conversion",
            index_version="v1",
        )

        first = await backend.search_evidence(request)
        second = await backend.search_evidence(request)

        assert first == second
        assert cache.writes == 1
        assert cache.hits == 1

    asyncio.run(scenario())
