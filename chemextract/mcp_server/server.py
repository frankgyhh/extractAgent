"""FastMCP transport adapter exposing the seven ChemExtract tools."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from chemextract.schemas import (
    ContextBundle,
    CoverageAssessmentRequest,
    CoverageAssessmentResult,
    DocumentInspection,
    Evidence,
    ExtractedField,
    FieldName,
    FieldValidationRequest,
    FieldValidationResult,
    FieldValue,
    OcrPageRequest,
    OcrPageResult,
    PageContextRequest,
    RetrievalRequest,
    SearchEvidenceResult,
    SourceType,
    TableContextRequest,
)
from chemextract.services import AsyncChemExtractToolBackend, ChemExtractToolBackend


def create_mcp_server(
    backend: ChemExtractToolBackend | AsyncChemExtractToolBackend,
    *,
    host: str = "127.0.0.1",
    port: int = 8001,
) -> FastMCP:
    """Create a stateless Streamable HTTP server around a typed backend."""

    server = FastMCP(
        "ChemExtract MCP Server",
        instructions=(
            "Use these tools only for registered chemistry PDFs. Always keep paper_id "
            "and index_version consistent. Search before expanding context, validate every "
            "extracted field, and assess coverage before finishing."
        ),
        host=host,
        port=port,
        stateless_http=True,
        json_response=True,
    )

    @server.tool(structured_output=True)
    async def inspect_document(paper_id: str) -> DocumentInspection:
        """Inspect page types, OCR requirements, tables, warnings, and index version."""

        result = backend.inspect_document(paper_id)
        return await result if hasattr(result, "__await__") else result

    @server.tool(structured_output=True)
    async def search_evidence(
        paper_id: str,
        query: str,
        top_k: int = 5,
        pages: list[int] | None = None,
        source_types: list[SourceType] | None = None,
        table_id: str | None = None,
        row_start: int | None = None,
        row_end: int | None = None,
        index_version: str | None = None,
    ) -> SearchEvidenceResult:
        """Run paper-scoped BM25 + Chroma Hybrid RAG and return ranked evidence chunks."""

        result = backend.search_evidence(
            RetrievalRequest(
                paper_id=paper_id,
                query=query,
                top_k=top_k,
                pages=pages or [],
                source_types=source_types or [],
                table_id=table_id,
                row_start=row_start,
                row_end=row_end,
                index_version=index_version,
            )
        )
        return await result if hasattr(result, "__await__") else result

    @server.tool(structured_output=True)
    async def get_page_context(
        paper_id: str,
        page: int,
        radius: int = 0,
        max_chunks: int = 20,
        source_types: list[SourceType] | None = None,
        index_version: str | None = None,
    ) -> ContextBundle:
        """Expand a target page with a bounded, target-prioritized page window."""

        result = backend.get_page_context(
            PageContextRequest(
                paper_id=paper_id,
                page=page,
                radius=radius,
                max_chunks=max_chunks,
                source_types=source_types or [],
                index_version=index_version,
            )
        )
        return await result if hasattr(result, "__await__") else result

    @server.tool(structured_output=True)
    async def get_table_context(
        paper_id: str,
        table_id: str,
        row_start: int | None = None,
        row_end: int | None = None,
        max_chunks: int = 50,
        index_version: str | None = None,
    ) -> ContextBundle:
        """Return all ordered chunks for one table, including repeated headers."""

        result = backend.get_table_context(
            TableContextRequest(
                paper_id=paper_id,
                table_id=table_id,
                row_start=row_start,
                row_end=row_end,
                max_chunks=max_chunks,
                index_version=index_version,
            )
        )
        return await result if hasattr(result, "__await__") else result

    @server.tool(structured_output=True)
    async def ocr_page(
        paper_id: str,
        page: int,
        force: bool = False,
        index_version: str | None = None,
    ) -> OcrPageResult:
        """OCR exactly one page and rebuild its versioned retrieval indexes."""

        result = backend.ocr_page(
            OcrPageRequest(
                paper_id=paper_id,
                page=page,
                force=force,
                index_version=index_version,
            )
        )
        return await result if hasattr(result, "__await__") else result

    @server.tool(structured_output=True)
    async def validate_field(
        paper_id: str,
        field_name: FieldName,
        value: FieldValue,
        evidence: list[Evidence],
        confidence: float | None = None,
        index_version: str | None = None,
    ) -> FieldValidationResult:
        """Validate value kind, unit, paper identity, page, chunk, table, and quote."""

        result = backend.validate_field(
            FieldValidationRequest(
                paper_id=paper_id,
                field_name=field_name,
                value=value,
                evidence=evidence,
                confidence=confidence,
                index_version=index_version,
            )
        )
        return await result if hasattr(result, "__await__") else result

    @server.tool(structured_output=True)
    async def assess_coverage(
        paper_id: str,
        required_fields: list[FieldName],
        extracted_fields: list[ExtractedField],
        minimum_confidence: float = 0.5,
    ) -> CoverageAssessmentResult:
        """Classify required fields as covered, missing, review, or unsupported."""

        result = backend.assess_coverage(
            CoverageAssessmentRequest(
                paper_id=paper_id,
                required_fields=required_fields,
                extracted_fields=extracted_fields,
                minimum_confidence=minimum_confidence,
            )
        )
        return await result if hasattr(result, "__await__") else result

    return server
