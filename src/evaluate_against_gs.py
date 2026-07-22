"""对比系统抽取结果和 gs.xlsx 人工参考表。

本脚本用于开发阶段评估抽取效果。它不会改变抽取结果，只读取：
- gs.xlsx
- outputs/.../all_results.xlsx

然后输出一个多 sheet Excel 报告，帮助定位：
- gold 中有但系统没抽到的行
- 系统多抽出的行
- 已匹配行中哪些字段一致/不一致
"""

from __future__ import annotations

import argparse
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import pandas as pd

from load_gold import load_gold
from schemas import TARGET_COLUMNS


KEY_COLUMNS = ["Paper", "Catalyst"]
VALUE_COLUMNS = [column for column in TARGET_COLUMNS if column not in KEY_COLUMNS]
MATCH_THRESHOLD = 0.72


def clean_text(value: Any) -> str:
    """把单元格值转换成便于比较的字符串。"""
    if pd.isna(value):
        return ""
    text = str(value).strip()
    text = re.sub(r"\s+", " ", text)
    return text


def has_complete_performance(row: pd.Series) -> bool:
    """判断预测行是否同时包含 Conversion 和 Selectivity。"""
    return bool(clean_text(row.get("Conversion / %")) and clean_text(row.get("Selectivity / %")))


