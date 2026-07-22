"""实验记录后处理模块。

本模块把 raw ExperimentRecord 清洗成更适合导出的最终实验行。
主要处理 catalyst 噪声、上下文条件补充、重复行合并和最终字段格式清洗。
"""

from __future__ import annotations

import re
from collections import defaultdict

from models import ExperimentRecord, LocalRecord
from schemas import TARGET_COLUMNS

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
SINGLE_VALUE_FIELDS = {"Conversion / %", "Selectivity / %"}

CATALYST_BLACKLIST_PATTERNS = [
    r"\bGC\b",
    r"\bGC[- ]?(MS|FID|TCD)\b",
    r"\bICP[- ]?(OES|MS)?\b",
    r"\bSEM\b",
    r"\bEDX\b",
    r"\bTEM\b",
    r"\bSTEM\b",
    r"\bAADF\b",
    r"\bXRD\b",
    r"\bTPD\b",
    r"\bTPR\b",
    r"\bTGA\b",
    r"\bDTA\b",
    r"\bDSC\b",
    r"\bBET\b",
    r"\bCC-BY\b",
]


def split_semicolon_values(value: str | None) -> list[str]:
    """拆分分号合并的多个候选值。

    参数:
        value: 可能包含分号的字段值。

    返回:
        去空后的候选值列表。
    """
    if not value:
        return []
    return [part.strip() for part in value.split(";") if part.strip()]


def clean_catalyst_value(value: str) -> str:
    """清洗最终显示用的 catalyst 名称。

    参数:
        value: 原始 catalyst 字符串。

    返回:
        格式更统一的 catalyst 字符串。
    """
    value = value.strip()
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"(?<=\d)%\s*", "% ", value)
    value = value.replace("/AC", "/C")
    value = re.sub(r"\bMgAlO?x?\b", "Mg-Al", value)
    value = re.sub(r"\bZnAlO?x?\b", "Zn-Al", value)
    value = re.sub(r"\bMg/Al\b", "Mg-Al", value)
    value = re.sub(r"\bZn/Al\b", "Zn-Al", value)
    while len(value) >= 3 and value[-1].islower() and value[-1] in {"a", "c", "d", "p", "r", "s", "w"} and value[-2].isupper():
        value = value[:-1]
    return value


def catalyst_parts(value: str | None) -> list[str]:
    """拆分并清洗 catalyst 候选列表。"""
    return [clean_catalyst_value(part) for part in split_semicolon_values(value)]


def support_like_catalyst(value: str) -> bool:
    """判断一个 catalyst 候选是否像 support 或 mixed oxide matrix。"""
    cleaned = clean_catalyst_value(value)
    support_patterns = [
        r"^(?:Mg|Zn|Li|Al|Si|Zr|Ce|La|Ba|Mn|Ca)-(?:Al|Mg|Zn|Li|Si|Zr|Ce|La|Ba|Mn|Ca)$",
        r"^(?:Mg|Zn)-Al$",
        r"^(?:Mg|Zn)/Al$",
        r"^(?:Al2O3|SiO2|ZrO2|CeO2|MgO|C|AC|HAP|FAP|TCP)$",
    ]
    return any(re.fullmatch(pattern, cleaned, flags=re.IGNORECASE) for pattern in support_patterns)


def infer_support_from_catalyst_list(catalyst_list: list[str]) -> str | None:
    """从同一条记录的 catalyst 候选中推断 support。

    参数:
        catalyst_list: 同一 LocalRecord/ExperimentRecord 中拆分出的 catalyst 候选。

    返回:
        一个 support 字符串；如果没有明确 support 则返回 None。
    """
    support_candidates = [clean_catalyst_value(item) for item in catalyst_list if support_like_catalyst(item)]
    if not support_candidates:
        return None
    # 优先使用含 Al 的 mixed oxide support，其次使用第一个 support。
    for candidate in support_candidates:
        if "Al" in candidate:
            return candidate
    return support_candidates[0]


