"""Chunking, embeddings, Chroma, BM25, and result fusion."""

from chemextract.rag.bm25 import BM25Index
from chemextract.rag.chroma import ChromaDenseIndex, create_chroma_client
from chemextract.rag.chunking import ChunkingConfig, DocumentChunker, compute_index_version
from chemextract.rag.context import ChunkContextCatalog
from chemextract.rag.embeddings import ChromaDefaultEmbeddingProvider, EmbeddingProvider
from chemextract.rag.hybrid import EvidenceRetriever, HybridRetrievalConfig, HybridRetriever
from chemextract.rag.tokenization import normalize_chemical_text, tokenize_chemical_text

__all__ = [
    "BM25Index",
    "ChromaDefaultEmbeddingProvider",
    "ChromaDenseIndex",
    "ChunkContextCatalog",
    "ChunkingConfig",
    "DocumentChunker",
    "EmbeddingProvider",
    "EvidenceRetriever",
    "HybridRetrievalConfig",
    "HybridRetriever",
    "compute_index_version",
    "create_chroma_client",
    "normalize_chemical_text",
    "tokenize_chemical_text",
]
