"""项目内部核心数据结构。

这些 dataclass 用来在不同模块之间传递结构化数据：
- FieldEvidence：单个字段的一条抽取证据。
- LocalRecord：同一个局部来源中的多条字段证据。
- ExperimentRecord：最终导出前的一条实验记录。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class FieldEvidence:
    """单个字段的一条抽取证据。

    参数:
        paper_id: 文章标识，当前使用 PDF 文件名去掉 ``.pdf`` 后的名称。
        field_name: 目标字段名，例如 ``Temperature / K``。
        value: 清洗或标准化后的字段值，用于后续合并和导出。
        raw_value: 原始抽取值，保留给人工检查。
        source_type: 来源类型，例如 ``text`` 或 ``table``。
        page: 字段所在页码；如果无法确定则为 None。
        evidence_text: 支持该字段值的原始文本片段或表格行文本。
        evidence_id: 字段证据唯一 ID；部分步骤会后续生成。
        source_id: 局部来源 ID，例如某个文本窗口或某个表格行。
        confidence: 抽取置信度，数值越高表示系统越相信该证据。
        extractor: 抽取器名称，用于追踪该字段由哪个方法产生。
    """

    paper_id: str
    field_name: str
    value: str | None
    raw_value: str | None
    source_type: str
    page: int | None
    evidence_text: str
    evidence_id: str | None = None
    source_id: str | None = None
    confidence: float | None = None
    extractor: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """转换为可写入 JSON / Excel 的字典。"""
        return asdict(self)


@dataclass(slots=True)
class LocalRecord:
    """来自同一个局部上下文的一组字段证据。

    参数:
        paper_id: 文章标识。
        local_record_id: 局部记录唯一 ID。
        source_type: 来源类型，例如 ``text`` 或 ``table``。
        page: 局部记录所在页码。
        evidence_ids: 该局部记录包含的 FieldEvidence ID 列表。
        fields: 字段名到字段值的映射。
        confidence: 该局部记录的平均或综合置信度。

    例子:
        一个文本候选窗口、一个表格行，都可以构成一个 LocalRecord。
    """

    paper_id: str
    local_record_id: str
    source_type: str
    page: int | None
    evidence_ids: list[str] = field(default_factory=list)
    fields: dict[str, str | None] = field(default_factory=dict)
    confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """转换为可写入 JSON / Excel 的字典。"""
        return asdict(self)


@dataclass(slots=True)
class ExperimentRecord:
    """最终导出前的一条催化剂实验记录。

    参数:
        experiment_id: 实验记录唯一 ID。
        paper_id: 文章标识。
        fields: 最终字段值，键为目标字段名。
        linked_local_record_ids: 该实验记录由哪些 LocalRecord 合并而来。
        confidence: 实验记录整体置信度。
        needs_review: 是否需要人工审查；True 表示系统认为该行可能不稳定。
    """

    experiment_id: str
    paper_id: str
    fields: dict[str, str | None]
    linked_local_record_ids: list[str] = field(default_factory=list)
    confidence: float | None = None
    needs_review: bool = False

    def to_dict(self) -> dict[str, Any]:
        """转换为可写入 JSON / Excel 的字典。"""
        return asdict(self)
