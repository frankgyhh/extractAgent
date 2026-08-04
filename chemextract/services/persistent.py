"""Database-backed lazy document loading for the independent MCP process."""

from __future__ import annotations

import asyncio
from typing import Protocol

from chemextract.core.errors import RetrievalError
from chemextract.database import PaperManifest, PersistedDocument
from chemextract.schemas import (
    ContextBundle,
    CoverageAssessmentRequest,
    CoverageAssessmentResult,
    DocumentChunk,
    DocumentInspection,
    FieldValidationRequest,
    FieldValidationResult,
    OcrPageRequest,
    OcrPageResult,
    PageContextRequest,
    ParsedDocument,
    RetrievalHit,
    RetrievalRequest,
    SearchEvidenceResult,
    TableContextRequest,
)
from chemextract.services.tools import InMemoryChemExtractTools


class DocumentSnapshotRepository(Protocol):
    async def get_persisted_document(self, paper_id: str) -> PersistedDocument | None: ...

    async def upsert_document(
        self,
        manifest: PaperManifest,
        chunks: list[DocumentChunk],
        document: ParsedDocument,
    ) -> None: ...


class RetrievalCache(Protocol):
    async def get_retrieval_cache(
        self,
        request: RetrievalRequest,
    ) -> list[RetrievalHit] | None: ...

    async def save_retrieval_cache(
        self,
        request: RetrievalRequest,
        hits: list[RetrievalHit],
    ) -> None: ...


class PersistentChemExtractTools:
    """Hydrate deterministic tool state from MySQL when a paper is first used."""

    def __init__(
        self,
        *,
        repository: DocumentSnapshotRepository,
        backend: InMemoryChemExtractTools,
        retrieval_cache: RetrievalCache | None = None,
    ) -> None:
        self._repository = repository
        self._backend = backend
        self._retrieval_cache = retrieval_cache
        self._loaded_versions: dict[str, str] = {}
        self._load_lock = asyncio.Lock()

    async def inspect_document(self, paper_id: str) -> DocumentInspection:
        await self._ensure_loaded(paper_id)
        return await asyncio.to_thread(self._backend.inspect_document, paper_id)

    async def search_evidence(self, request: RetrievalRequest) -> SearchEvidenceResult:
        await self._ensure_loaded(request.paper_id)
        if self._retrieval_cache is not None and request.index_version is not None:
            cached = await self._retrieval_cache.get_retrieval_cache(request)
            if cached is not None:
                return SearchEvidenceResult(
                    paper_id=request.paper_id,
                    query=request.query,
                    index_version=request.index_version,
                    hits=cached,
                )
        result = await asyncio.to_thread(self._backend.search_evidence, request)
        if self._retrieval_cache is not None and request.index_version is not None:
            await self._retrieval_cache.save_retrieval_cache(request, result.hits)
        return result

    async def get_page_context(self, request: PageContextRequest) -> ContextBundle:
        await self._ensure_loaded(request.paper_id)
        return await asyncio.to_thread(self._backend.get_page_context, request)

    async def get_table_context(self, request: TableContextRequest) -> ContextBundle:
        await self._ensure_loaded(request.paper_id)
        return await asyncio.to_thread(self._backend.get_table_context, request)

    async def ocr_page(self, request: OcrPageRequest) -> OcrPageResult:
        persisted = await self._ensure_loaded(request.paper_id)
        result = await asyncio.to_thread(self._backend.ocr_page, request)
        if result.applied:
            document, chunks, version = self._backend.snapshot(request.paper_id)
            manifest = persisted.manifest.model_copy(
                update={
                    "page_count": document.page_count,
                    "index_version": version,
                    "warnings": document.warnings,
                }
            )
            await self._repository.upsert_document(manifest, chunks, document)
            self._loaded_versions[request.paper_id] = version
        return result

    async def validate_field(self, request: FieldValidationRequest) -> FieldValidationResult:
        await self._ensure_loaded(request.paper_id)
        return await asyncio.to_thread(self._backend.validate_field, request)

    async def assess_coverage(
        self,
        request: CoverageAssessmentRequest,
    ) -> CoverageAssessmentResult:
        await self._ensure_loaded(request.paper_id)
        return await asyncio.to_thread(self._backend.assess_coverage, request)

    async def _ensure_loaded(self, paper_id: str) -> PersistedDocument:
        persisted = await self._repository.get_persisted_document(paper_id)
        if persisted is None:
            raise RetrievalError(f"Paper '{paper_id}' has not completed parsing")
        version = persisted.manifest.index_version
        if self._loaded_versions.get(paper_id) == version:
            return persisted
        async with self._load_lock:
            if self._loaded_versions.get(paper_id) != version:
                await asyncio.to_thread(
                    self._backend.ingest_document,
                    persisted.document,
                    index_version=version,
                )
                self._loaded_versions[paper_id] = version
        return persisted
