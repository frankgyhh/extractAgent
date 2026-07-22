"""Camelot 表格解析模块。

Camelot 适合处理 PDF 中有表格结构但 pdfplumber 解析不稳定的情况。
本模块会尝试两种模式：
- lattice：适合有明显边框线的表格。
- stream：适合没有边框线、靠空白对齐的表格。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def require_camelot() -> Any:
    """导入 Camelot，并在缺失依赖时给出清晰错误。

    返回:
        已导入的 camelot 模块对象。

    抛出:
        RuntimeError: 当前 Python 环境未安装 Camelot 时抛出。
    """
    try:
        import camelot
    except ImportError as exc:
        raise RuntimeError(
            "Camelot is not installed in this Python environment. "
            "Install it with: python -m pip install 'camelot-py[base]' "
            "and install Ghostscript for lattice mode."
        ) from exc
    return camelot


def table_to_rows(table: Any) -> list[list[str]]:
    """把 Camelot table 对象转换成二维字符串列表。

    参数:
        table: Camelot 返回的 table 对象，内部包含 pandas DataFrame。

    返回:
        表格行列结构，格式为 ``list[list[str]]``。
    """
    df = table.df
    return df.fillna("").astype(str).values.tolist()


def extract_with_flavor(pdf_path: Path, flavor: str, pages: str = "all") -> list[dict[str, Any]]:
    """使用指定 Camelot 模式解析 PDF 表格。

    参数:
        pdf_path: 输入 PDF 文件路径。
        flavor: Camelot 模式，通常为 ``lattice`` 或 ``stream``。
        pages: 页码范围，Camelot 格式，例如 ``all`` 或 ``1,3-5``。

    返回:
        表格列表，每个表格包含 parser、page、accuracy、whitespace 和 rows。
    """
    camelot = require_camelot()
    tables = camelot.read_pdf(str(pdf_path), pages=pages, flavor=flavor)

    extracted: list[dict[str, Any]] = []
    for index, table in enumerate(tables, start=1):
        extracted.append(
            {
                "parser": f"camelot_{flavor}",
                "page": int(table.page),
                "table_index": index,
                "accuracy": float(table.parsing_report.get("accuracy", 0.0)),
                "whitespace": float(table.parsing_report.get("whitespace", 0.0)),
                "rows": table_to_rows(table),
            }
        )
    return extracted


def extract_camelot_tables(pdf_path: Path, pages: str = "all") -> list[dict[str, Any]]:
    """同时使用 lattice 和 stream 两种模式解析表格。

    参数:
        pdf_path: 输入 PDF 文件路径。
        pages: 页码范围，默认解析全部页面。

    返回:
        两种模式合并后的表格列表。如果某个模式失败，会记录 error 字段。
    """
    all_tables: list[dict[str, Any]] = []
    for flavor in ["lattice", "stream"]:
        try:
            all_tables.extend(extract_with_flavor(pdf_path, flavor=flavor, pages=pages))
        except Exception as exc:
            all_tables.append(
                {
                    "parser": f"camelot_{flavor}",
                    "page": None,
                    "table_index": None,
                    "accuracy": 0.0,
                    "whitespace": 0.0,
                    "rows": [],
                    "error": str(exc),
                }
            )
    return all_tables


def main() -> None:
    """命令行入口，用于单独测试 Camelot 表格解析效果。"""
    parser = argparse.ArgumentParser(description="Extract tables from PDF with Camelot.")
    parser.add_argument("--pdf", type=Path, required=True, help="Path to PDF file.")
    parser.add_argument("--pages", default="all", help="Camelot page spec, e.g. all or 1,3-5.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output JSON path. Defaults to outputs/parsed/<pdf stem>_camelot_tables.json.",
    )
    args = parser.parse_args()

    tables = extract_camelot_tables(args.pdf, pages=args.pages)
    out_path = args.out or Path("outputs/parsed") / f"{args.pdf.stem}_camelot_tables.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(tables, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"Input: {args.pdf}")
    print(f"Tables/errors: {len(tables)}")
    for table in tables:
        rows = len(table.get("rows", []))
        cols = max((len(row) for row in table.get("rows", [])), default=0)
        print(
            f"  - {table['parser']} page={table.get('page')} "
            f"rows={rows} cols={cols} accuracy={table.get('accuracy')}"
        )
        if table.get("error"):
            print(f"    error: {table['error']}")
    print(f"Output: {out_path}")


if __name__ == "__main__":
    main()
