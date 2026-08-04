"""Chroma-backed, paper-scoped dense evidence retrieval."""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

import chromadb
from chromadb.api import ClientAPI
from chromadb.api.models.Collection import Collection

from chemextract.core.errors import IndexVersionMismatchError, RetrievalError
from chemextract.rag.embeddings import EmbeddingProvider
from chemextract.schemas import (
    DocumentChunk,
    RetrievalHit,
    RetrievalRequest,
    RetrieverType,
)


def create_chroma_client(
    *,
    mode: str,
    persist_directory: str | Path,
    host: str,
    port: int,
    ssl: bool = False,
) -> ClientAPI:
    """Create either a local persistent client or a shared Chroma HTTP client."""

    if mode == "embedded":
        return chromadb.PersistentClient(path=Path(persist_directory))
    if mode == "http":
        return chromadb.HttpClient(host=host, port=port, ssl=ssl)
    raise ValueError(f"Unsupported Chroma mode: {mode!r}")


class ChromaDenseIndex:
    """Persist chunks in Chroma and query explicit cosine embeddings."""

    def __init__(
        self,
        *,
        embedding_provider: EmbeddingProvider,
        persist_directory: str | Path | None = None,
        client: ClientAPI | None = None,
        collection_name: str = "chemextract_chunks",
    ) -> None:
        if client is not None and persist_directory is not None:
            raise ValueError("Provide either client or persist_directory, not both")
        self._embedding_provider = embedding_provider
        self._client = client or chromadb.PersistentClient(path=Path(persist_directory or "chroma"))
        try:
            self._collection: Collection = self._client.get_or_create_collection(
                name=collection_name,
                embedding_function=None,
                configuration={"hnsw": {"space": "cosine"}},
                metadata={"embedding_model": embedding_provider.model_id},
            )
        except Exception as error:
            raise RetrievalError("Failed to initialize the Chroma collection") from error
        configured_model = (self._collection.metadata or {}).get("embedding_model")
        if configured_model != embedding_provider.model_id:
            raise RetrievalError(
                "Chroma collection embedding model does not match the configured provider"
            )

    def replace_paper(
        self,
        *,
        paper_id: str,
        chunks: list[DocumentChunk],
        index_version: str,
    ) -> None:
        """Upsert one complete paper version, then remove its stale chunk IDs."""

        self._validate_index_input(paper_id, chunks, index_version)
        embeddings = self._embedding_provider.embed_documents([chunk.content for chunk in chunks])
        self._validate_embeddings(embeddings, expected_count=len(chunks))
        chroma_embeddings: list[Sequence[float] | Sequence[int]] = [
            embedding for embedding in embeddings
        ]

        try:
            previous = self._collection.get(
                where={"paper_id": paper_id},
                include=[],
            )
            previous_ids = set(previous["ids"])
            current_ids = {chunk.chunk_id for chunk in chunks}
            self._collection.upsert(
                ids=[chunk.chunk_id for chunk in chunks],
                embeddings=chroma_embeddings,
                documents=[chunk.content for chunk in chunks],
                metadatas=[
                    {
                        "paper_id": chunk.paper_id,
                        "index_version": index_version,
                        "embedding_model": self._embedding_provider.model_id,
                        "source_type": chunk.source_type.value,
                        "pages": ",".join(str(page) for page in chunk.pages),
                        "chunk_json": chunk.model_dump_json(),
                    }
                    for chunk in chunks
                ],
            )
            stale_ids = sorted(previous_ids - current_ids)
            if stale_ids:
                self._collection.delete(ids=stale_ids)
        except Exception as error:
            raise RetrievalError(
                f"Failed to replace Chroma index for paper '{paper_id}'"
            ) from error

    def search(self, request: RetrievalRequest) -> list[RetrievalHit]:
        """Run cosine similarity search after enforcing paper and metadata filters."""

        candidates = self._load_candidates(request)
        if not candidates:
            return []
        query_embedding = self._embedding_provider.embed_query(request.query)
        self._validate_embeddings([query_embedding], expected_count=1)
        chroma_query_embeddings: list[Sequence[float] | Sequence[int]] = [query_embedding]
        try:
            result = self._collection.query(
                query_embeddings=chroma_query_embeddings,
                ids=[chunk.chunk_id for chunk in candidates],
                n_results=min(request.top_k, len(candidates)),
                include=["metadatas", "distances"],
            )
        except Exception as error:
            raise RetrievalError(f"Chroma query failed for paper '{request.paper_id}'") from error

        metadatas = result["metadatas"]
        distances = result["distances"]
        if not metadatas or not distances:
            return []
        hits: list[RetrievalHit] = []
        for rank, (metadata, distance) in enumerate(
            zip(metadatas[0], distances[0], strict=True),
            start=1,
        ):
            if metadata is None:
                raise RetrievalError("Chroma returned a result without metadata")
            chunk_json = metadata.get("chunk_json")
            if not isinstance(chunk_json, str):
                raise RetrievalError("Chroma result is missing serialized chunk metadata")
            chunk = DocumentChunk.model_validate_json(chunk_json)
            similarity = max(0.0, 1.0 - float(distance))
            hits.append(
                RetrievalHit(
                    chunk=chunk,
                    score=similarity,
                    rank=rank,
                    retriever=RetrieverType.DENSE,
                    component_scores={"dense": similarity},
                )
            )
        return hits

    def delete_paper(self, paper_id: str) -> bool:
        try:
            existing = self._collection.get(where={"paper_id": paper_id}, include=[])
            ids = existing["ids"]
            if not ids:
                return False
            self._collection.delete(ids=ids)
            return True
        except Exception as error:
            raise RetrievalError(f"Failed to delete Chroma index for paper '{paper_id}'") from error

    def has_paper(self, paper_id: str) -> bool:
        try:
            return bool(
                self._collection.get(
                    where={"paper_id": paper_id},
                    limit=1,
                    include=[],
                )["ids"]
            )
        except Exception as error:
            raise RetrievalError(f"Failed to inspect Chroma paper '{paper_id}'") from error

    def get_index_version(self, paper_id: str) -> str | None:
        records = self._get_paper_records(paper_id)
        if not records:
            return None
        versions = self._metadata_versions(records)
        if len(versions) != 1:
            raise RetrievalError(f"Paper '{paper_id}' contains mixed Chroma index versions")
        return next(iter(versions))

    def _load_candidates(self, request: RetrievalRequest) -> list[DocumentChunk]:
        records = self._get_paper_records(request.paper_id)
        if not records:
            raise RetrievalError(f"No Chroma index exists for paper '{request.paper_id}'")
        versions = self._metadata_versions(records)
        if len(versions) != 1:
            raise RetrievalError(f"Paper '{request.paper_id}' contains mixed Chroma index versions")
        actual_version = next(iter(versions))
        if request.index_version is not None and request.index_version != actual_version:
            raise IndexVersionMismatchError(
                f"Requested index version '{request.index_version}' does not match "
                f"'{actual_version}' for paper '{request.paper_id}'"
            )

        allowed_pages = set(request.pages)
        allowed_sources = set(request.source_types)
        candidates: list[DocumentChunk] = []
        for metadata in records:
            chunk_json = metadata.get("chunk_json")
            if not isinstance(chunk_json, str):
                raise RetrievalError("Chroma record is missing serialized chunk metadata")
            chunk = DocumentChunk.model_validate_json(chunk_json)
            if allowed_pages and allowed_pages.isdisjoint(chunk.pages):
                continue
            if allowed_sources and chunk.source_type not in allowed_sources:
                continue
            if request.table_id is not None and chunk.table_id != request.table_id:
                continue
            if request.row_start is not None and not _overlaps_requested_rows(
                chunk,
                request.row_start,
                request.row_end,
            ):
                continue
            candidates.append(chunk)
        return candidates

    def _get_paper_records(self, paper_id: str) -> list[dict[str, object]]:
        try:
            result = self._collection.get(
                where={"paper_id": paper_id},
                include=["metadatas"],
            )
        except Exception as error:
            raise RetrievalError(f"Failed to read Chroma paper '{paper_id}'") from error
        metadatas = result["metadatas"] or []
        return [dict(metadata) for metadata in metadatas if metadata is not None]

    @staticmethod
    def _metadata_versions(records: Sequence[dict[str, object]]) -> set[str]:
        versions = {record.get("index_version") for record in records}
        if not all(isinstance(version, str) for version in versions):
            raise RetrievalError("Chroma record is missing an index version")
        return {str(version) for version in versions}

    @staticmethod
    def _validate_index_input(
        paper_id: str,
        chunks: list[DocumentChunk],
        index_version: str,
    ) -> None:
        if not paper_id.strip():
            raise RetrievalError("paper_id cannot be empty")
        if not index_version.strip():
            raise RetrievalError("index_version cannot be empty")
        if not chunks:
            raise RetrievalError("Cannot index a paper without chunks")
        if any(chunk.paper_id != paper_id for chunk in chunks):
            raise RetrievalError("Every chunk must belong to the indexed paper")
        chunk_ids = [chunk.chunk_id for chunk in chunks]
        if len(chunk_ids) != len(set(chunk_ids)):
            raise RetrievalError("Chunk IDs must be unique within a paper index")

    @staticmethod
    def _validate_embeddings(
        embeddings: Sequence[Sequence[float]],
        *,
        expected_count: int,
    ) -> None:
        if len(embeddings) != expected_count:
            raise RetrievalError("Embedding provider returned the wrong vector count")
        dimensions = {len(embedding) for embedding in embeddings}
        if dimensions == {0} or len(dimensions) != 1:
            raise RetrievalError("Embedding vectors must have one non-zero dimension")
        if any(not math.isfinite(value) for embedding in embeddings for value in embedding):
            raise RetrievalError("Embedding vectors must contain only finite values")


def _overlaps_requested_rows(
    chunk: DocumentChunk,
    row_start: int,
    row_end: int | None,
) -> bool:
    chunk_start = chunk.metadata.get("row_start")
    chunk_end = chunk.metadata.get("row_end")
    if not isinstance(chunk_start, int) or not isinstance(chunk_end, int):
        return False
    requested_end = row_end if row_end is not None else row_start
    return not (chunk_end < row_start or chunk_start > requested_end)
