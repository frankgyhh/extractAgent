"""读取人工整理的 gold/reference 数据表。

当前主要用于读取 gs.xlsx，并检查它是否包含项目目标字段。
后续 evaluate.py 会基于该模块做自动评估。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from schemas import TARGET_COLUMNS


def load_gold(path: Path) -> pd.DataFrame:
    """读取 gold standard 表格，只保留目标字段列。

    参数:
        path: gs.xlsx 文件路径。

    返回:
        只包含 TARGET_COLUMNS 的 DataFrame。

    抛出:
        ValueError: 如果 gs.xlsx 缺少目标字段列。
    """
    raw = pd.read_excel(path, header=1)
    raw.columns = [str(column).strip() for column in raw.columns]
    missing = [column for column in TARGET_COLUMNS if column not in raw.columns]
    if missing:
        raise ValueError(f"Gold standard is missing required columns: {missing}")

    return raw[TARGET_COLUMNS].copy()


def main() -> None:
    """命令行入口，用于检查 gs.xlsx 的字段和非空数量。"""
    parser = argparse.ArgumentParser(description="Validate the gold-standard spreadsheet.")
    parser.add_argument(
        "--gold",
        type=Path,
        default=Path("gs.xlsx"),
        help="Path to gs.xlsx. Defaults to ./gs.xlsx",
    )
    args = parser.parse_args()

    df = load_gold(args.gold)
    print(f"Loaded gold standard: {args.gold}")
    print(f"Rows: {len(df)}")
    print("Columns:")
    for column in df.columns:
        non_empty = int(df[column].notna().sum())
        print(f"  - {column}: {non_empty}/{len(df)} non-empty")


if __name__ == "__main__":
    main()