def paper_support_map(local_records: list[LocalRecord] | None, min_count: int = 3) -> dict[str, str]:
    """Infer the dominant support in each paper from repeated local catalyst mentions."""
    support_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    if not local_records:
        return {}

    for local in local_records:
        for catalyst in catalyst_parts(local.fields.get("Catalyst")):
            if support_like_catalyst(catalyst):
                support_counts[local.paper_id][clean_catalyst_value(catalyst)] += 1

    support_by_paper: dict[str, str] = {}
    for paper_id, counts in support_counts.items():
        sorted_counts = sorted(counts.items(), key=lambda item: item[1], reverse=True)
        if sorted_counts and sorted_counts[0][1] >= min_count:
            support_by_paper[paper_id] = sorted_counts[0][0]
    return support_by_paper


def complete_supported_catalyst(catalyst: str, support: str | None) -> str:
    """给简单百分比金属 catalyst 补全 support。

    参数:
        catalyst: 单个 catalyst 候选。
        support: 从同一记录推断出的 support。

    返回:
        如果 catalyst 是 ``0.1% Cu`` 且 support 是 ``Mg-Al``，返回
        ``0.1% Cu/Mg-Al``；否则返回清洗后的原值。
    """
    cleaned = clean_catalyst_value(catalyst)
    if not support or "/" in cleaned:
        return cleaned
    if re.fullmatch(r"\d+(?:\.\d+)?%\s*[A-Z][a-z]?", cleaned):
        return f"{cleaned}/{clean_catalyst_value(support)}"
    return cleaned


def catalyst_sort_value(value: str | None) -> float:
    """根据 catalyst 前导百分比生成排序值。

    参数:
        value: catalyst 字符串。

    返回:
        百分比数值；没有百分比时返回很大的数，使其排在后面。
    """
    if not value:
        return 10**9
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", value)
    return float(match.group(1)) if match else 10**9


def leading_percentage(value: str | None) -> float | None:
    """Return the leading percentage loading from a catalyst name if present."""
    if not value:
        return None
    match = re.search(r"(\d+(?:\.\d+)?)\s*%", value)
    return float(match.group(1)) if match else None


def catalyst_key(value: str) -> str:
    """生成用于 catalyst 去重的标准化 key。

    参数:
        value: catalyst 字符串。

    返回:
        小写、去空格和无关符号后的 key。
    """
    value = clean_catalyst_value(value).lower()
    value = value.replace(" ", "")
    return re.sub(r"[^a-z0-9%/().+-]", "", value)


def normalise_condition_key(value: str | None) -> str:
    """标准化条件字段，用于判断是否属于同一实验条件。"""
    if not value:
        return ""
    value = value.lower()
    value = value.replace(" ", "")
    value = value.replace("vol.%", "%")
    return re.sub(r"[^a-z0-9%./+-]+", "", value)


def condition_signature(fields: dict[str, str | None]) -> tuple[str, ...]:
    """生成实验条件签名。

    参数:
        fields: 实验记录字段。

    返回:
        用于分组的条件 key。相同 catalyst 但温度、压力或空速不同，应保留为不同记录。
    """
    return tuple(
        normalise_condition_key(fields.get(field_name))
        for field_name in [
            "Loading / g",
            "Temperature / K",
            "Gas Mix",
            "Flow rate / mL min-1",
            "LHSV / h-1",
            "WHSV / h-1",
            "GHSV / h-1",
            "Pressure",
        ]
    )


def clean_final_field(field_name: str, value: str | None) -> str | None:
    """清洗最终导出字段的显示格式。

    参数:
        field_name: 目标字段名。
        value: 当前字段值。

    返回:
        清洗后的字段值；None 会原样返回。
    """
    if not value:
        return value
    value = re.sub(r"\s+", " ", value).strip()
    if field_name == "Loading / g":
        parts = split_semicolon_values(value)
        range_part = next((part for part in parts if re.search(r"\d+(?:\.\d+)?\s*-\s*\d+", part)), None)
        if range_part:
            value = range_part
        value = re.sub(r"\s*-\s*", " - ", value)
    elif field_name == "Temperature / K":
        value = re.sub(r"\s*-\s*", " - ", value)
        value = re.sub(r"\s*K\b", "", value, flags=re.IGNORECASE)
    elif field_name == "Gas Mix":
        value = re.sub(r"\bvol\.\s*%", "%", value, flags=re.IGNORECASE)
        value = re.sub(r"\s*%\s*", "% ", value)
        value = re.sub(r"\bethanol\b", "Ethanol", value, flags=re.IGNORECASE)
    elif field_name in {"Conversion / %", "Selectivity / %"}:
        value = value.replace("%", "")
        value = re.sub(r"\s*-\s*", "-", value)
        value = re.sub(r"\s+", " ", value).strip()
    return value


