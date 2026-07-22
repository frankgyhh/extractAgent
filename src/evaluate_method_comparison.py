"""Compare baseline and SciBERT extraction outputs against the same gold table.

This script is only for benchmark runs with manually curated gold data such as
``gs.xlsx``.  It does not run the PDF extraction pipeline or change its output.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from evaluate_against_gs import (
    build_evaluation,
    build_summary,
    filter_prediction_to_gold_papers,
    load_gold_for_eval,
    load_prediction,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def evaluate_method(gold_df: pd.DataFrame, prediction_path: Path) -> dict[str, pd.DataFrame]:
    """Evaluate one method and return its complete report tables."""
    pred_df = load_prediction(prediction_path)
    pred_df = filter_prediction_to_gold_papers(gold_df, pred_df)
    matched_df, missing_df, extra_df = build_evaluation(gold_df, pred_df)
    summary_df = build_summary(gold_df, pred_df, matched_df, missing_df, extra_df)
    return {
        "summary": summary_df,
        "matched": matched_df,
        "missing": missing_df,
        "extra": extra_df,
    }


DISPLAY_METRICS = [
    ("row_recall", "Row Recall"),
    ("row_precision", "Row Precision"),
    ("gold_rows", "Gold Rows"),
    ("pred_rows", "Predicted Rows"),
    ("matched_rows", "Matched Rows"),
]

FIELD_METRICS = [
    ("Loading / g_matched_row_accuracy", "Loading / g Accuracy"),
    ("Temperature / K_matched_row_accuracy", "Temperature / K Accuracy"),
    ("Gas Mix_matched_row_accuracy", "Gas Mix Accuracy"),
    ("Flow rate / mL min-1_matched_row_accuracy", "Flow Rate Accuracy"),
    ("LHSV / h-1_matched_row_accuracy", "LHSV Accuracy"),
    ("WHSV / h-1_matched_row_accuracy", "WHSV Accuracy"),
    ("GHSV / h-1_matched_row_accuracy", "GHSV Accuracy"),
    ("Pressure_matched_row_accuracy", "Pressure Accuracy"),
    ("Conversion / %_matched_row_accuracy", "Conversion Accuracy"),
    ("Selectivity / %_matched_row_accuracy", "Selectivity Accuracy"),
]


def build_comparison_summary(reports: dict[str, dict[str, pd.DataFrame]]) -> pd.DataFrame:
    """把核心指标整理成适合直接比较的宽表。"""
    summary_maps = {
        method_name: report["summary"].set_index("metric")["value"].to_dict()
        for method_name, report in reports.items()
    }
    rows: list[dict[str, object]] = []
    for metric_name, display_name in DISPLAY_METRICS:
        rows.append(
            {
                "Metric": display_name,
                "Baseline": summary_maps.get("baseline", {}).get(metric_name),
                "SciBERT": summary_maps.get("scibert", {}).get(metric_name),
            }
        )
    return pd.DataFrame(rows)


def build_field_accuracy(reports: dict[str, dict[str, pd.DataFrame]]) -> pd.DataFrame:
    """整理目标字段准确率，供第二个工作表集中展示。"""
    summary_maps = {
        method_name: report["summary"].set_index("metric")["value"].to_dict()
        for method_name, report in reports.items()
    }
    return pd.DataFrame(
        [
            {
                "Field": display_name,
                "Baseline": summary_maps.get("baseline", {}).get(metric_name),
                "SciBERT": summary_maps.get("scibert", {}).get(metric_name),
            }
            for metric_name, display_name in FIELD_METRICS
        ]
    )


def style_comparison_sheet(writer: pd.ExcelWriter, comparison_df: pd.DataFrame) -> None:
    """设置摘要页标题、百分比格式和便于 meeting 展示的样式。"""
    sheet = writer.book["Method_Comparison"]
    header_fill = PatternFill("solid", fgColor="D9EAF7")
    key_fill = PatternFill("solid", fgColor="E2F0D9")
    border = Border(bottom=Side(style="thin", color="A6A6A6"))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
        cell.border = border

    percentage_labels = {
        label for metric, label in DISPLAY_METRICS
        if "recall" in metric or "precision" in metric or "accuracy" in metric
    }
    for row_number, display_name in enumerate(comparison_df["Metric"], start=2):
        sheet.cell(row=row_number, column=1).font = Font(bold=row_number in {2, 3})
        if row_number in {2, 3}:
            for column in range(1, 4):
                sheet.cell(row=row_number, column=column).fill = key_fill
        for column in (2, 3):
            cell = sheet.cell(row=row_number, column=column)
            cell.alignment = Alignment(horizontal="center")
            cell.number_format = "0.0%" if display_name in percentage_labels else "0"

    sheet.column_dimensions["A"].width = 36
    sheet.column_dimensions["B"].width = 16
    sheet.column_dimensions["C"].width = 16
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = f"A1:C{len(comparison_df) + 1}"


def style_field_accuracy_sheet(writer: pd.ExcelWriter, field_df: pd.DataFrame) -> None:
    """设置字段准确率工作表的百分比格式。"""
    sheet = writer.book["Field_Accuracy"]
    header_fill = PatternFill("solid", fgColor="D9EAF7")
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")
    for row_number in range(2, len(field_df) + 2):
        for column in (2, 3):
            sheet.cell(row=row_number, column=column).number_format = "0.0%"
            sheet.cell(row=row_number, column=column).alignment = Alignment(horizontal="center")
    sheet.column_dimensions["A"].width = 32
    sheet.column_dimensions["B"].width = 16
    sheet.column_dimensions["C"].width = 16
    sheet.freeze_panes = "B2"


def write_error_sheet(
    writer: pd.ExcelWriter,
    sheet_name: str,
    report: dict[str, pd.DataFrame],
) -> None:
    """把 missing 和 extra 错误合并到一个方法专属工作表。"""
    missing_df = report["missing"]
    extra_df = report["extra"]
    missing_df.to_excel(writer, sheet_name=sheet_name, index=False, startrow=2)
    extra_start = len(missing_df) + 6
    extra_df.to_excel(writer, sheet_name=sheet_name, index=False, startrow=extra_start)

    sheet = writer.book[sheet_name]
    sheet["A1"] = "Missing Gold Rows"
    sheet["A1"].font = Font(size=13, bold=True, color="C00000")
    sheet.cell(row=extra_start, column=1, value="Extra Predicted Rows")
    sheet.cell(row=extra_start, column=1).font = Font(size=13, bold=True, color="C00000")
    sheet.freeze_panes = "A4"


def write_comparison_report(output_path: Path, reports: dict[str, dict[str, pd.DataFrame]]) -> None:
    """Write a single workbook containing comparable baseline and SciBERT reports."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    comparison_df = build_comparison_summary(reports)
    field_df = build_field_accuracy(reports)
    try:
        with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
            comparison_df.to_excel(writer, sheet_name="Method_Comparison", index=False)
            field_df.to_excel(writer, sheet_name="Field_Accuracy", index=False)
            write_error_sheet(writer, "Baseline_Errors", reports["baseline"])
            write_error_sheet(writer, "SciBERT_Errors", reports["scibert"])
            style_comparison_sheet(writer, comparison_df)
            style_field_accuracy_sheet(writer, field_df)
    except PermissionError as exc:
        raise PermissionError(
            f"无法更新 {output_path}。请先关闭 Excel 中已经打开的评估文件，然后重新运行。"
        ) from exc


