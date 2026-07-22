"""Raw ExperimentRecord 链接模块。

本模块把 LocalRecord 初步链接成 ExperimentRecord。
它负责粗略判断哪些局部记录可能属于同一条实验数据。
后续更严格的清洗和去重在 postprocess_experiments.py 中完成。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from models import ExperimentRecord, LocalRecord
from schemas import TARGET_COLUMNS


ANCHOR_FIELDS = [
    "Catalyst",
    "Loading / g",
    "Temperature / K",
    "Gas Mix",
    "Flow rate / mL min-1",
    "LHSV / h-1",
    "WHSV / h-1",
    "GHSV / h-1",
    "Pressure",
]

CONDITION_FIELDS = [
    "Loading / g",
    "Temperature / K",
    "Gas Mix",
    "Flow rate / mL min-1",
    "LHSV / h-1",
    "WHSV / h-1",
    "GHSV / h-1",
    "Pressure",
]

PERFORMANCE_FIELDS = ["Conversion / %", "Selectivity / %"]

STRICT_CONFLICT_FIELDS = [
    "Temperature / K",
    "Gas Mix",
    "Flow rate / mL min-1",
    "LHSV / h-1",
    "WHSV / h-1",
    "GHSV / h-1",
    "Pressure",
    "Conversion / %",
    "Selectivity / %",
]


def load_local_records(path: Path) -> list[LocalRecord]:
    """读取 LocalRecord JSON 文件。

    参数:
        path: LocalRecord JSON 文件路径。

    返回:
        LocalRecord 对象列表。
    """
    local_data = json.loads(path.read_text(encoding="utf-8"))
    return [LocalRecord(**item) for item in local_data]


def normalise_value(value: str | None) -> str:
    """标准化字段值，用于粗略匹配。

    参数:
        value: 原始字段值。

    返回:
        小写、去空格、去部分符号后的字符串。
    """
    if not value:
        return ""
    value = value.lower()
    value = value.replace(" ", "")
    value = value.replace("vol.%", "%")
    value = re.sub(r"[^a-z0-9%./+-]+", "", value)
    return value


def split_values(value: str | None) -> set[str]:
    """拆分分号合并的多候选字段值。

    参数:
        value: 可能包含分号的字段值。

    返回:
        标准化后的候选值集合。
    """
    if not value:
        return set()
    return {normalise_value(part) for part in value.split(";") if normalise_value(part)}


def values_overlap(left: str | None, right: str | None) -> bool:
    """判断两个字段值是否有重叠。

    参数:
        left: 左侧字段值。
        right: 右侧字段值。

    返回:
        如果标准化后相等、集合有交集或一个包含另一个，则返回 True。
    """
    left_values = split_values(left)
    right_values = split_values(right)
    if not left_values or not right_values:
        return False
    if left_values & right_values:
        return True
    return any(
        (len(a) >= 6 and len(b) >= 6 and (a in b or b in a))
        for a in left_values
        for b in right_values
    )


def link_score(local: LocalRecord, experiment: ExperimentRecord) -> float:
    """计算 LocalRecord 和 ExperimentRecord 的相似度。

    参数:
        local: 待链接的局部记录。
        experiment: 已存在的实验记录。

    返回:
        0 到 1 之间的相似度分数；用于判断是否应合并。
    """
    score = 0.0
    weight_sum = 0.0
    weights = {
        "Catalyst": 0.35,
        "Temperature / K": 0.18,
        "Gas Mix": 0.12,
        "Flow rate / mL min-1": 0.08,
        "LHSV / h-1": 0.09,
        "WHSV / h-1": 0.09,
        "GHSV / h-1": 0.09,
        "Pressure": 0.10,
    }

    for field_name, weight in weights.items():
        local_value = local.fields.get(field_name)
        experiment_value = experiment.fields.get(field_name)
        if not local_value or not experiment_value:
            continue
        weight_sum += weight
        if values_overlap(local_value, experiment_value):
            score += weight

    if weight_sum == 0:
        return 0.0
    return score / weight_sum


def shared_anchor_count(local: LocalRecord, experiment: ExperimentRecord) -> int:
    """统计 LocalRecord 和 ExperimentRecord 共享的 anchor 字段数量。

    参数:
        local: 局部记录。
        experiment: 实验记录。

    返回:
        值重叠的 anchor 字段个数。
    """
    return sum(
        1
        for field_name in ANCHOR_FIELDS
        if values_overlap(local.fields.get(field_name), experiment.fields.get(field_name))
    )


def merge_values(existing: str | None, new_value: str | None) -> str | None:
    """合并字段值，并保留不同候选。

    参数:
        existing: 已有字段值。
        new_value: 新字段值。

    返回:
        合并后的字段值；不同值用分号分隔。
    """
    if not existing:
        return new_value
    if not new_value:
        return existing
    value_list = [part.strip() for part in existing.split(";") if part.strip()]
    for part in [item.strip() for item in new_value.split(";") if item.strip()]:
        if part not in value_list:
            value_list.append(part)
    return "; ".join(value_list)


def has_field_conflict(local: LocalRecord, experiment: ExperimentRecord) -> bool:
    """判断 LocalRecord 与 ExperimentRecord 是否存在硬冲突。

    参数:
        local: 待合并的局部记录。
        experiment: 已有实验记录。

    返回:
        如果关键条件或性能字段都有值但不重叠，则返回 True。

    说明:
        链接阶段宁可少合并，也不能把不同反应条件下的数据拼成一行。
    """
    for field_name in STRICT_CONFLICT_FIELDS:
        local_value = local.fields.get(field_name)
        experiment_value = experiment.fields.get(field_name)
        if not local_value or not experiment_value:
            continue
        if not values_overlap(local_value, experiment_value):
            return True
    return False


def merge_local_into_experiment(local: LocalRecord, experiment: ExperimentRecord) -> None:
    """把一个 LocalRecord 原地合并进 ExperimentRecord。

    参数:
        local: 要合并的局部记录。
        experiment: 被更新的实验记录。
    """
    for field_name in TARGET_COLUMNS:
        experiment.fields[field_name] = merge_values(
            experiment.fields.get(field_name),
            local.fields.get(field_name),
        )
    experiment.linked_local_record_ids.append(local.local_record_id)


def fill_missing_context(local: LocalRecord, experiment: ExperimentRecord) -> None:
    """用 context LocalRecord 补充实验记录中缺失的条件字段。

    参数:
        local: 只包含条件信息的局部记录。
        experiment: 需要补充条件的实验记录。
    """
    changed = False
    for field_name in CONDITION_FIELDS:
        if experiment.fields.get(field_name):
            continue
        value = local.fields.get(field_name)
        if not value:
            continue
        experiment.fields[field_name] = value
        changed = True
    if changed:
        experiment.linked_local_record_ids.append(local.local_record_id)


def create_experiment(local: LocalRecord, index: int) -> ExperimentRecord:
    """从一个 LocalRecord 创建新的 ExperimentRecord。

    参数:
        local: 实验记录种子。
        index: 用于生成 experiment_id 的序号。

    返回:
        新 ExperimentRecord。
    """
    fields = {field_name: local.fields.get(field_name) for field_name in TARGET_COLUMNS}
    fields["Paper"] = fields.get("Paper") or local.paper_id
    return ExperimentRecord(
        experiment_id=f"EXP{index:06d}",
        paper_id=local.paper_id,
        fields=fields,
        linked_local_record_ids=[local.local_record_id],
        confidence=local.confidence,
        needs_review=False,
    )


def should_seed_experiment(local: LocalRecord) -> bool:
    """判断 LocalRecord 是否适合作为实验记录种子。

    参数:
        local: 待判断局部记录。

    返回:
    如果包含 Catalyst，则返回 True。

    说明:
        没有 catalyst 的 performance/condition 记录不单独生成实验行，
        避免后续被错误链接到不相关 catalyst。
    """
    fields = local.fields
    return bool(fields.get("Catalyst"))


def is_context_record(local: LocalRecord) -> bool:
    """判断 LocalRecord 是否是可复用的条件上下文。

    参数:
        local: 待判断局部记录。

    返回:
        如果只包含反应条件、不包含 catalyst/performance，则返回 True。
    """
    fields = local.fields
    has_condition = any(fields.get(field_name) for field_name in CONDITION_FIELDS)
    has_identity_or_performance = bool(
        fields.get("Catalyst") or any(fields.get(field_name) for field_name in PERFORMANCE_FIELDS)
    )
    return has_condition and not has_identity_or_performance


def link_local_records(local_records: list[LocalRecord], threshold: float = 0.75) -> list[ExperimentRecord]:
    """把 LocalRecord 链接成 Raw ExperimentRecord。

    参数:
        local_records: LocalRecord 列表。
        threshold: 合并相似度阈值。

    返回:
        初步链接后的 ExperimentRecord 列表。
    """
    experiment_list: list[ExperimentRecord] = []

    seed_list = [record for record in local_records if should_seed_experiment(record)]
    context_list = [record for record in local_records if not should_seed_experiment(record)]
    paper_context_list = [record for record in context_list if is_context_record(record)]

    for local in seed_list:
        best_experiment: ExperimentRecord | None = None
        best_score = 0.0
        for experiment in experiment_list:
            if experiment.paper_id != local.paper_id:
                continue
            score = link_score(local, experiment)
            if score > best_score:
                best_score = score
                best_experiment = experiment

        if (
            best_experiment
            and best_score >= threshold
            and shared_anchor_count(local, best_experiment) >= 2
            and not has_field_conflict(local, best_experiment)
        ):
            merge_local_into_experiment(local, best_experiment)
        else:
            experiment_list.append(create_experiment(local, len(experiment_list) + 1))

    # 把仅包含条件的记录尝试合并到已有实验记录中。
    for local in context_list:
        best_experiment = None
        best_score = 0.0
        for experiment in experiment_list:
            if experiment.paper_id != local.paper_id:
                continue
            score = link_score(local, experiment)
            if score > best_score:
                best_score = score
                best_experiment = experiment
        if (
            best_experiment
            and best_score >= threshold
            and shared_anchor_count(local, best_experiment) >= 2
            and not has_field_conflict(local, best_experiment)
        ):
            merge_local_into_experiment(local, best_experiment)

    # 只有整篇文章内唯一的 context 值才允许作为 paper-level 补全。
    # 如果同一字段出现多个候选值，说明文章中有多个反应条件，不能全局补。
    unique_context_list = unique_paper_context_records(paper_context_list)
    for local in unique_context_list:
        for experiment in experiment_list:
            if experiment.paper_id == local.paper_id:
                fill_missing_context(local, experiment)

    return experiment_list


def unique_paper_context_records(context_list: list[LocalRecord]) -> list[LocalRecord]:
    """筛选可安全全局补充的 paper-level context。

    参数:
        context_list: 只包含条件的 LocalRecord 列表。

    返回:
        只保留字段值在同一 paper 内唯一的 context 记录。
    """
    value_map: dict[tuple[str, str], set[str]] = {}
    for local in context_list:
        for field_name in CONDITION_FIELDS:
            value = local.fields.get(field_name)
            if not value:
                continue
            key = (local.paper_id, field_name)
            value_map.setdefault(key, set()).update(split_values(value))

    filtered_list: list[LocalRecord] = []
    for local in context_list:
        fields: dict[str, str | None] = {}
        for field_name in CONDITION_FIELDS:
            value = local.fields.get(field_name)
            if not value:
                continue
            key = (local.paper_id, field_name)
            if len(value_map.get(key, set())) == 1:
                fields[field_name] = value
        if fields:
            filtered_list.append(
                LocalRecord(
                    paper_id=local.paper_id,
                    local_record_id=local.local_record_id,
                    source_type=local.source_type,
                    page=local.page,
                    evidence_ids=list(local.evidence_ids),
                    fields=fields,
                    confidence=local.confidence,
                )
            )
    return filtered_list


def main() -> None:
    """命令行入口，用于单独测试 LocalRecord 到 ExperimentRecord 的链接。"""
    parser = argparse.ArgumentParser(description="Link local records into final experiment records.")
    parser.add_argument("--local-records", type=Path, required=True, help="LocalRecord JSON file.")
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Output ExperimentRecord JSON path.",
    )
    parser.add_argument("--threshold", type=float, default=0.75, help="Linking threshold.")
    args = parser.parse_args()

    local_list = load_local_records(args.local_records)
    experiment_list = link_local_records(local_list, threshold=args.threshold)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps([experiment.to_dict() for experiment in experiment_list], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"Local records: {len(local_list)}")
    print(f"Experiments: {len(experiment_list)}")
    print(f"Output: {args.out}")


if __name__ == "__main__":
    main()
