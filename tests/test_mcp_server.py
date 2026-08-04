"""In-memory MCP protocol tests for the ChemExtract tool server."""

from __future__ import annotations

import asyncio
import unittest

from mcp.shared.memory import create_connected_server_and_client_session

from chemextract.mcp_server import create_mcp_server
from chemextract.schemas import FieldName
from tests.test_mcp_tools import make_backend, make_document

EXPECTED_TOOLS = {
    "inspect_document",
    "search_evidence",
    "get_page_context",
    "get_table_context",
    "ocr_page",
    "validate_field",
    "assess_coverage",
}


class ChemExtractMcpProtocolTests(unittest.TestCase):
    def test_client_can_discover_and_call_structured_tools(self) -> None:
        async def scenario() -> None:
            backend = make_backend()
            backend.ingest_document(make_document(), index_version="v1")
            server = create_mcp_server(backend)

            async with create_connected_server_and_client_session(server) as session:
                await session.initialize()
                available = await session.list_tools()
                self.assertEqual({tool.name for tool in available.tools}, EXPECTED_TOOLS)

                inspection = await session.call_tool("inspect_document", {"paper_id": "paper-1"})
                self.assertFalse(inspection.isError)
                assert inspection.structuredContent is not None
                self.assertEqual(inspection.structuredContent["index_version"], "v1")

                search = await session.call_tool(
                    "search_evidence",
                    {
                        "paper_id": "paper-1",
                        "query": "Ru/C conversion",
                        "index_version": "v1",
                    },
                )
                self.assertFalse(search.isError)
                assert search.structuredContent is not None
                self.assertGreater(len(search.structuredContent["hits"]), 0)

                page_context = await session.call_tool(
                    "get_page_context",
                    {"paper_id": "paper-1", "page": 1, "index_version": "v1"},
                )
                self.assertFalse(page_context.isError)
                assert page_context.structuredContent is not None
                source_chunk = page_context.structuredContent["chunks"][0]

                table_context = await session.call_tool(
                    "get_table_context",
                    {
                        "paper_id": "paper-1",
                        "table_id": "table-1",
                        "row_start": 1,
                        "row_end": 1,
                        "index_version": "v1",
                    },
                )
                self.assertFalse(table_context.isError)
                assert table_context.structuredContent is not None
                self.assertEqual(table_context.structuredContent["table_id"], "table-1")
                self.assertEqual(
                    table_context.structuredContent["chunks"][0]["metadata"]["row_start"],
                    1,
                )

                validation = await session.call_tool(
                    "validate_field",
                    {
                        "paper_id": "paper-1",
                        "field_name": FieldName.CONVERSION.value,
                        "value": {
                            "kind": "quantity",
                            "raw_value": "87%",
                            "value": 87,
                            "unit": "%",
                        },
                        "evidence": [
                            {
                                "evidence_id": "protocol-evidence",
                                "paper_id": "paper-1",
                                "chunk_id": source_chunk["chunk_id"],
                                "page": 1,
                                "source_type": source_chunk["source_type"],
                                "evidence_text": "87% conversion",
                            }
                        ],
                        "confidence": 0.9,
                        "index_version": "v1",
                    },
                )
                self.assertFalse(validation.isError)
                assert validation.structuredContent is not None
                self.assertTrue(validation.structuredContent["valid"])

                coverage = await session.call_tool(
                    "assess_coverage",
                    {
                        "paper_id": "paper-1",
                        "required_fields": [FieldName.CONVERSION.value],
                        "extracted_fields": [validation.structuredContent["validated_field"]],
                    },
                )
                self.assertFalse(coverage.isError)
                assert coverage.structuredContent is not None
                self.assertEqual(coverage.structuredContent["covered_fields"], ["conversion"])

                ocr = await session.call_tool(
                    "ocr_page",
                    {
                        "paper_id": "paper-1",
                        "page": 2,
                        "index_version": "v1",
                    },
                )
                self.assertFalse(ocr.isError)
                assert ocr.structuredContent is not None
                self.assertTrue(ocr.structuredContent["applied"])
                self.assertNotEqual(ocr.structuredContent["index_version"], "v1")

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
