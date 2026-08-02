"""Replaceable embedding providers used by dense retrieval."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from chromadb.utils.embedding_functions import DefaultEmbeddingFunction


class EmbeddingProvider(Protocol):
    """Minimal boundary between retrieval storage and an embedding model."""

    @property
    def model_id(self) -> str:
        """Stable model identifier persisted with every index record."""
        ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed document chunks in input order."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """Embed one user or Agent retrieval query."""
        ...


class ChromaDefaultEmbeddingProvider:
    """Local all-MiniLM-L6-v2 provider shipped with Chroma.

    The model is downloaded on first inference. Tests inject a deterministic
    provider instead, so CI never relies on a model registry or network access.
    """

    def __init__(self) -> None:
        self._function = DefaultEmbeddingFunction()

    @property
    def model_id(self) -> str:
        return "chroma-default/all-MiniLM-L6-v2"

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        raw_embeddings = self._function(list(texts))
        return [[float(value) for value in embedding] for embedding in raw_embeddings]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]
