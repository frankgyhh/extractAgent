"""文本候选窗口构建模块。

本模块把 PDF 每页文本切成较短的重叠窗口，并用关键词规则给出弱标签。
这些候选窗口会被后续文本抽取或 SciBERT semantic similarity filtering 使用。
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


RELEVANT_KEYWORDS = [
    "catalytic test",
    "catalytic activity",
    "conversion",
    "selectivity",
    "yield",
    "reactor",
    "reaction",
    "ghsv",
    "whsv",
    "lhsv",
    "flow rate",
    "pressure",
    "ethanol conversion",
    "butanol selectivity",
    "temperature range",
]

IRRELEVANT_KEYWORDS = [
    "bet",
    "xrd",
    "sem",
    "tem",
    "tga",
    "ftir",
    "raman",
    "surface area",
    "pore volume",
    "crystallite",
    "diffraction",
    "spectrum",
]


@dataclass(slots=True)
class CandidateWindow:
    """一个候选文本窗口。

    参数:
        candidate_id: 候选窗口唯一 ID。
        paper_id: 文章标识。
        page: 候选窗口所在页码。
        text: 候选窗口文本内容。
        weak_label: 关键词规则给出的弱标签，例如 relevant / ambiguous / irrelevant。
        relevant_keyword_hits: 命中的相关关键词。
        irrelevant_keyword_hits: 命中的无关关键词。
    """

    candidate_id: str
    paper_id: str
    page: int
    text: str
    weak_label: str
    relevant_keyword_hits: list[str]
    irrelevant_keyword_hits: list[str]


def clean_text(text: str) -> str:
    """清洗 PDF 文本中的常见格式问题。

    参数:
        text: 原始 PDF 文本。

    返回:
        替换特殊连字符、去除多余空白后的文本。
    """
    text = text.replace("\u2212", "-")
    text = text.replace("\u2013", "-")
    text = text.replace("\u2014", "-")
    text = text.replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def split_sentences(text: str) -> list[str]:
    """把文本粗略切分成句子。

    参数:
        text: 页面文本或较长文本段。

    返回:
        句子列表。这里不依赖 NLP 分句器，只用标点做近似切分。
    """
    text = clean_text(text)
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+", text)
    return [part.strip() for part in parts if len(part.strip()) >= 20]


def make_windows(sentences: list[str], window_size: int = 3) -> list[str]:
    """生成重叠句子窗口。

    参数:
        sentences: 已切分的句子列表。
        window_size: 每个窗口包含的句子数，默认 3。

    返回:
        重叠文本窗口列表，用于保留局部上下文。
    """
    if not sentences:
        return []
    if len(sentences) <= window_size:
        return [" ".join(sentences)]

    windows: list[str] = []
    for start in range(0, len(sentences) - window_size + 1):
        windows.append(" ".join(sentences[start : start + window_size]))
    return windows


def keyword_hits(text: str, keywords: list[str]) -> list[str]:
    """查找文本中命中的关键词。

    参数:
        text: 待检查文本。
        keywords: 关键词列表。

    返回:
        出现在文本中的关键词列表，不区分大小写。
    """
    lower = text.lower()
    return [keyword for keyword in keywords if keyword in lower]


def weak_label_window(text: str) -> tuple[str, list[str], list[str]]:
    """根据关键词规则给候选窗口打弱标签。

    参数:
        text: 候选窗口文本。

    返回:
        三元组 ``(label, relevant_hits, irrelevant_hits)``。
        label 表示 relevant / irrelevant / ambiguous / unknown。
    """
    relevant_hits = keyword_hits(text, RELEVANT_KEYWORDS)
    irrelevant_hits = keyword_hits(text, IRRELEVANT_KEYWORDS)

    if relevant_hits and not irrelevant_hits:
        label = "relevant"
    elif irrelevant_hits and not relevant_hits:
        label = "irrelevant"
    elif relevant_hits and irrelevant_hits:
        label = "ambiguous"
    else:
        label = "unknown"
    return label, relevant_hits, irrelevant_hits


def build_candidates(doc: dict[str, Any], window_size: int = 3) -> list[CandidateWindow]:
    """从 parsed document 中构建所有候选文本窗口。

    参数:
        doc: parse_pdf.py 生成的 parsed document。
        window_size: 每个候选窗口包含的句子数。

    返回:
        CandidateWindow 列表。
    """
    paper_id = doc["paper_id"]
    candidate_list: list[CandidateWindow] = []

    for page in doc["text_pages"]:
        page_number = page["page"]
        sentences = split_sentences(page.get("text", ""))
        windows = make_windows(sentences, window_size=window_size)

        for index, window in enumerate(windows, start=1):
            label, relevant_hits, irrelevant_hits = weak_label_window(window)
            candidate_list.append(
                CandidateWindow(
                    candidate_id=f"{paper_id}_p{page_number}_w{index}",
                    paper_id=paper_id,
                    page=page_number,
                    text=window,
                    weak_label=label,
                    relevant_keyword_hits=relevant_hits,
                    irrelevant_keyword_hits=irrelevant_hits,
                )
            )

    return candidate_list


def main() -> None:
    """命令行入口，用于单独生成和检查候选文本窗口。"""
    parser = argparse.ArgumentParser(description="Build candidate text windows for filtering.")
    parser.add_argument("--parsed", type=Path, required=True, help="Parsed PDF JSON file.")
    parser.add_argument("--window-size", type=int, default=3, help="Number of sentences per window.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output JSON path. Defaults to <parsed stem>_candidates.json.",
    )
    args = parser.parse_args()

    doc = json.loads(args.parsed.read_text(encoding="utf-8"))
    candidate_list = build_candidates(doc, window_size=args.window_size)
    out_path = args.out or args.parsed.with_name(f"{args.parsed.stem}_candidates.json")
    out_path.write_text(
        json.dumps([asdict(candidate) for candidate in candidate_list], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    counts: dict[str, int] = {}
    for candidate in candidate_list:
        counts[candidate.weak_label] = counts.get(candidate.weak_label, 0) + 1

    print(f"Input: {args.parsed}")
    print(f"Candidate windows: {len(candidate_list)}")
    for label in ["relevant", "irrelevant", "ambiguous", "unknown"]:
        print(f"  - {label}: {counts.get(label, 0)}")
    print(f"Output: {out_path}")


if __name__ == "__main__":
    main()
