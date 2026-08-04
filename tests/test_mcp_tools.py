"""Tests for the versioned business boundary behind ChemExtract MCP tools."""

from __future__ import annotations

import unittest

from chemextract.core.errors import IndexVersionMismatchError, RetrievalError
from chemextract.rag import BM25Index, ChunkContextCatalog
from chemextract.schemas import (
    CoverageAssessmentRequest,
    DocumentBlock,
    DocumentChunk,
    Evidence,
    FieldName,
    FieldValidationRequest,
    OcrPageRequest,
    PageContentType,
    PageContextRequest,
    PageParseReport,
    ParsedDocument,
    QuantityValue,
    RetrievalRequest,
    SourceType,
    TableContextRequest,
    TextValue,
)
from chemextract.services import InMemoryChemExtractTools


def make_document() -> ParsedDocument:
    return ParsedDocument(
        paper_id="paper-1",
        source_path="inputs/dev/paper-1.pdf",
        page_count=2,
        pages=[
            PageParseReport(
                page=1,
                content_type=PageContentType.DIGITAL,
                native_character_count=67,
                alphanumeric_count=50,
                printable_ratio=1.0,
                image_count=0,
                image_coverage_ratio=0.0,
                native_text_reliable=True,
                ocr_required=False,
            ),
            PageParseReport(
                page=2,
                content_type=PageContentType.SCANNED,
                native_character_count=0,
                alphanumeric_count=0,
                printable_ratio=0.0,
                image_count=1,
                image_coverage_ratio=0.95,
                native_text_reliable=False,
                ocr_required=True,
            ),
        ],
        blocks=[
            DocumentBlock(
                block_id="text-1",
                paper_id="paper-1",
                page=1,
                source_type=SourceType.TEXT,
                text="Ru/C catalyst converted ethanol at 573 K with 87% conversion.",
                parser="pdfplumber",
                section="Results",
            ),
            DocumentBlock(
                block_id="table-header",
                paper_id="paper-1",
                page=2,
                source_type=SourceType.TABLE,
                text="Catalyst | Temperature / K | Conversion / %",
                parser="camelot",
                table_id="table-1",
                row_index=0,
            ),
            DocumentBlock(
                block_id="table-row",
                paper_id="paper-1",
                page=2,
                source_type=SourceType.TABLE,
                text="Ru/C | 573 | 87",
                parser="camelot",
                table_id="table-1",
                row_index=1,
            ),
        ],
    )


class FakePageOcrProcessor:
    def process_page(
        self,
        *,
        source_path: str,
        paper_id: str,
        page: int,
    ) -> list[DocumentBlock]:
        del source_path
        return [
            DocumentBlock(
                block_id=f"ocr-{page}",
                paper_id=paper_id,
                page=page,
                source_type=SourceType.OCR_TEXT,
                text="Scanned note: reaction pressure was 10 bar.",
                parser="fake-paddleocr",
                ocr_confidence=0.98,
            )
        ]


class CountingIndexWriter:
    def __init__(self) -> None:
        self.version: str | None = None
        self.replace_calls = 0

    def get_index_version(self, paper_id: str) -> str | None:
        assert paper_id == "paper-1"
        return self.version

    def replace_paper(
        self,
        *,
        paper_id: str,
        chunks: list[DocumentChunk],
        index_version: str,
    ) -> None:
        assert paper_id == "paper-1"
        assert chunks
        self.version = index_version
        self.replace_calls += 1


def make_backend() -> InMemoryChemExtractTools:
    index = BM25Index()
    return InMemoryChemExtractTools(
        retriever=index,
        context_catalog=ChunkContextCatalog(),
        index_writers=[index],
        ocr_processor=FakePageOcrProcessor(),
    )


class ChemExtractToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = make_backend()
        self.version = self.backend.ingest_document(make_document(), index_version="v1")

    def _conversion_evidence(self) -> Evidence:
        bundle = self.backend.get_page_context(
            PageContextRequest(paper_id="paper-1", page=1, index_version=self.version)
        )
        chunk = bundle.chunks[0]
        return Evidence(
            evidence_id="evidence-conversion",
            paper_id="paper-1",
            chunk_id=chunk.chunk_id,
            page=1,
            source_type=chunk.source_type,
            evidence_text="87% conversion",
            parser="pdfplumber",
        )

    def test_inspection_search_and_context_are_paper_scoped(self) -> None:
        inspection = self.backend.inspect_document("paper-1")
        hits = self.backend.search_evidence(
            RetrievalRequest(
                paper_id="paper-1",
                query="Ru/C ethanol conversion",
                index_version="v1",
            )
        )
        table = self.backend.get_table_context(
            TableContextRequest(paper_id="paper-1", table_id="table-1")
        )

        self.assertEqual(inspection.index_version, "v1")
        self.assertEqual(inspection.ocr_required_pages, [2])
        self.assertEqual(inspection.table_ids, ["table-1"])
        self.assertEqual(hits.hits[0].chunk.paper_id, "paper-1")
        self.assertEqual(table.table_id, "table-1")
        self.assertTrue(all(chunk.source_type == SourceType.TABLE for chunk in table.chunks))
        with self.assertRaises(IndexVersionMismatchError):
            self.backend.search_evidence(
                RetrievalRequest(paper_id="paper-1", query="ethanol", index_version="old")
            )
        with self.assertRaises(RetrievalError):
            self.backend.inspect_document("unknown")

    def test_rehydrating_same_version_does_not_rebuild_external_indexes(self) -> None:
        writer = CountingIndexWriter()
        backend = InMemoryChemExtractTools(
            retriever=BM25Index(),
            context_catalog=ChunkContextCatalog(),
            index_writers=[writer],
        )

        backend.ingest_document(make_document(), index_version="v1")
        backend.ingest_document(make_document(), index_version="v1")

        self.assertEqual(writer.replace_calls, 1)

    def test_valid_field_requires_traceable_quote_and_allowed_unit(self) -> None:
        evidence = self._conversion_evidence()
        result = self.backend.validate_field(
            FieldValidationRequest(
                paper_id="paper-1",
                field_name=FieldName.CONVERSION,
                value=QuantityValue(raw_value="87%", value=87, unit="%"),
                evidence=[evidence],
                confidence=0.91,
                index_version="v1",
            )
        )

        self.assertTrue(result.valid)
        self.assertIsNotNone(result.validated_field)
        invalid = self.backend.validate_field(
            FieldValidationRequest(
                paper_id="paper-1",
                field_name=FieldName.CONVERSION,
                value=QuantityValue(raw_value="87 ppm", value=87, unit="ppm"),
                evidence=[evidence.model_copy(update={"evidence_text": "invented quote"})],
            )
        )
        self.assertFalse(invalid.valid)
        self.assertTrue(any("not in its chunk" in issue for issue in invalid.issues))
        self.assertTrue(any("not allowed" in issue for issue in invalid.issues))

    def test_table_validation_attaches_trusted_record_row_boundary(self) -> None:
        table = self.backend.get_table_context(
            TableContextRequest(paper_id="paper-1", table_id="table-1")
        )
        chunk = table.chunks[0]
        evidence = Evidence(
            evidence_id="evidence-catalyst-row",
            paper_id="paper-1",
            chunk_id=chunk.chunk_id,
            page=2,
            source_type=SourceType.TABLE,
            table_id="table-1",
            evidence_text="Ru/C | 573 | 87",
        )

        result = self.backend.validate_field(
            FieldValidationRequest(
                paper_id="paper-1",
                field_name=FieldName.CATALYST,
                value=TextValue(raw_value="Ru/C", normalized_value="Ru/C"),
                evidence=[evidence],
                confidence=0.95,
                index_version=self.version,
            )
        )

        self.assertTrue(result.valid)
        assert result.validated_field is not None
        self.assertEqual(result.validated_field.evidence[0].row_start, 1)
        self.assertEqual(result.validated_field.evidence[0].row_end, 1)

        spoofed = self.backend.validate_field(
            FieldValidationRequest(
                paper_id="paper-1",
                field_name=FieldName.CATALYST,
                value=TextValue(raw_value="Ru/C", normalized_value="Ru/C"),
                evidence=[evidence.model_copy(update={"row_start": 9, "row_end": 9})],
            )
        )
        self.assertFalse(spoofed.valid)
        self.assertTrue(any("wrong row_start" in issue for issue in spoofed.issues))

    def test_ocr_page_rebuilds_indexes_and_invalidates_old_version(self) -> None:
        result = self.backend.ocr_page(
            OcrPageRequest(paper_id="paper-1", page=2, index_version="v1")
        )

        self.assertTrue(result.applied)
        self.assertNotEqual(result.index_version, "v1")
        hits = self.backend.search_evidence(
            RetrievalRequest(paper_id="paper-1", query="pressure 10 bar")
        )
        self.assertEqual(hits.hits[0].chunk.source_type, SourceType.OCR_TEXT)
        with self.assertRaises(IndexVersionMismatchError):
            self.backend.get_page_context(
                PageContextRequest(paper_id="paper-1", page=2, index_version="v1")
            )
        repeated = self.backend.ocr_page(
            OcrPageRequest(
                paper_id="paper-1",
                page=2,
                index_version=result.index_version,
            )
        )
        self.assertFalse(repeated.applied)
        self.assertEqual(repeated.reason, "ocr_already_applied")

    def test_coverage_distinguishes_covered_missing_and_review(self) -> None:
        evidence = self._conversion_evidence()
        validated = self.backend.validate_field(
            FieldValidationRequest(
                paper_id="paper-1",
                field_name=FieldName.CONVERSION,
                value=QuantityValue(raw_value="87%", value=87, unit="%"),
                evidence=[evidence],
                confidence=0.91,
            )
        ).validated_field
        assert validated is not None
        low_confidence = validated.model_copy(
            update={"field_name": FieldName.YIELD, "confidence": 0.2}
        )

        result = self.backend.assess_coverage(
            CoverageAssessmentRequest(
                paper_id="paper-1",
                required_fields=[FieldName.CONVERSION, FieldName.YIELD, FieldName.CATALYST],
                extracted_fields=[validated, low_confidence],
                minimum_confidence=0.8,
            )
        )

        self.assertEqual(result.covered_fields, [FieldName.CONVERSION])
        self.assertEqual(result.review_fields, [FieldName.YIELD])
        self.assertEqual(result.missing_fields, [FieldName.CATALYST])
        self.assertAlmostEqual(result.coverage_ratio, 1 / 3)
        self.assertFalse(result.complete)

    def test_coverage_rejects_stale_or_fabricated_evidence(self) -> None:
        evidence = self._conversion_evidence().model_copy(
            update={"evidence_text": "a claim that does not occur in the paper"}
        )
        field = self.backend.validate_field(
            FieldValidationRequest(
                paper_id="paper-1",
                field_name=FieldName.CONVERSION,
                value=QuantityValue(raw_value="87%", value=87, unit="%"),
                evidence=[self._conversion_evidence()],
                confidence=0.99,
            )
        ).validated_field
        assert field is not None
        fabricated = field.model_copy(update={"evidence": [evidence]})

        result = self.backend.assess_coverage(
            CoverageAssessmentRequest(
                paper_id="paper-1",
                required_fields=[FieldName.CONVERSION],
                extracted_fields=[fabricated],
                minimum_confidence=0.8,
            )
        )

        self.assertEqual(result.review_fields, [FieldName.CONVERSION])
        self.assertEqual(result.coverage_ratio, 0)
        self.assertFalse(result.complete)


if __name__ == "__main__":
    unittest.main()
