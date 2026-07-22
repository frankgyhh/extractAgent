"""PDF 解析模块。

本模块负责把一篇 PDF 转换成后续抽取模块可以处理的 JSON 结构。
当前提取三类内容：
- 每页文本：用于文本字段抽取。
- 表格：pdfplumber 默认抽取，Camelot 默认增强抽取。
- 图片元数据：当前只记录图片位置，暂不做图像数值识别。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pdfplumber


def parse_text_pages(pdf_path: Path) -> list[dict[str, Any]]:
    """按页提取 PDF 文本。

    参数:
        pdf_path: 输入 PDF 文件路径。

    返回:
        每页一个字典，包含 ``page`` 页码和 ``text`` 页面文本。
    """
    pages: list[dict[str, Any]] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_index, page in enumerate(pdf.pages, start=1):
            text = (page.extract_text() or "").strip()
            pages.append(
                {
                    "page": page_index,
                    "text": text,
                }
            )
    return pages


def parse_tables(pdf_path: Path) -> list[dict[str, Any]]:
    """使用 pdfplumber 提取基础表格。

    参数:
        pdf_path: 输入 PDF 文件路径。

    返回:
        表格列表。每个表格包含页码、表格序号、解析器名称和二维 rows。
    """
    tables: list[dict[str, Any]] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_index, page in enumerate(pdf.pages, start=1):
            for table_index, table in enumerate(page.extract_tables(), start=1):
                if not table:
                    continue
                tables.append(
                    {
                        "page": page_index,
                        "table_index": table_index,
                        "parser": "pdfplumber",
                        "rows": table,
                    }
                )
    return tables


def parse_camelot_tables(pdf_path: Path) -> list[dict[str, Any]]:
    """调用 Camelot 表格解析模块。

    参数:
        pdf_path: 输入 PDF 文件路径。

    返回:
        Camelot lattice/stream 两种模式解析出的表格列表。
    """
    from parse_tables_camelot import extract_camelot_tables

    return extract_camelot_tables(pdf_path)


def extract_images(pdf_path: Path, output_dir: Path) -> list[dict[str, Any]]:
    """记录 PDF 中嵌入图片的元数据。

    参数:
        pdf_path: 输入 PDF 文件路径。
        output_dir: 预留的图片输出目录；当前只创建目录，不导出图片文件。

    返回:
        图片元数据列表，包括页码、图片序号和 bbox 位置信息。

    说明:
        pdfplumber 可以读到图片位置，但不稳定导出图片字节。
        当前项目重点是文本和表格，因此这里只保留位置信息。
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    images: list[dict[str, Any]] = []

    with pdfplumber.open(pdf_path) as pdf:
        for page_index, page in enumerate(pdf.pages, start=1):
            for image_index, image in enumerate(page.images, start=1):
                images.append(
                    {
                        "page": page_index,
                        "image_index": image_index,
                        "image_path": None,
                        "bbox": {
                            "x0": image.get("x0"),
                            "top": image.get("top"),
                            "x1": image.get("x1"),
                            "bottom": image.get("bottom"),
                        },
                    }
                )
    return images


def parse_pdf(pdf_path: Path, output_dir: Path, use_camelot: bool = True) -> dict[str, Any]:
    """解析单篇 PDF，生成统一 parsed document。

    参数:
        pdf_path: 输入 PDF 文件路径。
        output_dir: 解析结果相关文件的输出目录。
        use_camelot: 是否启用 Camelot 表格增强解析；正式流程默认为 True。

    返回:
        字典结构，包含 ``pdf_path``、``paper_id``、``text_pages``、
        ``tables`` 和 ``images``。
    """
    image_dir = output_dir / "images" / pdf_path.stem
    tables = parse_tables(pdf_path)
    if use_camelot:
        tables.extend(parse_camelot_tables(pdf_path))

    return {
        "pdf_path": str(pdf_path),
        "paper_id": pdf_path.stem,
        "text_pages": parse_text_pages(pdf_path),
        "tables": tables,
        "images": extract_images(pdf_path, image_dir),
    }


def main() -> None:
    """命令行入口，用于单独测试 PDF 解析模块。"""
    parser = argparse.ArgumentParser(description="Parse PDF files into JSON artifacts.")
    parser.add_argument("--pdf", type=Path, required=True, help="Path to a PDF file.")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("outputs/parsed"),
        help="Directory for parsed JSON and extracted images.",
    )
    parser.add_argument(
        "--no-camelot",
        action="store_true",
        help="Disable Camelot lattice/stream table extraction.",
    )
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    parsed = parse_pdf(args.pdf, args.out, use_camelot=not args.no_camelot)
    out_path = args.out / f"{args.pdf.stem}.json"
    out_path.write_text(json.dumps(parsed, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"Parsed PDF: {args.pdf}")
    print(f"Pages: {len(parsed['text_pages'])}")
    print(f"Tables: {len(parsed['tables'])}")
    print(f"Images: {len(parsed['images'])}")
    print(f"Output: {out_path}")


if __name__ == "__main__":
    main()
