"""Typed inputs that cross from document processing into persistence."""

from __future__ import annotations

from pydantic import Field

from chemextract.schemas.base import StrictSchema
from chemextract.schemas.document import ParsedDocument


class PaperUpload(StrictSchema):
    """PDF identity registered by the API before expensive parsing starts."""

    paper_id: str = Field(min_length=1, max_length=128)
    file_name: str = Field(min_length=1, max_length=255)
    source_path: str = Field(min_length=1, max_length=1024)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class PaperManifest(StrictSchema):
    paper_id: str = Field(min_length=1, max_length=128)
    file_name: str = Field(min_length=1, max_length=255)
    source_path: str = Field(min_length=1, max_length=1024)
    file_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    page_count: int = Field(ge=1)
    parse_status: str = Field(min_length=1, max_length=32)
    index_version: str = Field(min_length=1, max_length=80)
    warnings: list[str] = Field(default_factory=list)


class PersistedDocument(StrictSchema):
    """Durable parsed-paper snapshot loaded by Worker and MCP processes."""

    upload: PaperUpload
    manifest: PaperManifest
    document: ParsedDocument