def normalise_paper(value: Any) -> str:
    """标准化 Paper 名称，用于匹配。"""
    text = clean_text(value).lower()
    text = text.replace("_", " ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalise_catalyst(value: Any) -> str:
    """标准化 Catalyst 名称，用于近似匹配。"""
    text = clean_text(value).lower()
    text = text.replace("mgo/ac", "mgo/c")
    text = text.replace("activated carbon", "c")
    text = text.replace("active carbon", "c")
    text = text.replace("carbon support", "c")
    text = text.replace("graphite", "g")
    text = text.replace("alox", "al")
    text = text.replace("mgalo", "mg-al")
    text = text.replace("znalo", "zn-al")
    text = text.replace("mgalox", "mg-al")
    text = text.replace("znalox", "zn-al")
    text = re.sub(r"\box\b", "", text)
    text = re.sub(r"[^a-z0-9.%/+-]+", "", text)
    return text


def correct_gold_catalyst_for_eval(row: pd.Series) -> str:
    """Apply manual gold-table corrections used only for evaluation."""
    catalyst = clean_text(row.get("Catalyst"))
    if normalise_paper(row.get("Paper")) == "lopez olmos 2020":
        catalyst = re.sub(r"/C\b", "/G", catalyst, flags=re.IGNORECASE)
        catalyst = re.sub(r"-C\b", "-G", catalyst, flags=re.IGNORECASE)
    return catalyst


def resolve_blank_gold_paper(row: pd.Series) -> str:
    """给 gs.xlsx 中少数空 Paper 行补充可评估的 Paper 名称。

    当前 gs.xlsx 末尾 5Cu/C、5Cu-Mg/C 等行对应 Lopez-Olmos 2020。
    如果未来 gold 表补全 Paper 列，这个函数不会影响已有值。
    """
    paper = clean_text(row.get("Paper"))
    if paper:
        return paper
    catalyst = normalise_catalyst(row.get("Catalyst"))
    if catalyst.startswith("5cu"):
        return "Lopez-Olmos 2020"
    return ""


def load_gold_for_eval(path: Path) -> pd.DataFrame:
    """读取并清洗 gold 表。"""
    df = load_gold(path)
    df = df.dropna(how="all").copy()
    df["Paper"] = df.apply(resolve_blank_gold_paper, axis=1)
    df["Catalyst"] = df.apply(correct_gold_catalyst_for_eval, axis=1)
    return df


def load_prediction(path: Path) -> pd.DataFrame:
    """读取系统输出 Excel 的 Final_Experiments sheet。"""
    df = pd.read_excel(path, sheet_name="Final_Experiments")
    for column in TARGET_COLUMNS:
        if column not in df.columns:
            df[column] = None
    return df[TARGET_COLUMNS].copy()


def filter_prediction_to_gold_papers(
    gold_df: pd.DataFrame,
    pred_df: pd.DataFrame,
) -> pd.DataFrame:
    """只保留 gold 表中存在的论文，避免外部测试论文影响 benchmark 指标。"""
    gold_paper_keys = {
        normalise_paper(value)
        for value in gold_df["Paper"]
        if normalise_paper(value)
    }
    paper_mask = pred_df["Paper"].map(normalise_paper).isin(gold_paper_keys)
    return pred_df.loc[paper_mask].copy()


def similarity(left: str, right: str) -> float:
    """计算两个字符串的相似度。"""
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if left in right or right in left:
        return 0.9
    return SequenceMatcher(None, left, right).ratio()


def catalyst_match_score(gold_value: Any, pred_value: Any) -> float:
    """计算 catalyst 近似匹配分数。"""
    gold_key = normalise_catalyst(gold_value)
    pred_key = normalise_catalyst(pred_value)
    gold_percent = re.match(r"(\d+(?:\.\d+)?)%", gold_key)
    pred_percent = re.match(r"(\d+(?:\.\d+)?)%", pred_key)
    if gold_percent and pred_percent:
        gold_number = float(gold_percent.group(1))
        pred_number = float(pred_percent.group(1))
        if abs(gold_number - pred_number) > 1e-9:
            return 0.0
    if bool(gold_percent) != bool(pred_percent):
        return 0.0
    return similarity(gold_key, pred_key)


def extract_numbers(value: Any) -> list[float]:
    """从字段值中提取数字，用于数值字段比较。"""
    text = clean_text(value)
    return [float(number) for number in re.findall(r"\d+(?:\.\d+)?", text)]


def normalise_value_text(value: Any) -> str:
    """标准化普通字段值文本。"""
    text = clean_text(value).lower()
    text = text.replace("vol. %", "%")
    text = text.replace("mpa", "mpa")
    text = text.replace("m pa", "mpa")
    text = text.replace("kpa", "kpa")
    text = text.replace("atm", "atm")
    text = text.replace("ethanol", "etoh")
    text = re.sub(r"\s+", "", text)
    return text


def values_match(field_name: str, gold_value: Any, pred_value: Any) -> bool:
    """判断单个字段是否匹配。

    空值规则：
    - gold 和 pred 都空：匹配。
    - gold 有值但 pred 空：不匹配。
    - gold 空但 pred 有值：字段层面不算匹配，但 extra 信息会在报告中体现。
    """
    gold_text = clean_text(gold_value)
    pred_text = clean_text(pred_value)
    if not gold_text and not pred_text:
        return True
    if not gold_text or not pred_text:
        return False

    numeric_fields = {
        "Loading / g",
        "Temperature / K",
        "Flow rate / mL min-1",
        "LHSV / h-1",
        "WHSV / h-1",
        "GHSV / h-1",
        "Pressure",
        "Conversion / %",
        "Selectivity / %",
    }
    if field_name in numeric_fields:
        gold_numbers = extract_numbers(gold_text)
        pred_numbers = extract_numbers(pred_text)
        if gold_numbers and pred_numbers:
            matched_count = 0
            for gold_number in gold_numbers:
                if any(abs(gold_number - pred_number) <= max(0.15, abs(gold_number) * 0.02) for pred_number in pred_numbers):
                    matched_count += 1
            return matched_count == len(gold_numbers)

    gold_norm = normalise_value_text(gold_text)
    pred_norm = normalise_value_text(pred_text)
    return gold_norm == pred_norm or gold_norm in pred_norm or pred_norm in gold_norm


def best_prediction_match(
    gold_row: pd.Series,
    pred_df: pd.DataFrame,
    used_pred_indices: set[int],
) -> tuple[int | None, float]:
    """为一行 gold 寻找最佳 prediction 行。"""
    gold_paper = normalise_paper(gold_row["Paper"])
    candidate_df = pred_df[pred_df["Paper"].map(normalise_paper) == gold_paper]
    best_index: int | None = None
    best_score = 0.0

    for pred_index, pred_row in candidate_df.iterrows():
        if pred_index in used_pred_indices:
            continue
        score = catalyst_match_score(gold_row["Catalyst"], pred_row["Catalyst"])
        if score > best_score:
            best_index = int(pred_index)
            best_score = score

    if best_score < MATCH_THRESHOLD:
        return None, best_score
    return best_index, best_score


def build_evaluation(gold_df: pd.DataFrame, pred_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """生成 matched、missing、extra 三类评估表。"""
    matched_rows: list[dict[str, Any]] = []
    missing_rows: list[dict[str, Any]] = []
    used_pred_indices: set[int] = set()

    for gold_index, gold_row in gold_df.iterrows():
        pred_index, score = best_prediction_match(gold_row, pred_df, used_pred_indices)
        if pred_index is None:
            row = {"gold_index": gold_index, "match_score": score, "status": "missing"}
            for column in TARGET_COLUMNS:
                row[f"gold_{column}"] = gold_row.get(column)
            missing_rows.append(row)
            continue

        used_pred_indices.add(pred_index)
        pred_row = pred_df.loc[pred_index]
        row = {
            "gold_index": gold_index,
            "pred_index": pred_index,
            "match_score": score,
            "status": "matched",
        }
        matched_field_count = 0
        comparable_field_count = 0
        for column in TARGET_COLUMNS:
            row[f"gold_{column}"] = gold_row.get(column)
            row[f"pred_{column}"] = pred_row.get(column)
            if column in KEY_COLUMNS:
                continue
            is_match = values_match(column, gold_row.get(column), pred_row.get(column))
            row[f"{column}_match"] = is_match
            if clean_text(gold_row.get(column)):
                comparable_field_count += 1
                matched_field_count += int(is_match)
        row["matched_field_count"] = matched_field_count
        row["gold_non_empty_field_count"] = comparable_field_count
        row["field_recall"] = matched_field_count / comparable_field_count if comparable_field_count else None
        matched_rows.append(row)

    extra_rows: list[dict[str, Any]] = []
    for pred_index, pred_row in pred_df.iterrows():
        if pred_index in used_pred_indices:
            continue
        row = {"pred_index": pred_index, "status": "extra"}
        for column in TARGET_COLUMNS:
            row[f"pred_{column}"] = pred_row.get(column)
        extra_rows.append(row)

    return pd.DataFrame(matched_rows), pd.DataFrame(missing_rows), pd.DataFrame(extra_rows)


def build_summary(
    gold_df: pd.DataFrame,
    pred_df: pd.DataFrame,
    matched_df: pd.DataFrame,
    missing_df: pd.DataFrame,
    extra_df: pd.DataFrame,
) -> pd.DataFrame:
    """生成整体评估摘要。"""
    matched_count = len(matched_df)
    gold_count = len(gold_df)
    pred_count = len(pred_df)
    row_recall = matched_count / gold_count if gold_count else 0.0
    row_precision = matched_count / pred_count if pred_count else 0.0
    complete_performance_mask = pred_df.apply(has_complete_performance, axis=1)
    complete_performance_indices = set(pred_df.index[complete_performance_mask])
    missing_performance_indices = set(pred_df.index[~complete_performance_mask])
    matched_indices = set(matched_df["pred_index"]) if "pred_index" in matched_df.columns else set()
    complete_matched_count = len(matched_indices & complete_performance_indices)
    missing_matched_count = len(matched_indices & missing_performance_indices)
    complete_pred_count = len(complete_performance_indices)
    missing_pred_count = len(missing_performance_indices)

    rows = [
        {"metric": "gold_rows", "value": gold_count},
        {"metric": "pred_rows", "value": pred_count},
        {"metric": "matched_rows", "value": matched_count},
        {"metric": "missing_rows", "value": len(missing_df)},
        {"metric": "extra_rows", "value": len(extra_df)},
        {"metric": "row_recall", "value": row_recall},
        {"metric": "row_precision", "value": row_precision},
        {"metric": "complete_performance_pred_rows", "value": complete_pred_count},
        {"metric": "complete_performance_matched_rows", "value": complete_matched_count},
        {
            "metric": "complete_performance_precision",
            "value": complete_matched_count / complete_pred_count if complete_pred_count else None,
        },
        {"metric": "missing_performance_pred_rows", "value": missing_pred_count},
        {"metric": "missing_performance_matched_rows", "value": missing_matched_count},
        {
            "metric": "missing_performance_precision",
            "value": missing_matched_count / missing_pred_count if missing_pred_count else None,
        },
    ]

    for column in VALUE_COLUMNS:
        match_column = f"{column}_match"
        if match_column not in matched_df.columns:
            continue
        gold_non_empty = matched_df[f"gold_{column}"].map(clean_text).astype(bool)
        if gold_non_empty.sum() == 0:
            value = None
        else:
            value = matched_df.loc[gold_non_empty, match_column].mean()
        rows.append({"metric": f"{column}_matched_row_accuracy", "value": value})

    return pd.DataFrame(rows)


def write_report(
    output_path: Path,
    summary_df: pd.DataFrame,
    matched_df: pd.DataFrame,
    missing_df: pd.DataFrame,
    extra_df: pd.DataFrame,
) -> None:
    """写入 Excel 评估报告。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        summary_df.to_excel(writer, sheet_name="Summary", index=False)
        matched_df.to_excel(writer, sheet_name="Matched_Rows", index=False)
        missing_df.to_excel(writer, sheet_name="Missing_Gold_Rows", index=False)
        extra_df.to_excel(writer, sheet_name="Extra_Pred_Rows", index=False)


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="Evaluate extraction output against gs.xlsx.")
    parser.add_argument("--gold", type=Path, default=Path("gs.xlsx"), help="Path to gs.xlsx.")
    parser.add_argument(
        "--pred",
        type=Path,
        default=Path("outputs/gs_only_20260707_full/exports/all_results.xlsx"),
        help="Path to prediction all_results.xlsx.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("outputs/gs_only_20260707_full/evaluation/evaluation_report.xlsx"),
        help="Output evaluation report path.",
    )
    args = parser.parse_args()

    gold_df = load_gold_for_eval(args.gold)
    pred_df = load_prediction(args.pred)
    pred_df = filter_prediction_to_gold_papers(gold_df, pred_df)
    matched_df, missing_df, extra_df = build_evaluation(gold_df, pred_df)
    summary_df = build_summary(gold_df, pred_df, matched_df, missing_df, extra_df)
    write_report(args.out, summary_df, matched_df, missing_df, extra_df)

    print(f"Gold rows: {len(gold_df)}")
    print(f"Prediction rows: {len(pred_df)}")
    print(f"Matched rows: {len(matched_df)}")
    print(f"Missing gold rows: {len(missing_df)}")
    print(f"Extra prediction rows: {len(extra_df)}")
    print(f"Report: {args.out}")


if __name__ == "__main__":
    main()
