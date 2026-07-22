"""LocalRecord 构建模块。

本模块把文本和表格抽取出的 FieldEvidence 按局部来源合并。
同一个文本窗口或同一表格行中的字段会形成一个 LocalRecord。
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from models import FieldEvidence, LocalRecord


def load_evidence_files(paths: list[Path]) -> list[FieldEvidence]:
    """读取字段证据文件，并分配稳定 evidence_id。

    参数:
        paths: 一个或多个 FieldEvidence JSON 文件路径。

    返回:
        FieldEvidence 对象列表，每条证据都有 evidence_id。
    """
    evidence_list: list[FieldEvidence] = []
    counter = 1

    for path in paths:
        evidence_data = json.loads(path.read_text(encoding="utf-8"))
        for item in evidence_data:
            item = dict(item)
            item["evidence_id"] = item.get("evidence_id") or f"E{counter:06d}"
            evidence_list.append(FieldEvidence(**item))
            counter += 1

    return evidence_list


SINGLE_VALUE_FIELDS = {"Conversion / %", "Selectivity / %"}


def loading_range_contains(range_value: str, scalar_value: str) -> bool:
    """Return True when scalar_value is already covered by a loading range."""
    range_match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*", range_value)
    scalar_match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", scalar_value)
    if not range_match or not scalar_match:
        return False
    low = float(range_match.group(1))
    high = float(range_match.group(2))
    scalar = float(scalar_match.group(1))
    return min(low, high) <= scalar <= max(low, high)


def merge_field_value(field_name: str, existing: str | None, new_value: str | None) -> str | None:
    """合并同一局部来源中的同字段值。

    参数:
        existing: 已存在的字段值。
        new_value: 新抽取到的字段值。

    返回:
        合并后的字段值；不同值会用分号保留多个候选。
    """
    if not existing:
        return new_value
    if not new_value or new_value == existing:
        return existing
    if field_name in SINGLE_VALUE_FIELDS:
        return None
    if field_name == "Loading / g":
        existing_parts = [part.strip() for part in existing.split(";") if part.strip()]
        if any(loading_range_contains(part, new_value) for part in existing_parts):
            return existing
        if any(loading_range_contains(new_value, part) for part in existing_parts):
            return new_value

    parts = [part.strip() for part in existing.split(";") if part.strip()]
    if new_value not in parts:
        parts.append(new_value)
    return "; ".join(parts)


def build_local_records(evidence_list: list[FieldEvidence]) -> list[LocalRecord]:
    """把 FieldEvidence 分组为 LocalRecord。

    参数:
        evidence_list: 文本和表格抽取出的字段证据列表。

    返回:
        LocalRecord 列表。

    分组依据:
        paper_id、source_type、page、source_id。
    """
    grouped: dict[tuple[str, str, int | None, str], list[FieldEvidence]] = defaultdict(list)

    for evidence in evidence_list:
        source_id = evidence.source_id or f"page_{evidence.page}"
        key = (evidence.paper_id, evidence.source_type, evidence.page, source_id)
        grouped[key].append(evidence)

    local_list: list[LocalRecord] = []
    for index, ((paper_id, source_type, page, source_id), group) in enumerate(grouped.items(), start=1):
        fields: dict[str, str | None] = {}
        evidence_ids: list[str] = []

        for evidence in group:
            fields[evidence.field_name] = merge_field_value(
                evidence.field_name,
                fields.get(evidence.field_name),
                evidence.value,
            )
            if evidence.evidence_id:
                evidence_ids.append(evidence.evidence_id)

        local_list.append(
            LocalRecord(
                paper_id=paper_id,
                local_record_id=f"LR{index:06d}",
                source_type=source_type,
                page=page,
                evidence_ids=evidence_ids,
                fields=fields,
                confidence=_mean_confidence(group),
            )
        )

    return local_list


def _mean_confidence(evidence_list: list[FieldEvidence]) -> float | None:
    """计算一组字段证据的平均置信度。

    参数:
        evidence_list: 同一个 LocalRecord 内的 FieldEvidence 列表。

    返回:
        平均 confidence；如果都没有 confidence，则返回 None。
    """
    score_list = [record.confidence for record in evidence_list if record.confidence is not None]
    if not score_list:
        return None
    return sum(score_list) / len(score_list)


def write_json(path: Path, data: list[dict[str, Any]]) -> None:
    """写出 JSON 文件。

    参数:
        path: 输出路径。
        data: 要写出的字典列表。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    """命令行入口，用于单独从 FieldEvidence 构建 LocalRecord。"""
    parser = argparse.ArgumentParser(description="Build LocalRecord JSON from FieldEvidence JSON.")
    parser.add_argument(
        "--evidence",
        type=Path,
        nargs="+",
        required=True,
        help="One or more FieldEvidence JSON files.",
    )
    parser.add_argument(
        "--out-local-records",
        type=Path,
        required=True,
        help="Output LocalRecord JSON path.",
    )
    parser.add_argument(
        "--out-evidence",
        type=Path,
        default=None,
        help="Optional output FieldEvidence JSON with assigned evidence IDs.",
    )
    args = parser.parse_args()

    evidence_list = load_evidence_files(args.evidence)
    local_list = build_local_records(evidence_list)

    write_json(args.out_local_records, [record.to_dict() for record in local_list])
    if args.out_evidence:
        write_json(args.out_evidence, [record.to_dict() for record in evidence_list])

    print(f"Evidence records: {len(evidence_list)}")
    print(f"Local records: {len(local_list)}")
    print(f"Output local records: {args.out_local_records}")
    if args.out_evidence:
        print(f"Output evidence with IDs: {args.out_evidence}")


if __name__ == "__main__":
    main()
