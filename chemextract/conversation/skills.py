# ruff: noqa: RUF001
"""Deterministic conversation skills around the asynchronous extraction Agent."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from chemextract.schemas import FIELD_REGISTRY, ExperimentRecord, FieldName
from chemextract.schemas.base import StrictSchema
from chemextract.schemas.fields import normalize_field_alias


class ConversationIntent(StrEnum):
    CAPABILITIES = "capabilities"
    EXTRACTION = "extraction"
    EVIDENCE = "evidence"
    EXPORT = "export"
    STATUS = "status"
    CLARIFICATION = "clarification"
    CONFIRMATION = "confirmation"
    CANCELLATION = "cancellation"
    RESUME = "resume"


class SkillDecision(StrictSchema):
    intent: ConversationIntent
    skill: str = Field(min_length=1)


_CAPABILITY_TERMS = (
    "能抽取",
    "可以抽取",
    "支持什么",
    "哪些字段",
    "什么参数",
    "哪些参数",
    "有什么功能",
    "你能做什么",
    "help",
    "capabilit",
)
_EVIDENCE_TERMS = ("证据", "原文", "哪一页", "出处", "来源", "为什么", "依据")
_EXPORT_TERMS = ("导出", "下载", "excel", "xlsx", "json")
_STATUS_TERMS = ("进度", "状态", "到哪", "完成了吗", "还要多久", "status", "progress")
_EXTRACTION_TERMS = ("抽取", "提取", "识别", "筛选", "查找", "找出", "extract")
_CONFIRMATION_TERMS = ("确认", "开始执行", "开始抽取", "按这个抽取", "没问题", "就这样")
_CANCELLATION_TERMS = ("取消", "停止", "不要抽取", "放弃")
_RESUME_TERMS = ("继续", "重试", "恢复", "重新执行", "再试一次", "retry", "resume")


def route_skill(
    *,
    message: str,
    has_paper: bool,
    has_task: bool,
    awaiting_confirmation: bool = False,
) -> SkillDecision:
    """Select one bounded skill without allowing free-form tool execution."""

    normalized = message.casefold().strip()
    if has_task and not awaiting_confirmation and any(term in normalized for term in _RESUME_TERMS):
        return SkillDecision(intent=ConversationIntent.RESUME, skill="task_resume")
    if awaiting_confirmation and any(term in normalized for term in _CANCELLATION_TERMS):
        return SkillDecision(intent=ConversationIntent.CANCELLATION, skill="plan_cancellation")
    if awaiting_confirmation and any(term in normalized for term in _CONFIRMATION_TERMS):
        return SkillDecision(intent=ConversationIntent.CONFIRMATION, skill="plan_confirmation")
    if any(term in normalized for term in _CAPABILITY_TERMS):
        return SkillDecision(
            intent=ConversationIntent.CAPABILITIES,
            skill="capability_guide",
        )
    if has_task and any(term in normalized for term in _EXPORT_TERMS):
        return SkillDecision(intent=ConversationIntent.EXPORT, skill="result_export")
    if has_task and any(term in normalized for term in _STATUS_TERMS):
        return SkillDecision(intent=ConversationIntent.STATUS, skill="task_status")
    if has_task and any(term in normalized for term in _EXTRACTION_TERMS):
        return SkillDecision(intent=ConversationIntent.EXTRACTION, skill="experiment_extraction")
    if has_task and (
        any(term in normalized for term in _EVIDENCE_TERMS)
        or bool(detect_mentioned_fields(message))
    ):
        return SkillDecision(intent=ConversationIntent.EVIDENCE, skill="evidence_trace")
    if has_paper and not has_task:
        return SkillDecision(intent=ConversationIntent.EXTRACTION, skill="experiment_extraction")
    if any(term in normalized for term in _EXTRACTION_TERMS):
        return SkillDecision(intent=ConversationIntent.CLARIFICATION, skill="attachment_guard")
    if has_task:
        return SkillDecision(intent=ConversationIntent.CLARIFICATION, skill="followup_guide")
    return SkillDecision(intent=ConversationIntent.CAPABILITIES, skill="capability_guide")


def detect_mentioned_fields(message: str) -> list[FieldName]:
    """Find canonical fields mentioned by a user without guessing new concepts."""

    normalized_message = normalize_field_alias(message)
    detected: list[FieldName] = []
    for field_name, definition in FIELD_REGISTRY.items():
        aliases = sorted(definition.aliases, key=len, reverse=True)
        if any(
            len(normalized_alias) >= 2 and normalized_alias in normalized_message
            for alias in aliases
            if (normalized_alias := normalize_field_alias(alias))
        ):
            detected.append(field_name)
    return detected


def build_capability_reply() -> str:
    """Describe the authoritative field registry as a conversation response."""

    groups = {
        "实验标识": [FieldName.EXPERIMENT_LABEL, FieldName.REACTANT, FieldName.PRODUCT],
        "催化剂": [FieldName.CATALYST, FieldName.CATALYST_CHARGE, FieldName.METAL_LOADING],
        "反应条件": [
            FieldName.TEMPERATURE,
            FieldName.PRESSURE,
            FieldName.REACTION_TIME,
            FieldName.SOLVENT,
            FieldName.GAS_COMPOSITION,
            FieldName.FLOW_RATE,
            FieldName.LHSV,
            FieldName.GHSV,
            FieldName.WHSV,
        ],
        "性能指标": [
            FieldName.YIELD,
            FieldName.CONVERSION,
            FieldName.SELECTIVITY,
            FieldName.MASS_ACTIVITY,
            FieldName.TON,
            FieldName.TOF,
        ],
    }
    lines = ["我可以从数字型、扫描型或混合型化学论文 PDF 中抽取以下字段："]
    for label, names in groups.items():
        fields = "、".join(FIELD_REGISTRY[name].label for name in names)
        lines.append(f"{label}：{fields}")
    lines.extend(
        [
            "你可以直接附加 PDF，并用自然语言描述字段、筛选条件和证据要求。",
            "超出字段注册表的概念不会被猜测，Agent 会标记为不支持或向你澄清。",
        ]
    )
    return "\n".join(lines)


def build_evidence_reply(records: list[ExperimentRecord], message: str) -> str:
    """Answer evidence questions strictly from already persisted structured results."""

    requested = detect_mentioned_fields(message)
    if not requested:
        return "请告诉我需要追溯哪个字段，例如：‘转化率的证据在哪一页？’"

    answers: list[str] = []
    for field_name in requested:
        matches = [
            field
            for record in records
            for field in record.fields
            if field.field_name == field_name and field.evidence
        ]
        label = FIELD_REGISTRY[field_name].label
        if not matches:
            answers.append(f"{label}：当前结果中没有可引用的原文证据。")
            continue
        evidence = matches[0].evidence[0]
        raw_value = matches[0].value.raw_value if matches[0].value is not None else "未提取"
        answers.append(
            f"{label}：{raw_value}。证据位于第 {evidence.page} 页：\n“{evidence.evidence_text}”"
        )
    return "\n\n".join(answers)
