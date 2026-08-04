"""Versioned business facade shared by all ChemExtract MCP tools."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Protocol

from pydantic import ValidationError

from chemextract.core.errors import ConfigurationError, IndexVersionMismatchError, RetrievalError
from chemextract.rag import (
    ChunkContextCatalog,
    DocumentChunker,
    EvidenceRetriever,
    compute_index_version,
)
from chemextract.schemas import (
    FIELD_REGISTRY,
    ContextBundle,
    CoverageAssessmentRequest,
    CoverageAssessmentResult,
    DocumentBlock,
    DocumentChunk,
    DocumentInspection,
    Evidence,
    ExtractedField,
    FieldStatus,
    FieldValidationRequest,
    FieldValidationResult,
    OcrPageRequest,
    OcrPageResult,
    PageContextRequest,
    ParsedDocument,
    QuantityValue,
    RetrievalRequest,
    SearchEvidenceResult,
    SourceType,
    TableContextRequest,
)


class PaperIndexWriter(Protocol):
    """Replace all index records for one versioned paper."""

    def get_index_version(self, paper_id: str) -> str | None: ...

    def replace_paper(
        self,
        *,
        paper_id: str,
        chunks: list[DocumentChunk],
        index_version: str,
    ) -> None: ...


class PageOcrProcessor(Protocol):
    """Perform OCR on exactly one source-PDF page."""

    def process_page(
        self,
        *,
        source_path: str,
        paper_id: str,
        page: int,
    ) -> list[DocumentBlock]: ...


class ChemExtractToolBackend(Protocol):
    """Tool methods exposed through MCP independently of transport details."""

    def inspect_document(self, paper_id: str) -> DocumentInspection: ...

    def search_evidence(self, request: RetrievalRequest) -> SearchEvidenceResult: ...

    def get_page_context(self, request: PageContextRequest) -> ContextBundle: ...

    def get_table_context(self, request: TableContextRequest) -> ContextBundle: ...

    def ocr_page(self, request: OcrPageRequest) -> OcrPageResult: ...

    def validate_field(self, request: FieldValidationRequest) -> FieldValidationResult: ...

    def assess_coverage(
        self,
        request: CoverageAssessmentRequest,
    ) -> CoverageAssessmentResult: ...


class AsyncChemExtractToolBackend(Protocol):
    """Async variant used when MCP lazily hydrates state from MySQL."""

    async def inspect_document(self, paper_id: str) -> DocumentInspection: ...

    async def search_evidence(self, request: RetrievalRequest) -> SearchEvidenceResult: ...

    async def get_page_context(self, request: PageContextRequest) -> ContextBundle: ...

    async def get_table_context(self, request: TableContextRequest) -> ContextBundle: ...

    async def ocr_page(self, request: OcrPageRequest) -> OcrPageResult: ...

    async def validate_field(
        self,
        request: FieldValidationRequest,
    ) -> FieldValidationResult: ...

    async def assess_coverage(
        self,
        request: CoverageAssessmentRequest,
    ) -> CoverageAssessmentResult: ...


@dataclass(frozen=True, slots=True)
class _PaperState:
    document: ParsedDocument
    chunks: tuple[DocumentChunk, ...]
    index_version: str


class InMemoryChemExtractTools:
    """Coordinate parsed documents, retrieval indexes, OCR, and validation."""

    def __init__(
        self,
        *,
        retriever: EvidenceRetriever,
        context_catalog: ChunkContextCatalog,
        index_writers: list[PaperIndexWriter] | None = None,
        ocr_processor: PageOcrProcessor | None = None,
        chunker: DocumentChunker | None = None,
    ) -> None:
        self._retriever = retriever
        self._context_catalog = context_catalog
        self._index_writers = tuple(index_writers or [])
        self._ocr_processor = ocr_processor
        self._chunker = chunker or DocumentChunker()
        self._papers: dict[str, _PaperState] = {}
        self._lock = RLock()

    def ingest_document(
        self,
        document: ParsedDocument,
        *,
        index_version: str | None = None,
    ) -> str:
        """Chunk and publish a parsed paper to every retrieval component."""

        chunks = self._chunker.chunk(document.blocks)
        if not chunks:
            raise RetrievalError("Cannot ingest a document without retrievable chunks")
        version = index_version or compute_index_version(chunks)
        self._publish_indexes(document.paper_id, chunks, version)
        state = _PaperState(
            document=document.model_copy(deep=True),
            chunks=tuple(chunk.model_copy(deep=True) for chunk in chunks),
            index_version=version,
        )
        with self._lock:
            self._papers[document.paper_id] = state
        return version

    def inspect_document(self, paper_id: str) -> DocumentInspection:
        state = self._get_state(paper_id)
        page_types = Counter(report.content_type for report in state.document.pages)
        block_types = Counter(block.source_type for block in state.document.blocks)
        return DocumentInspection(
            paper_id=paper_id,
            file_name=Path(state.document.source_path).name,
            page_count=state.document.page_count,
            block_count=len(state.document.blocks),
            chunk_count=len(state.chunks),
            page_type_counts=dict(page_types),
            block_type_counts=dict(block_types),
            ocr_required_pages=[
                report.page for report in state.document.pages if report.ocr_required
            ],
            ocr_applied_pages=[
                report.page for report in state.document.pages if report.ocr_applied
            ],
            table_ids=sorted(
                {chunk.table_id for chunk in state.chunks if chunk.table_id is not None}
            ),
            index_version=state.index_version,
            warnings=list(state.document.warnings),
        )

    def search_evidence(self, request: RetrievalRequest) -> SearchEvidenceResult:
        state = self._get_state(request.paper_id, request.index_version)
        versioned_request = request.model_copy(update={"index_version": state.index_version})
        return SearchEvidenceResult(
            paper_id=request.paper_id,
            query=request.query,
            index_version=state.index_version,
            hits=self._retriever.search(versioned_request),
        )

    def get_page_context(self, request: PageContextRequest) -> ContextBundle:
        state = self._get_state(request.paper_id, request.index_version)
        return self._context_catalog.get_page_context(
            request.model_copy(update={"index_version": state.index_version})
        )

    def get_table_context(self, request: TableContextRequest) -> ContextBundle:
        state = self._get_state(request.paper_id, request.index_version)
        return self._context_catalog.get_table_context(
            request.model_copy(update={"index_version": state.index_version})
        )

    def ocr_page(self, request: OcrPageRequest) -> OcrPageResult:
        state = self._get_state(request.paper_id, request.index_version)
        if request.page > state.document.page_count:
            raise RetrievalError(f"Page {request.page} is outside the document")
        report = next(item for item in state.document.pages if item.page == request.page)
        if not request.force and (not report.ocr_required or report.ocr_applied):
            return OcrPageResult(
                paper_id=request.paper_id,
                page=request.page,
                applied=False,
                blocks=[],
                index_version=state.index_version,
                reason=(
                    "ocr_already_applied" if report.ocr_applied else "page_does_not_require_ocr"
                ),
            )
        if self._ocr_processor is None:
            raise ConfigurationError("On-demand OCR processor is not configured")

        blocks = self._ocr_processor.process_page(
            source_path=state.document.source_path,
            paper_id=request.paper_id,
            page=request.page,
        )
        if any(
            block.paper_id != request.paper_id
            or block.page != request.page
            or block.source_type != SourceType.OCR_TEXT
            for block in blocks
        ):
            raise RetrievalError("OCR processor returned blocks outside the requested page")

        updated = state.document.model_copy(deep=True)
        updated.blocks = [
            block
            for block in updated.blocks
            if not (block.page == request.page and block.source_type == SourceType.OCR_TEXT)
        ]
        updated.blocks.extend(block.model_copy(deep=True) for block in blocks)
        updated_report = next(item for item in updated.pages if item.page == request.page)
        updated_report.ocr_applied = True
        chunks = self._chunker.chunk(updated.blocks)
        version = compute_index_version(chunks)
        self._publish_indexes(request.paper_id, chunks, version)
        with self._lock:
            self._papers[request.paper_id] = _PaperState(
                document=updated,
                chunks=tuple(chunk.model_copy(deep=True) for chunk in chunks),
                index_version=version,
            )
        return OcrPageResult(
            paper_id=request.paper_id,
            page=request.page,
            applied=True,
            blocks=[block.model_copy(deep=True) for block in blocks],
            index_version=version,
            reason=None if blocks else "ocr_completed_without_text",
        )

    def validate_field(self, request: FieldValidationRequest) -> FieldValidationResult:
        state = self._get_state(request.paper_id, request.index_version)
        chunks = {chunk.chunk_id: chunk for chunk in state.chunks}
        issues: list[str] = []
        evidence_ids = [evidence.evidence_id for evidence in request.evidence]
        if not request.evidence:
            issues.append("At least one evidence item is required")
        if len(evidence_ids) != len(set(evidence_ids)):
            issues.append("Evidence IDs must be unique")
        for evidence in request.evidence:
            self._validate_evidence(evidence, request.paper_id, chunks, issues)

        definition = FIELD_REGISTRY[request.field_name]
        if request.value.kind != definition.value_kind.value:
            issues.append(
                f"{request.field_name.value} requires value kind {definition.value_kind.value}"
            )
        if isinstance(request.value, QuantityValue):
            unit = request.value.normalized_unit or request.value.unit
            if (
                unit is not None
                and definition.allowed_units
                and unit not in definition.allowed_units
            ):
                issues.append(f"Unit '{unit}' is not allowed for {request.field_name.value}")

        if issues:
            return FieldValidationResult(valid=False, issues=issues)
        canonical_evidence = [
            self._canonicalize_evidence(evidence, chunks[evidence.chunk_id])
            for evidence in request.evidence
        ]
        try:
            validated = ExtractedField(
                field_name=request.field_name,
                value=request.value,
                status=FieldStatus.EXTRACTED,
                evidence=canonical_evidence,
                confidence=request.confidence,
                extractor="chemextract_mcp.validate_field",
            )
        except ValidationError as error:
            return FieldValidationResult(
                valid=False,
                issues=[f"Extracted field contract failed: {error.errors()[0]['msg']}"],
            )
        return FieldValidationResult(valid=True, validated_field=validated, issues=[])

    @staticmethod
    def _canonicalize_evidence(evidence: Evidence, chunk: DocumentChunk) -> Evidence:
        """Attach trusted index metadata instead of accepting model-authored row bounds."""

        row_start = chunk.metadata.get("row_start")
        row_end = chunk.metadata.get("row_end")
        parser = chunk.metadata.get("parser")
        return evidence.model_copy(
            update={
                "parser": parser if isinstance(parser, str) else evidence.parser,
                "row_start": row_start if isinstance(row_start, int) else None,
                "row_end": row_end if isinstance(row_end, int) else None,
            }
        )

    def assess_coverage(
        self,
        request: CoverageAssessmentRequest,
    ) -> CoverageAssessmentResult:
        state = self._get_state(request.paper_id)
        chunks = {chunk.chunk_id: chunk for chunk in state.chunks}
        extracted = {field.field_name: field for field in request.extracted_fields}
        covered = []
        missing = []
        review = []
        unsupported = []
        for name in request.required_fields:
            field = extracted.get(name)
            if field is None or field.status == FieldStatus.NOT_FOUND:
                missing.append(name)
            elif field.status == FieldStatus.UNSUPPORTED:
                unsupported.append(name)
            elif field.status == FieldStatus.EXTRACTED:
                confidence = field.confidence if field.confidence is not None else 0.0
                evidence_issues: list[str] = []
                for evidence in field.evidence:
                    self._validate_evidence(
                        evidence,
                        request.paper_id,
                        chunks,
                        evidence_issues,
                    )
                evidence_matches = bool(field.evidence) and not evidence_issues
                if confidence >= request.minimum_confidence and evidence_matches:
                    covered.append(name)
                else:
                    review.append(name)
            else:
                review.append(name)
        return CoverageAssessmentResult(
            paper_id=request.paper_id,
            covered_fields=covered,
            missing_fields=missing,
            review_fields=review,
            unsupported_fields=unsupported,
            coverage_ratio=len(covered) / len(request.required_fields),
            complete=not missing and not review and not unsupported,
        )

    def _publish_indexes(
        self,
        paper_id: str,
        chunks: list[DocumentChunk],
        version: str,
    ) -> None:
        for writer in self._index_writers:
            if writer.get_index_version(paper_id) == version:
                continue
            writer.replace_paper(paper_id=paper_id, chunks=chunks, index_version=version)
        self._context_catalog.replace_paper(
            paper_id=paper_id,
            chunks=chunks,
            index_version=version,
        )

    def _get_state(
        self,
        paper_id: str,
        requested_version: str | None = None,
    ) -> _PaperState:
        with self._lock:
            state = self._papers.get(paper_id)
        if state is None:
            raise RetrievalError(f"Paper '{paper_id}' is not registered")
        if requested_version is not None and requested_version != state.index_version:
            raise IndexVersionMismatchError(
                f"Requested index version '{requested_version}' does not match "
                f"'{state.index_version}' for paper '{paper_id}'"
            )
        return state

    def snapshot(self, paper_id: str) -> tuple[ParsedDocument, list[DocumentChunk], str]:
        """Return defensive copies for durable cross-process persistence."""

        state = self._get_state(paper_id)
        return (
            state.document.model_copy(deep=True),
            [chunk.model_copy(deep=True) for chunk in state.chunks],
            state.index_version,
        )

    @staticmethod
    def _validate_evidence(
        evidence: Evidence,
        paper_id: str,
        chunks: dict[str, DocumentChunk],
        issues: list[str],
    ) -> None:
        if evidence.paper_id != paper_id:
            issues.append(f"Evidence '{evidence.evidence_id}' belongs to another paper")
            return
        chunk = chunks.get(evidence.chunk_id)
        if chunk is None:
            issues.append(f"Evidence '{evidence.evidence_id}' references an unknown chunk")
            return
        if evidence.page not in chunk.pages:
            issues.append(f"Evidence '{evidence.evidence_id}' has the wrong page")
        if evidence.source_type != chunk.source_type:
            issues.append(f"Evidence '{evidence.evidence_id}' has the wrong source type")
        if evidence.table_id != chunk.table_id:
            issues.append(f"Evidence '{evidence.evidence_id}' has the wrong table ID")
        chunk_row_start = chunk.metadata.get("row_start")
        chunk_row_end = chunk.metadata.get("row_end")
        if evidence.row_start is not None and evidence.row_start != chunk_row_start:
            issues.append(f"Evidence '{evidence.evidence_id}' has the wrong row_start")
        if evidence.row_end is not None and evidence.row_end != chunk_row_end:
            issues.append(f"Evidence '{evidence.evidence_id}' has the wrong row_end")
        quote = re.sub(r"\s+", " ", evidence.evidence_text).casefold().strip()
        content = re.sub(r"\s+", " ", chunk.content).casefold()
        if quote not in content:
            issues.append(f"Evidence '{evidence.evidence_id}' quote is not in its chunk")
