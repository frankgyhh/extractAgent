"""Integration tests for the Chroma dense retrieval boundary."""

from __future__ import annotations

import math
import unittest
from collections.abc import Sequence
from uuid import uuid4

import chromadb
from chromadb.config import Settings

from chemextract.core.errors import IndexVersionMismatchError, RetrievalError
from chemextract.rag import ChromaDenseIndex
from chemextract.schemas import DocumentChunk, RetrievalRequest, SourceType


class DeterministicEmbeddingProvider:
    """Tiny semantic feature encoder; no model download is needed in CI."""

    @property
    def model_id(self) -> str:
        return "test/semantic-features-v1"

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)

    @staticmethod
    def _embed(text: str) -> list[float]:
        lowered = text.casefold()
        activity = float(any(term in lowered for term in ("activity", "conversion", "performance")))
        structure = float(any(term in lowered for term in ("surface", "area", "porosity")))
        aldehyde = float(any(term in lowered for term in ("aldehyde", "acetaldehyde", "ach")))
        vector = [activity, structure, aldehyde]
        norm = math.sqrt(sum(value * value for value in vector)) or 1.0
        return [value / norm for value in vector]


def make_chunk(
    chunk_id: str,
    content: str,
    *,
    paper_id: str = "paper-1",
    page: int = 1,
    source_type: SourceType = SourceType.TEXT,
) -> DocumentChunk:
    return DocumentChunk(
        chunk_id=chunk_id,
        paper_id=paper_id,
        pages=[page],
        source_type=source_type,
        content=content,
        block_ids=[f"block-{chunk_id}"],
    )


class BrokenEmbeddingProvider(DeterministicEmbeddingProvider):
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return []


class ChromaDenseIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = chromadb.EphemeralClient(
            settings=Settings(anonymized_telemetry=False, is_persistent=False)
        )
        self.index = ChromaDenseIndex(
            embedding_provider=DeterministicEmbeddingProvider(),
            client=self.client,
            collection_name=f"test_{uuid4().hex}",
        )
        self.chunks = [
            make_chunk("activity", "The catalyst achieved high ethanol conversion.", page=2),
            make_chunk("surface", "BET analysis measured the porous surface area.", page=4),
            make_chunk(
                "table",
                "Catalyst | AcH selectivity | Initial rate",
                page=7,
                source_type=SourceType.TABLE,
            ),
        ]
        self.index.replace_paper(
            paper_id="paper-1",
            chunks=self.chunks,
            index_version="sha256:v1",
        )

    def test_semantic_paraphrase_ranks_relevant_chunk_first(self) -> None:
        hits = self.index.search(
            RetrievalRequest(
                paper_id="paper-1",
                query="Which material showed the best catalytic performance?",
                top_k=2,
            )
        )

        self.assertEqual(hits[0].chunk.chunk_id, "activity")
        self.assertEqual(hits[0].rank, 1)
        self.assertEqual(hits[0].component_scores["dense"], hits[0].score)

    def test_paper_page_and_source_filters_are_enforced(self) -> None:
        self.index.replace_paper(
            paper_id="paper-2",
            chunks=[make_chunk("foreign", "Acetaldehyde", paper_id="paper-2")],
            index_version="sha256:v2",
        )
        hits = self.index.search(
            RetrievalRequest(
                paper_id="paper-1",
                query="aldehyde result",
                pages=[7],
                source_types=[SourceType.TABLE],
            )
        )

        self.assertEqual([hit.chunk.chunk_id for hit in hits], ["table"])
        self.assertTrue(all(hit.chunk.paper_id == "paper-1" for hit in hits))

    def test_replace_removes_stale_chunks_and_checks_version(self) -> None:
        replacement = make_chunk("replacement", "Improved conversion performance")
        self.index.replace_paper(
            paper_id="paper-1",
            chunks=[replacement],
            index_version="sha256:new",
        )

        self.assertEqual(self.index.get_index_version("paper-1"), "sha256:new")
        hits = self.index.search(RetrievalRequest(paper_id="paper-1", query="performance"))
        self.assertEqual([hit.chunk.chunk_id for hit in hits], ["replacement"])
        with self.assertRaises(IndexVersionMismatchError):
            self.index.search(
                RetrievalRequest(
                    paper_id="paper-1",
                    query="performance",
                    index_version="sha256:v1",
                )
            )

    def test_delete_and_missing_paper_contract(self) -> None:
        self.assertTrue(self.index.has_paper("paper-1"))
        self.assertTrue(self.index.delete_paper("paper-1"))
        self.assertFalse(self.index.delete_paper("paper-1"))
        self.assertFalse(self.index.has_paper("paper-1"))
        with self.assertRaises(RetrievalError):
            self.index.search(RetrievalRequest(paper_id="paper-1", query="surface"))

    def test_invalid_input_and_provider_output_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ChromaDenseIndex(
                embedding_provider=DeterministicEmbeddingProvider(),
                client=self.client,
                persist_directory="chroma",
                collection_name=f"test_{uuid4().hex}",
            )
        with self.assertRaises(RetrievalError):
            self.index.replace_paper(paper_id="paper-1", chunks=[], index_version="v2")
        broken = ChromaDenseIndex(
            embedding_provider=BrokenEmbeddingProvider(),
            client=self.client,
            collection_name=f"test_{uuid4().hex}",
        )
        with self.assertRaises(RetrievalError):
            broken.replace_paper(
                paper_id="paper-1",
                chunks=[make_chunk("broken", "text")],
                index_version="v1",
            )


if __name__ == "__main__":
    unittest.main()
