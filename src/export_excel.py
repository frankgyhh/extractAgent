"""Excel 导出模块。

本模块把最终实验记录、中间证据和 LocalRecord 写入同一个 Excel 文件。
Excel 中的多个 sheet 用于同时支持最终结果查看和错误追踪。
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

from schemas import TARGET_COLUMNS

ILLEGAL_EXCEL_CHARS = re.compile(r"[\x00-\x08\x0B-\x0C\x0E-\x1F]")
CONDITION_COLUMNS = [
    "Loading / g",
    "Temperature / K",
    "Gas Mix",
    "Flow rate / mL min-1",
    "LHSV / h-1",
    "WHSV / h-1",
    "GHSV / h-1",
    "Pressure",
]
PERFORMANCE_COLUMNS = ["Conversion / %", "Selectivity / %"]
EXPORT_META_COLUMNS = ["needs_review", "quality_score", "review_reason"]


def load_json(path: Path) -> list[dict[str, Any]]:
    """读取 JSON 列表文件。

    参数:
        path: JSON 文件路径。

    返回:
        字典列表。
    """
    return json.loads(path.read_text(encoding="utf-8"))


def clean_excel_value(value: Any) -> Any:
    """清除 Excel 不接受的控制字符。

    参数:
        value: 任意单元格值。

    返回:
        如果是字符串则移除非法字符，否则原样返回。
    """
    if isinstance(value, str):
        return ILLEGAL_EXCEL_CHARS.sub("", value)
    return value


def clean_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """写入 Excel 前清洗 DataFrame 中的字符串单元格。

    参数:
        df: 待写入的 DataFrame。

    返回:
        清洗后的 DataFrame。
    """
    if df.empty:
        return df
    return df.map(clean_excel_value)


def row_has_value(row: dict[str, Any], column: str) -> bool:
    """Return True when a row field contains a non-empty value."""
    value = row.get(column)
    if value is None:
        return False
    if isinstance(value, float) and pd.isna(value):
        return False
    return bool(str(value).strip())


def condition_count(row: dict[str, Any]) -> int:
    """Count how many condition fields are present in an experiment row."""
    return sum(1 for column in CONDITION_COLUMNS if row_has_value(row, column))


def has_performance(row: dict[str, Any]) -> bool:
    """Return True when conversion or selectivity has been extracted."""
    return any(valid_performance_value(row.get(column)) for column in PERFORMANCE_COLUMNS)


def has_complete_performance(row: dict[str, Any]) -> bool:
    """Return True when both conversion and selectivity are valid numeric fields."""
    return all(valid_performance_value(row.get(column)) for column in PERFORMANCE_COLUMNS)


def valid_performance_value(value: Any) -> bool:
    """Validate conversion/selectivity cells before they enter the final sheet."""
    if value is None:
        return False
    if isinstance(value, float) and pd.isna(value):
        return False
    text = str(value).strip()
    if not text:
        return False
    if re.search(r"[A-Za-z]", text):
        return False
    return bool(
        re.fullmatch(
            r"\d+(?:\.\d+)?\s*%?(?:\s*[-–]\s*\d+(?:\.\d+)?\s*%?)?"
            r"(?:\s*[;,]\s*\d+(?:\.\d+)?\s*%?(?:\s*[-–]\s*\d+(?:\.\d+)?\s*%?)?)*",
            text,
        )
    )


def catalyst_is_weak(row: dict[str, Any]) -> bool:
    """Detect catalyst values that are likely too weak for a high-confidence row."""
    catalyst = str(row.get("Catalyst") or "").strip()
    if not catalyst:
        return True
    if len(catalyst) < 2:
        return True
    if re.fullmatch(r"\d+(?:\.\d+)?\s*%?", catalyst):
        return True
    return False


def build_review_reason(row: dict[str, Any], experiment: dict[str, Any]) -> str:
    """Explain why an experiment row should be reviewed."""
    reason_list: list[str] = []
    if experiment.get("needs_review", False):
        reason_list.append("linked_record_marked_review")
    for column in PERFORMANCE_COLUMNS:
        if row_has_value(row, column) and not valid_performance_value(row.get(column)):
            reason_list.append(f"invalid_{column}")
    if not has_complete_performance(row):
        reason_list.append("missing_conversion_selectivity")
    if condition_count(row) < 2:
        reason_list.append("few_condition_fields")
    if catalyst_is_weak(row):
        reason_list.append("weak_or_missing_catalyst")
    return "; ".join(dict.fromkeys(reason_list))


def build_quality_score(row: dict[str, Any], experiment: dict[str, Any]) -> int:
    """Create a simple interpretable score for ranking extracted rows."""
    score = 0
    if row_has_value(row, "Catalyst"):
        score += 2
    score += condition_count(row)
    if has_performance(row):
        score += 3
    if experiment.get("needs_review", False):
        score -= 1
    if catalyst_is_weak(row):
        score -= 2
    return score


def is_high_confidence_row(row: dict[str, Any], experiment: dict[str, Any]) -> bool:
    """Decide whether a row should enter the high-confidence final sheet."""
    if experiment.get("needs_review", False):
        return False
    if catalyst_is_weak(row):
        return False
    if not has_complete_performance(row):
        return False
    return condition_count(row) >= 1


def experiment_to_row(experiment: dict[str, Any]) -> dict[str, Any]:
    """Convert one ExperimentRecord dictionary into one export row."""
    fields = experiment.get("fields", {})
    row = {column: fields.get(column) for column in TARGET_COLUMNS}
    row["needs_review"] = not is_high_confidence_row(row, experiment)
    row["quality_score"] = build_quality_score(row, experiment)
    row["review_reason"] = build_review_reason(row, experiment)
    return row


def experiments_to_dataframe(experiment_list: list[dict[str, Any]]) -> pd.DataFrame:
    """把 ExperimentRecord 转换成最终结果表。

    参数:
        experiment_list: ExperimentRecord 字典列表。

    返回:
        只包含 TARGET_COLUMNS 的 Final_Experiments DataFrame。
    """
    row_list: list[dict[str, Any]] = []
    for experiment in experiment_list:
        fields = experiment.get("fields", {})
        row_list.append({column: fields.get(column) for column in TARGET_COLUMNS})

    return pd.DataFrame(row_list, columns=TARGET_COLUMNS)


def experiment_metadata_to_dataframe(experiment_list: list[dict[str, Any]]) -> pd.DataFrame:
    """把 ExperimentRecord 转换成元数据表。

    参数:
        experiment_list: ExperimentRecord 字典列表。

    返回:
        包含 experiment_id、linked_local_record_ids、confidence 等信息的 DataFrame。
    """
    row_list: list[dict[str, Any]] = []
    for experiment in experiment_list:
        row_list.append(
            {
                "experiment_id": experiment.get("experiment_id"),
                "paper_id": experiment.get("paper_id"),
                "linked_local_record_ids": "; ".join(experiment.get("linked_local_record_ids", [])),
                "needs_review": experiment.get("needs_review", False),
                "confidence": experiment.get("confidence"),
                "quality_score": build_quality_score(
                    {column: experiment.get("fields", {}).get(column) for column in TARGET_COLUMNS},
                    experiment,
                ),
                "review_reason": build_review_reason(
                    {column: experiment.get("fields", {}).get(column) for column in TARGET_COLUMNS},
                    experiment,
                ),
            }
        )
    return pd.DataFrame(row_list)


def evidence_to_dataframe(evidence_list: list[dict[str, Any]]) -> pd.DataFrame:
    """把 FieldEvidence 转换成扁平证据表。

    参数:
        evidence_list: FieldEvidence 字典列表。

    返回:
        Field_Evidence sheet 对应的 DataFrame。
    """
    preferred_columns = [
        "evidence_id",
        "paper_id",
        "field_name",
        "value",
        "raw_value",
        "source_type",
        "page",
        "source_id",
        "confidence",
        "extractor",
        "evidence_text",
    ]
    df_evidence = pd.DataFrame(evidence_list)
    if df_evidence.empty:
        return pd.DataFrame(columns=preferred_columns)
    columns = [column for column in preferred_columns if column in df_evidence.columns]
    extra = [column for column in df_evidence.columns if column not in columns]
    return df_evidence[columns + extra]


def export_excel(
    experiments_path: Path,
    output_path: Path,
    evidence_path: Path | None = None,
    local_records_path: Path | None = None,
) -> None:
    """导出完整 Excel workbook。

    参数:
        experiments_path: 最终 ExperimentRecord JSON 路径。
        output_path: 输出 Excel 文件路径。
        evidence_path: 可选 FieldEvidence JSON 路径。
        local_records_path: 可选 LocalRecord JSON 路径。
    """
    experiment_list = load_json(experiments_path)
    df_experiment = experiments_to_dataframe(experiment_list)
    df_metadata = experiment_metadata_to_dataframe(experiment_list)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        clean_dataframe(df_experiment).to_excel(writer, sheet_name="Final_Experiments", index=False)
        clean_dataframe(df_metadata).to_excel(writer, sheet_name="Experiment_Metadata", index=False)

        if evidence_path:
            df_evidence = evidence_to_dataframe(load_json(evidence_path))
            clean_dataframe(df_evidence).to_excel(writer, sheet_name="Field_Evidence", index=False)

        if local_records_path:
            df_local = pd.DataFrame(load_json(local_records_path))
            clean_dataframe(df_local).to_excel(writer, sheet_name="Local_Records", index=False)


def main() -> None:
    """命令行入口，用于单独把实验 JSON 导出为 Excel。"""
    parser = argparse.ArgumentParser(description="Export extraction results to Excel.")
    parser.add_argument("--experiments", type=Path, required=True, help="ExperimentRecord JSON file.")
    parser.add_argument("--out", type=Path, required=True, help="Output .xlsx path.")
    parser.add_argument("--evidence", type=Path, default=None, help="Optional FieldEvidence JSON file.")
    parser.add_argument("--local-records", type=Path, default=None, help="Optional LocalRecord JSON file.")
    args = parser.parse_args()

    export_excel(
        experiments_path=args.experiments,
        output_path=args.out,
        evidence_path=args.evidence,
        local_records_path=args.local_records,
    )

    print(f"Exported: {args.out}")


if __name__ == "__main__":
    main()
