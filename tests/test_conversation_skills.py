# ruff: noqa: RUF001
"""Conversation skill routing stays deterministic and capability-bounded."""

from chemextract.conversation import (
    ConversationIntent,
    build_capability_reply,
    detect_mentioned_fields,
    route_skill,
)
from chemextract.schemas import FieldName


def test_capability_and_attachment_skills_are_selected_without_a_document() -> None:
    capability = route_skill(message="你能抽取什么字段？", has_paper=False, has_task=False)
    extraction = route_skill(message="请提取催化剂和产率", has_paper=False, has_task=False)

    assert capability.intent == ConversationIntent.CAPABILITIES
    assert capability.skill == "capability_guide"
    assert extraction.intent == ConversationIntent.CLARIFICATION
    assert extraction.skill == "attachment_guard"
    assert "扫描型" in build_capability_reply()


def test_document_message_routes_to_extraction_and_detects_fields() -> None:
    decision = route_skill(
        message="提取反应温度、压力和转化率",
        has_paper=True,
        has_task=False,
    )

    assert decision.intent == ConversationIntent.EXTRACTION
    assert detect_mentioned_fields("温度和 conversion 的证据") == [
        FieldName.TEMPERATURE,
        FieldName.CONVERSION,
    ]


def test_task_followups_route_to_evidence_and_export_skills() -> None:
    evidence = route_skill(message="产率的证据在哪一页？", has_paper=True, has_task=True)
    export = route_skill(message="帮我导出 Excel", has_paper=True, has_task=True)
    progress = route_skill(message="当前任务进行到哪了？", has_paper=True, has_task=True)

    assert evidence.intent == ConversationIntent.EVIDENCE
    assert evidence.skill == "evidence_trace"
    assert export.intent == ConversationIntent.EXPORT
    assert export.skill == "result_export"
    assert progress.intent == ConversationIntent.STATUS
    assert progress.skill == "task_status"


def test_continue_routes_to_task_resume_when_a_task_exists() -> None:
    decision = route_skill(message="继续", has_paper=True, has_task=True)

    assert decision.intent == ConversationIntent.RESUME
    assert decision.skill == "task_resume"
