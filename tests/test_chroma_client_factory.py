"""Composition tests for embedded development and shared Docker Chroma clients."""

from pathlib import Path
from unittest.mock import patch

import pytest

from chemextract.rag.chroma import create_chroma_client


def test_embedded_mode_uses_persistent_client() -> None:
    sentinel = object()
    with patch(
        "chemextract.rag.chroma.chromadb.PersistentClient",
        return_value=sentinel,
    ) as factory:
        client = create_chroma_client(
            mode="embedded",
            persist_directory=Path("data/indexes/chroma"),
            host="unused",
            port=8000,
        )

    assert client is sentinel
    factory.assert_called_once_with(path=Path("data/indexes/chroma"))


def test_http_mode_uses_shared_server_client() -> None:
    sentinel = object()
    with patch("chemextract.rag.chroma.chromadb.HttpClient", return_value=sentinel) as factory:
        client = create_chroma_client(
            mode="http",
            persist_directory=Path("unused"),
            host="chroma",
            port=8000,
            ssl=False,
        )

    assert client is sentinel
    factory.assert_called_once_with(host="chroma", port=8000, ssl=False)


def test_unknown_chroma_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported Chroma mode"):
        create_chroma_client(
            mode="memory",
            persist_directory=Path("unused"),
            host="unused",
            port=8000,
        )