def main() -> None:
    """Read two pipeline outputs and write their evaluation comparison."""
    parser = argparse.ArgumentParser(description="Compare baseline and SciBERT outputs against gs.xlsx.")
    parser.add_argument(
        "--gold",
        type=Path,
        default=PROJECT_ROOT / "gs.xlsx",
        help="Manually curated reference workbook.",
    )
    parser.add_argument(
        "--baseline-pred",
        type=Path,
        default=PROJECT_ROOT / "outputs/current/baseline/exports/all_results_baseline.xlsx",
        help="Baseline combined-results workbook path.",
    )
    parser.add_argument(
        "--scibert-pred",
        type=Path,
        default=PROJECT_ROOT / "outputs/current/scibert/exports/all_results_scibert.xlsx",
        help="SciBERT combined-results workbook path.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=PROJECT_ROOT / "outputs/current/evaluation/method_comparison.xlsx",
        help="Comparison workbook path.",
    )
    args = parser.parse_args()

    gold_df = load_gold_for_eval(args.gold)
    reports = {
        "baseline": evaluate_method(gold_df, args.baseline_pred),
        "scibert": evaluate_method(gold_df, args.scibert_pred),
    }
    write_comparison_report(args.out, reports)

    for method_name, report in reports.items():
        summary = report["summary"].set_index("metric")["value"]
        print(
            f"{method_name}: recall={summary.get('row_recall', 0):.1%}, "
            f"precision={summary.get('row_precision', 0):.1%}"
        )
    print(f"Comparison report: {args.out}")


if __name__ == "__main__":
    main()