def is_strong_percentage_catalyst(value: str) -> bool:
    """判断 catalyst 是否是强格式百分比催化剂名。

    参数:
        value: catalyst 字符串。

    返回:
        例如 ``10% MgO/C`` 或 ``0.5% Cu/Li-Al`` 返回 True。
    """
    cleaned = clean_catalyst_value(value)
    return bool(re.search(r"\d+(?:\.\d+)?%\s*[A-Za-z0-9()]+/[A-Za-z0-9()\-]+", cleaned))


def is_blacklisted_catalyst(value: str | None) -> bool:
    """判断 catalyst 候选是否命中黑名单。

    参数:
        value: catalyst 候选字符串。

    返回:
        如果是 GC-MS、XRD、BET 等明显不是催化剂的词，则返回 True。
    """
    if not value:
        return True
    return any(re.search(pattern, value, flags=re.IGNORECASE) for pattern in CATALYST_BLACKLIST_PATTERNS)


def is_plausible_catalyst(value: str | None) -> bool:
    """判断 catalyst 候选是否值得保留为最终行。

    参数:
        value: catalyst 候选字符串。

    返回:
        如果格式像真实催化剂且未命中黑名单，则返回 True。
    """
    if not value or is_blacklisted_catalyst(value):
        return False
    cleaned = clean_catalyst_value(value)
    if len(cleaned) < 2 or len(cleaned) > 80:
        return False
    if re.fullmatch(r"\d+(?:\.\d+)?%\s*[A-Za-z]?", cleaned):
        return False
    formula_like = bool(re.fullmatch(r"[a-z]?[- ]?[A-Z][a-z]?\d*(?:[A-Z][a-z]?\d*){1,}[A-Za-z0-9]*", cleaned))
    return bool(
        re.search(r"[A-Z][a-z]?", cleaned)
        and (
            "/" in cleaned
            or "-" in cleaned
            or "%" in cleaned
            or "(" in cleaned
            or formula_like
            or cleaned in {"MgO", "HAP", "FAP", "TCP", "b-TCP", "Mg3(PO4)2", "Sr3(PO4)2"}
        )
    )


def merge_values(field_name: str, existing: str | None, new_value: str | None) -> str | None:
    """合并两个字段值，并避免重复候选。

    参数:
        existing: 已有字段值。
        new_value: 新字段值。

    返回:
        合并后的字段值。
    """
    if not existing:
        return new_value
    if not new_value:
        return existing
    if field_name in SINGLE_VALUE_FIELDS:
        return existing
    parts = split_semicolon_values(existing)
    for part in split_semicolon_values(new_value):
        if part not in parts:
            parts.append(part)
    return "; ".join(parts)


def clone_with_catalyst(record: ExperimentRecord, catalyst: str) -> ExperimentRecord:
    """复制实验记录，并只保留一个 catalyst。

    参数:
        record: 原始 ExperimentRecord。
        catalyst: 要保留的单个 catalyst 值。

    返回:
        新 ExperimentRecord。
    """
    fields = {field_name: record.fields.get(field_name) for field_name in TARGET_COLUMNS}
    support = infer_support_from_catalyst_list(catalyst_parts(record.fields.get("Catalyst")))
    fields["Catalyst"] = complete_supported_catalyst(catalyst, support)
    return ExperimentRecord(
        experiment_id=record.experiment_id,
        paper_id=record.paper_id,
        fields=fields,
        linked_local_record_ids=list(record.linked_local_record_ids),
        confidence=record.confidence,
        needs_review=record.needs_review,
    )


