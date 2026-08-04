"""Idempotent PDF parsing, chunking, indexing, and durable snapshot publication."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from chemextract.core.errors import DocumentProcessingError
from chemextract.database import PaperManifest, PaperUpload, PersistedDocument
from chemextract.rag import DocumentChunker, chunks_use_current_schema, compute_index_version
from chemextract.schemas import DocumentChunk, ParsedDocument


class PdfParser(Protocol):
    def parse(self, pdf_path: str | Path, *, paper_id: str | None = None) -> ParsedDocument: ...


class IndexWriter(Protocol):
    def get_index_version(self, paper_id: str) -> str | None: ...

    def replace_paper(
        self,
        *,
        paper_id: str,
        chunks: list[DocumentChunk],
        index_version: str,
    ) -> None: ...


class IngestionRepository(Protocol):
    async def get_persisted_document(self, paper_id: str) -> PersistedDocument | None: ...

    async def get_document_chunks(
        self,
        *,
        paper_id: str,
        index_version: str,
    ) -> list[DocumentChunk]: ...

    async def upsert_document(
        self,
        manifest: PaperManifest,
        chunks: list[DocumentChunk],
        document: ParsedDocument,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class IngestedPaper:
    document: ParsedDocument
    chunks: tuple[DocumentChunk, ...]
    index_version: str
    reused_snapshot: bool


class DocumentIngestionService:
    """Build one complete paper version and make retries safe."""

    def __init__(
        self,
        *,
        repository: IngestionRepository,
        parser: PdfParser,
        index_writers: list[IndexWriter],
        chunker: DocumentChunker | None = None,
    ) -> None:
        self._repository = repository
        self._parser = parser
        self._index_writers = tuple(index_writers)
        self._chunker = chunker or DocumentChunker()

    async def ensure_ingested(self, upload: PaperUpload) -> IngestedPaper:
        persisted = await self._repository.get_persisted_document(upload.paper_id)
        if persisted is not None:
            chunks = await self._repository.get_document_chunks(
                paper_id=upload.paper_id,
                index_version=persisted.manifest.index_version,
            )
            if not chunks:
                raise DocumentProcessingError("Persisted paper has no current document chunks")
            index_version = persisted.manifest.index_version
            if not chunks_use_current_schema(chunks):
                chunks = self._chunker.chunk(persisted.document.blocks)
                if not chunks:
                    raise DocumentProcessingError("Re-chunking persisted paper produced no chunks")
                index_version = compute_index_version(chunks)
                await self._publish_indexes(upload.paper_id, chunks, index_version)
                manifest = persisted.manifest.model_copy(update={"index_version": index_version})
                await self._repository.upsert_document(
                    manifest,
                    chunks,
                    persisted.document,
                )
            else:
                await self._publish_indexes(upload.paper_id, chunks, index_version)
            return IngestedPaper(
                document=persisted.document,
                chunks=tuple(chunks),
                index_version=index_version,
                reused_snapshot=True,
            )

        try:
            document = await asyncio.to_thread(
                self._parser.parse,
                upload.source_path,
                paper_id=upload.paper_id,
            )
            chunks = self._chunker.chunk(document.blocks)
            if not chunks:
                raise DocumentProcessingError("PDF parsing produced no retrievable chunks")
            index_version = compute_index_version(chunks)
            await self._publish_indexes(upload.paper_id, chunks, index_version)
            manifest = PaperManifest(
                **upload.model_dump(mode="json"),
                page_count=document.page_count,
                parse_status="completed",
                index_version=index_version,
                warnings=document.warnings,
            )
            await self._repository.upsert_document(manifest, chunks, document)
        except DocumentProcessingError:
            raise
        except Exception as error:
            raise DocumentProcessingError(
                f"Could not ingest PDF: {type(error).__name__}: {error}"
            ) from error
        return IngestedPaper(
            document=document,
            chunks=tuple(chunks),
            index_version=index_version,
            reused_snapshot=False,
        )

    async def _publish_indexes(
        self,
        paper_id: str,
        chunks: list[DocumentChunk],
        index_version: str,
    ) -> None:
        for writer in self._index_writers:
            current_version = await asyncio.to_thread(writer.get_index_version, paper_id)
            if current_version == index_version:
                continue
            await asyncio.to_thread(
                writer.replace_paper,
                paper_id=paper_id,
                chunks=chunks,
                index_version=index_version,
            )
