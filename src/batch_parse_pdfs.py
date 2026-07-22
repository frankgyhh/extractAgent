"""批量 PDF 解析诊断脚本。

该脚本主要用于开发阶段快速检查多篇 PDF 的解析情况：
页数、表格数、图片数、表格字段证据数量。
它不是正式 pipeline，正式运行应使用 run_pipeline.py。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from extract_tables import extract_table_evidence
from parse_pdf import parse_pdf


def main() -> None:
    """命令行入口，用于批量解析 PDF 并报告表格覆盖情况。"""
    parser = argparse.ArgumentParser(description="Batch parse PDFs for development diagnostics.")
    parser.add_argument("--input-dir", type=Path, default=Path("."), help="Directory containing PDFs.")
    parser.add_argument("--out", type=Path, default=Path("outputs/parsed_batch"), help="Output directory.")
    parser.add_argument(
        "--no-camelot",
        action="store_true",
        help="Disable Camelot table extraction for diagnostics.",
    )
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    pdf_paths = sorted(args.input_dir.glob("*.pdf"))

    print(f"PDFs: {len(pdf_paths)}")
    for pdf_path in pdf_paths:
        try:
            parsed = parse_pdf(pdf_path, args.out, use_camelot=not args.no_camelot)
            out_path = args.out / f"{pdf_path.stem}.json"
            out_path.write_text(json.dumps(parsed, indent=2, ensure_ascii=False), encoding="utf-8")
            table_evidence = extract_table_evidence(parsed)
            print(
                f"{pdf_path.name}: pages={len(parsed['text_pages'])} "
                f"tables={len(parsed['tables'])} images={len(parsed['images'])} "
                f"table_evidence={len(table_evidence)}"
            )
        except Exception as exc:
            print(f"{pdf_path.name}: ERROR {exc}")


if __name__ == "__main__":
    main()