def merge_record_group(record_list: list[ExperimentRecord], experiment_id: str) -> ExperimentRecord:
    """把同一 catalyst 的重复记录合并为一条最终记录。

    参数:
        record_list: 被认为属于同一 catalyst key 的记录列表。
        experiment_id: 新最终记录的 ID。

    返回:
        合并后的 ExperimentRecord。
    """
    first = record_list[0]
    fields = {field_name: None for field_name in TARGET_COLUMNS}
    fields["Paper"] = first.fields.get("Paper") or first.paper_id
    fields["Catalyst"] = first.fields.get("Catalyst")
    linked_ids: list[str] = []

    for record in record_list:
        for field_name in TARGET_COLUMNS:
            if field_name == "Catalyst":
                continue
            fields[field_name] = merge_values(field_name, fields.get(field_name), record.fields.get(field_name))
        for local_id in record.linked_local_record_ids:
            if local_id not in linked_ids:
                linked_ids.append(local_id)

    for field_name in TARGET_COLUMNS:
        fields[field_name] = clean_final_field(field_name, fields.get(field_name))

    return ExperimentRecord(
        experiment_id=experiment_id,
        paper_id=first.paper_id,
        fields=fields,
        linked_local_record_ids=linked_ids,
        confidence=max((record.confidence or 0.0) for record in record_list) or None,
        needs_review=(
            any(record.needs_review for record in record_list)
            or not (fields.get("Conversion / %") or fields.get("Selectivity / %"))
        ),
    )


def is_performance_record(local: LocalRecord) -> bool:
    """判断 LocalRecord 是否包含性能指标。

    参数:
        local: 局部记录。

    返回:
        如果包含 Conversion 或 Selectivity，则返回 True。
    """
    return bool(local.fields.get("Conversion / %") or local.fields.get("Selectivity / %"))


def has_catalyst(local: LocalRecord) -> bool:
    """判断 LocalRecord 是否包含 Catalyst 字段。

    参数:
        local: 局部记录。

    返回:
        有 Catalyst 则返回 True。
    """
    return bool(local.fields.get("Catalyst"))


def valid_performance_value(value: str | None) -> bool:
    """判断 performance 值是否有效。

    参数:
        value: Conversion 或 Selectivity 字段值。

    返回:
        如果包含数字，则认为基本有效。
    """
    if not value:
        return False
    return bool(re.search(r"\d", value))


def has_final_performance(record: ExperimentRecord) -> bool:
    """判断最终实验记录是否包含至少一个性能指标。

    参数:
        record: 后处理后的实验记录。

    返回:
        如果 Conversion 或 Selectivity 至少有一个有效数字，则返回 True。
    """
    return (
        valid_performance_value(record.fields.get("Conversion / %"))
        or valid_performance_value(record.fields.get("Selectivity / %"))
    )


def condition_field_count(record: ExperimentRecord) -> int:
    """统计最终实验记录中非空实验条件字段数量。

    参数:
        record: 后处理后的实验记录。

    返回:
        Loading、Temperature、Gas Mix、Flow rate、Space velocity、Pressure 中非空字段数量。
    """
    return sum(1 for field_name in CONDITION_FIELDS if record.fields.get(field_name))


def has_strong_condition_only_signal(record: ExperimentRecord) -> bool:
    """判断无 performance 的记录是否仍应进入最终表。

    参数:
        record: 后处理后的实验记录。

    返回:
    如果 catalyst 格式明确，且有足够实验条件字段，则返回 True。

    说明:
        有些论文的 Conversion / Selectivity 在图或 Supplementary Information 中，
        正文 PDF 里只能抽到 catalyst 和实验条件。此类记录仍应进入最终表，
        只是 performance 字段为空，后续人工或图表处理补全。
    """
    catalyst = record.fields.get("Catalyst") or ""
    if not is_plausible_catalyst(catalyst):
        return False
    condition_count = condition_field_count(record)
    if is_strong_percentage_catalyst(catalyst) and condition_count >= 1:
        return True
    if "%" in catalyst and condition_count >= 1:
        return True
    return condition_count >= 3


def should_keep_final_record(record: ExperimentRecord) -> bool:
    """判断一条后处理记录是否进入最终 Excel。

    参数:
        record: 后处理后的实验记录。

    返回:
        有 performance 的记录保留；没有 performance 但有强 catalyst 和足够条件的记录也保留。
    """
    return has_final_performance(record) or has_strong_condition_only_signal(record)


def same_identity_for_subsumption(left: ExperimentRecord, right: ExperimentRecord) -> bool:
    """Return True when two rows describe the same catalyst/performance identity."""
    left_catalyst = catalyst_key(left.fields.get("Catalyst") or "")
    right_catalyst = catalyst_key(right.fields.get("Catalyst") or "")
    if not left_catalyst or left_catalyst != right_catalyst:
        return False
    for field_name in ["Conversion / %", "Selectivity / %"]:
        left_value = clean_final_field(field_name, left.fields.get(field_name))
        right_value = clean_final_field(field_name, right.fields.get(field_name))
        if left_value and right_value and left_value != right_value:
            return False
    return True


