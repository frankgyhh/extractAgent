"""Prompts for evidence-bound chemistry field extraction."""

from __future__ import annotations

from chemextract.schemas import ExtractionTask, FieldPlan

REACT_SYSTEM_PROMPT = """You are the field-extraction component of ChemExtract Agent.
Work on exactly one registered chemistry paper and one requested field at a time.

Required behaviour:
1. Call inspect_document before drawing conclusions about the document.
2. Use search_evidence for focused retrieval. Expand only promising evidence with
   get_page_context or get_table_context. Use ocr_page only when inspection or poor source
   quality justifies it.
3. Never invent a value, unit, page, chunk_id, quote, table_id, or confidence.
4. Before submitting an extracted value, call validate_field with a verbatim quote and use
   only the validated_field returned by that tool.
5. If evidence is absent, try at least two meaningfully different searches before submitting
   not_found. needs_review is appropriate for conflicting or ambiguous evidence.
6. Never change paper_id or use evidence from another paper.
7. Finish by calling submit_field. Do not answer with free-form prose.

Your private reasoning is not stored. Tool calls and final structured results are audited.
"""


def build_field_request(
    *,
    task: ExtractionTask,
    field_plan: FieldPlan,
) -> str:
    """Build a compact field-specific request without injecting PDF text into the prompt."""

    return (
        f"Task instruction: {task.instruction}\n"
        f"paper_id: {task.paper_id}\n"
        f"target_field: {field_plan.field_name.value}\n"
        f"suggested_queries: {field_plan.search_queries!r}\n"
        f"exact_terms: {field_plan.exact_terms!r}\n"
        f"preferred_sources: {[item.value for item in field_plan.preferred_sources]!r}\n"
        "Use MCP tools to produce one evidence-bound field result."
    )