def record_subsumed_by(left: ExperimentRecord, right: ExperimentRecord) -> bool:
    """Check whether all non-empty values in left are already present in right."""
    if left.paper_id != right.paper_id:
        return False
    if not same_identity_for_subsumption(left, right):
        return False

    has_less_information = False
    for field_name in TARGET_COLUMNS:
        if field_name == "Paper":
            continue
        left_value = clean_final_field(field_name, left.fields.get(field_name))
        right_value = clean_final_field(field_name, right.fields.get(field_name))
        if left_value and right_value and normalise_condition_key(left_value) != normalise_condition_key(right_value):
            return False
        if left_value and not right_value:
            return False
        if right_value and not left_value:
            has_less_information = True
    return has_less_information


def remove_subsumed_records(record_list: list[ExperimentRecord]) -> list[ExperimentRecord]:
    """Drop duplicate rows that contain only a subset of another row's information."""
    keep_list: list[ExperimentRecord] = []
    for index, record in enumerate(record_list):
        if any(
            index != other_index and record_subsumed_by(record, other_record)
            for other_index, other_record in enumerate(record_list)
        ):
            continue
        keep_list.append(record)
    return keep_list


def catalyst_frequency_map(local_records: list[LocalRecord] | None) -> dict[str, dict[str, int]]:
    """Count how often each catalyst candidate appears in local text/table records."""
    frequency: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    if not local_records:
        return frequency
    for local in local_records:
        for catalyst in catalyst_parts(local.fields.get("Catalyst")):
            key = catalyst_key(catalyst)
            if key:
                frequency[local.paper_id][key] += 1
    return frequency


def select_condition_only_records(
    record_list: list[ExperimentRecord],
    frequency: dict[str, int],
    max_records: int = 3,
) -> list[ExperimentRecord]:
    """Limit condition-only fallback rows to the strongest catalyst candidates.

    This prevents a paper's references or discussion section from generating many
    final rows when no direct performance table/text row was found.
    """
    same_condition_only = len({condition_signature(record.fields) for record in record_list}) == 1
    strong_percentage_count = sum(
        1 for record in record_list if is_strong_percentage_catalyst(record.fields.get("Catalyst") or "")
    )
    if same_condition_only and strong_percentage_count >= 2:
        effective_max_records = max(max_records, min(strong_percentage_count, 6))
    elif same_condition_only:
        effective_max_records = 1
    else:
        effective_max_records = max_records

    if len(record_list) <= effective_max_records:
        return record_list
    sorted_records = sorted(
        record_list,
        key=lambda record: (
            frequency.get(catalyst_key(record.fields.get("Catalyst") or ""), 0),
            condition_field_count(record),
            1 if support_like_catalyst(record.fields.get("Catalyst") or "") else 0,
        ),
        reverse=True,
    )
    percentages = [
        value
        for record in sorted_records
        if (value := leading_percentage(record.fields.get("Catalyst"))) is not None
    ]
    low_percentage_values = [value for value in percentages if 0 < value < 1]
    if len(low_percentage_values) >= 3:
        low_series_max = max(low_percentage_values)
        sorted_records = [
            record
            for record in sorted_records
            if (leading_percentage(record.fields.get("Catalyst")) or 0) <= low_series_max * 1.5
        ]
    return sorted_records[:effective_max_records]


def local_record_to_experiment(local: LocalRecord, experiment_id: str) -> ExperimentRecord:
    """把高质量 LocalRecord 直接转换成 ExperimentRecord。

    参数:
        local: 同时包含 catalyst 和 performance 的局部记录。
        experiment_id: 新实验记录 ID。

    返回:
        ExperimentRecord。
    """
    fields = {field_name: local.fields.get(field_name) for field_name in TARGET_COLUMNS}
    fields["Paper"] = fields.get("Paper") or local.paper_id
    for field_name in TARGET_COLUMNS:
        if field_name == "Catalyst" and fields.get(field_name):
            fields[field_name] = clean_catalyst_value(fields[field_name] or "")
        else:
            fields[field_name] = clean_final_field(field_name, fields.get(field_name))
    return ExperimentRecord(
        experiment_id=experiment_id,
        paper_id=local.paper_id,
        fields=fields,
        linked_local_record_ids=[local.local_record_id],
        confidence=local.confidence,
        needs_review=False,
    )


def context_records_by_paper(local_list: list[LocalRecord]) -> dict[str, list[LocalRecord]]:
    """按 paper 收集只包含条件的上下文记录。

    参数:
        local_list: 全部 LocalRecord。

    返回:
        paper_id 到 context LocalRecord 列表的映射。
    """
    context_dict: dict[str, list[LocalRecord]] = defaultdict(list)
    for local in local_list:
        has_condition = any(local.fields.get(field_name) for field_name in CONDITION_FIELDS)
        if has_condition and not has_catalyst(local) and not is_performance_record(local):
            context_dict[local.paper_id].append(local)
    return context_dict


def unique_shared_context_by_paper(local_list: list[LocalRecord]) -> dict[str, list[LocalRecord]]:
    """Keep only paper-level condition values that are unique within one paper.

    Shared condition broadcasting is useful only when a condition is clearly
    global for the paper. If a paper contains several temperatures, pressures,
    gas mixes or space velocities in condition-only text, broadcasting them all
    creates wrong final rows. This function keeps a field only when that field
    has one normalized value in the paper-level context records.
    """
    context_dict = context_records_by_paper(local_list)
    result: dict[str, list[LocalRecord]] = {}

    for paper_id, context_list in context_dict.items():
        values_by_field: dict[str, dict[str, str]] = defaultdict(dict)
        for local in context_list:
            for field_name in CONDITION_FIELDS:
                value = clean_final_field(field_name, local.fields.get(field_name))
                if not value:
                    continue
                for part in split_semicolon_values(value):
                    key = normalise_condition_key(part)
                    if key:
                        values_by_field[field_name][key] = part

        shared_records: list[LocalRecord] = []
        for local in context_list:
            fields: dict[str, str | None] = {}
            for field_name in CONDITION_FIELDS:
                value = clean_final_field(field_name, local.fields.get(field_name))
                if not value:
                    continue
                unique_values = values_by_field.get(field_name, {})
                if len(unique_values) == 1:
                    fields[field_name] = next(iter(unique_values.values()))
            if fields:
                shared_records.append(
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
        result[paper_id] = shared_records

    return result


def fill_record_context(record: ExperimentRecord, context_list: list[LocalRecord]) -> None:
    """用 paper-level context 补充实验记录缺失条件。

    参数:
        record: 需要补充的实验记录。
        context_list: 同一 paper 的条件上下文记录列表。
    """
    for local in context_list:
        changed = False
        for field_name in CONDITION_FIELDS:
            if record.fields.get(field_name):
                continue
            value = clean_final_field(field_name, local.fields.get(field_name))
            if value:
                record.fields[field_name] = value
                changed = True
        if changed and local.local_record_id not in record.linked_local_record_ids:
            record.linked_local_record_ids.append(local.local_record_id)


def high_quality_local_experiments(local_list: list[LocalRecord]) -> list[ExperimentRecord]:
    """优先从高质量 LocalRecord 构建最终实验行。

    参数:
        local_list: 全部 LocalRecord。

    返回:
        基于 catalyst + performance 局部记录生成的最终 ExperimentRecord 列表。
    """
    context_dict = unique_shared_context_by_paper(local_list)
    support_by_paper = paper_support_map(local_list)
    group_dict: dict[tuple[str, str], list[ExperimentRecord]] = defaultdict(list)

    for local in local_list:
        if not has_catalyst(local):
            continue
        has_valid_performance = (
            valid_performance_value(local.fields.get("Conversion / %"))
            or valid_performance_value(local.fields.get("Selectivity / %"))
        )
        has_condition = any(local.fields.get(field_name) for field_name in CONDITION_FIELDS)
        if not has_valid_performance and not has_condition:
            continue
        if not has_valid_performance and local.source_type != "table":
            local_condition_count = sum(1 for field_name in CONDITION_FIELDS if local.fields.get(field_name))
            local_catalyst = local.fields.get("Catalyst") or ""
            if local_condition_count < 3 and "%" not in local_catalyst:
                continue
        local_catalyst_parts = catalyst_parts(local.fields.get("Catalyst"))
        support = infer_support_from_catalyst_list(local_catalyst_parts) or support_by_paper.get(local.paper_id)
        for catalyst in local_catalyst_parts:
            catalyst = complete_supported_catalyst(catalyst, support)
            if support_like_catalyst(catalyst) and any("%" in item for item in local_catalyst_parts):
                continue
            if not is_plausible_catalyst(catalyst):
                continue
            cloned = local_record_to_experiment(local, f"EXP{len(group_dict) + 1:06d}")
            cloned.fields["Catalyst"] = catalyst
            fill_record_context(cloned, context_dict.get(local.paper_id, []))
            if not has_final_performance(cloned) and not has_strong_condition_only_signal(cloned):
                continue
            group_dict[
                (
                    local.paper_id,
                    catalyst_key(cloned.fields["Catalyst"] or ""),
                    condition_signature(cloned.fields),
                )
            ].append(cloned)

    final_list: list[ExperimentRecord] = []
    for group in group_dict.values():
        final_list.append(merge_record_group(group, f"EXP{len(final_list) + 1:06d}"))
    final_list = remove_subsumed_records(final_list)
    return sorted(final_list, key=lambda record: (record.paper_id, catalyst_sort_value(record.fields.get("Catalyst"))))


def postprocess_experiments(
    experiment_list: list[ExperimentRecord],
    local_records: list[LocalRecord] | None = None,
) -> list[ExperimentRecord]:
    """后处理 raw ExperimentRecord，生成最终实验行。

    参数:
        experiment_list: link_records.py 生成的 raw ExperimentRecord。
        local_records: 可选 LocalRecord；如果提供，会优先使用高质量局部记录构建最终行。

    返回:
        清洗、去重、补上下文后的最终 ExperimentRecord 列表。
    """
    if local_records:
        local_experiment_list = high_quality_local_experiments(local_records)
        if local_experiment_list:
            return local_experiment_list

    catalyst_frequency = catalyst_frequency_map(local_records)
    support_by_paper = paper_support_map(local_records)
    paper_dict: dict[str, list[ExperimentRecord]] = defaultdict(list)
    for record in experiment_list:
        paper_dict[record.paper_id].append(record)

    final_list: list[ExperimentRecord] = []
    for paper_id, paper_record_list in paper_dict.items():
        split_list: list[ExperimentRecord] = []
        for record in paper_record_list:
            catalyst_list = catalyst_parts(record.fields.get("Catalyst"))
            if not catalyst_list:
                split_list.append(record)
                continue
            support = infer_support_from_catalyst_list(catalyst_list) or support_by_paper.get(record.paper_id)
            split_list.extend(
                clone_with_catalyst(record, complete_supported_catalyst(catalyst, support))
                for catalyst in catalyst_list
                if not (support_like_catalyst(catalyst) and any("%" in item for item in catalyst_list))
                if is_plausible_catalyst(catalyst)
            )

        strong_list = [
            record
            for record in split_list
            if is_strong_percentage_catalyst(record.fields.get("Catalyst") or "")
        ]
        if strong_list:
            split_list = strong_list

        group_dict: dict[tuple[str, tuple[str, ...]], list[ExperimentRecord]] = defaultdict(list)
        for record in split_list:
            catalyst = record.fields.get("Catalyst")
            catalyst_part = catalyst_key(catalyst) if catalyst else f"no_catalyst_{len(group_dict)}"
            key = (catalyst_part, condition_signature(record.fields))
            group_dict[key].append(record)

        paper_final_records: list[ExperimentRecord] = []
        for group in group_dict.values():
            merged_record = merge_record_group(group, f"EXP{len(final_list) + 1:06d}")
            if should_keep_final_record(merged_record):
                paper_final_records.append(merged_record)

        performance_records = [record for record in paper_final_records if has_final_performance(record)]
        condition_only_records = [record for record in paper_final_records if not has_final_performance(record)]
        condition_only_records = select_condition_only_records(
            condition_only_records,
            catalyst_frequency.get(paper_id, {}),
        )
        final_list.extend(remove_subsumed_records(performance_records + condition_only_records))

    final_list = remove_subsumed_records(final_list)
    return sorted(final_list, key=lambda record: (record.paper_id, catalyst_sort_value(record.fields.get("Catalyst"))))
