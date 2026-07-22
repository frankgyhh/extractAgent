"""表格字段抽取与表格融合模块。

本模块接收 parse_pdf.py 中提取出的表格，包括 pdfplumber 和 Camelot 结果。
它会先对表格进行质量评分和去重，再从保留下来的表格中抽取 FieldEvidence。
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from models import FieldEvidence
from schemas import TARGET_COLUMNS


COLUMN_ALIASES: dict[str, list[str]] = {
    "Catalyst": ["catalyst", "sample", "material"],
    "Loading / g": [
        "loading",
        "charge",
        "catalyst amount",
        "catalyst weight",
        "catalyst mass",
        "mass of catalyst",
        "wcat",
        "w cat",
        "mass",
    ],
    "Temperature / K": ["temperature", "temp", "t / k", "t/k", "temperature / k"],
    "Gas Mix": ["gas mix", "feed", "feedstock", "reactant", "gas composition"],
    "Flow rate / mL min-1": ["flow rate", "ml min", "ml/min", "sccm"],
    "LHSV / h-1": ["lhsv"],
    "WHSV / h-1": ["whsv"],
    "GHSV / h-1": ["ghsv"],
    "Pressure": ["pressure", "bar", "mpa", "kpa", "atm"],
    "Conversion / %": ["conversion", "conv", "xetoh", "x etoh", "x_ethanol"],
    "Selectivity / %": [
        "selectivity",
        "sel",
        "butoh",
        "sbuoh",
        "s buoh",
        "s_butanol",
        "butanol",
        "buoh",
        "1 butanol",
        "n butanol",
    ],
}

HEADER_UNITS: dict[str, list[tuple[str, str]]] = {
    "Loading / g": [("mg", "mg"), ("g", "g")],
    "Temperature / K": [("k", "K"), ("c", "C")],
    "Flow rate / mL min-1": [("ml min", "mL min-1"), ("ml/min", "mL min-1"), ("sccm", "sccm")],
    "LHSV / h-1": [("h 1", "h-1"), ("h-1", "h-1")],
    "WHSV / h-1": [("h 1", "h-1"), ("h-1", "h-1")],
    "GHSV / h-1": [("h 1", "h-1"), ("h-1", "h-1")],
    "Pressure": [("mpa", "MPa"), ("kpa", "kPa"), ("bar", "bar"), ("atm", "atm")],
    "Conversion / %": [("percent", "%")],
    "Selectivity / %": [("percent", "%")],
}


@dataclass
class TableCandidate:
    """带有融合元数据的表格候选。

    参数:
        table: 原始表格字典，包含 parser、page、rows 等信息。
        header_index: 被识别为表头的行号。
        column_mapping: 列号到目标字段名的映射。
        data_rows: 清洗后的有效数据行。
        score: 表格质量分数，用于选择最佳表格。
        confidence: 由 score 推导出的字段证据置信度。
    """

    table: dict[str, Any]
    header_index: int
    column_mapping: dict[int, str]
    data_rows: list[list[str]]
    score: float
    confidence: float
    table_role: str


def clean_cell(value: Any) -> str:
    """清洗表格单元格文本。

    参数:
        value: 原始单元格值，可能是 None、数字或字符串。

    返回:
        去除换行、特殊连字符和多余空白后的字符串。
    """
    if value is None:
        return ""
    text = str(value)
    text = text.replace("\n", " ")
    text = text.replace("\u2212", "-")
    text = text.replace("\u2013", "-")
    text = text.replace("\u2014", "-")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def normalise_header(text: str) -> str:
    """标准化表头文本，便于 alias 匹配。

    参数:
        text: 原始表头单元格文本。

    返回:
        小写、去标点、空白统一后的表头字符串。
    """
    text = clean_cell(text).lower()
    text = text.replace("%", " percent ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def map_header_to_field(header: str) -> str | None:
    """把表头映射到目标字段名。

    参数:
        header: 原始表头文本。

    返回:
        匹配到的目标字段名；如果没有匹配则返回 None。
    """
    normalised = normalise_header(header)
    if not normalised:
        return None
    non_target_selectivity_products = {
        "acetaldehyde",
        "ethylene",
        "diethyl",
        "ether",
        "ethyl",
        "acetate",
        "hexanol",
        "hexane",
        "others",
    }
    child_tokens = set(normalised.split())
    non_target_short_tokens = {"ac", "dee", "mek", "hex", "others"}
    if "selectivity" in normalised and any(product in normalised for product in non_target_selectivity_products):
        return None
    if "selectivity" in normalised and child_tokens & non_target_short_tokens:
        return None
    target_selectivity_products = {"butoh", "buoh", "butanol", "1 butanol", "n butanol", "sbuoh", "sbutoh"}
    if normalised in target_selectivity_products or child_tokens & target_selectivity_products:
        return "Selectivity / %"
    if "selectivity" in normalised:
        if any(product in normalised for product in target_selectivity_products):
            return "Selectivity / %"
        return None

    for field_name, aliases in COLUMN_ALIASES.items():
        if field_name == "Selectivity / %":
            continue
        for alias in aliases:
            alias_norm = normalise_header(alias)
            if alias_norm and alias_norm in normalised:
                return field_name
    return None


def classify_table_role(table: dict[str, Any], rows: list[list[Any]], page_text: str = "") -> str:
    """Classify what a table is mainly about before extracting final fields."""
    row_text = " ".join(clean_cell(cell) for row in rows[:8] for cell in row if clean_cell(cell))
    context = normalise_header(row_text)

    literature_keywords = [
        "selected catalysts",
        "literature",
        "refs",
        "reference",
        "comparison",
        "reported in literature",
        "variable reaction conditions",
    ]
    characterization_keywords = [
        "bet",
        "surface area",
        "pore volume",
        "xrd",
        "tpd",
        "tpr",
        "icp",
        "edx",
        "sem",
        "tem",
        "properties of catalysts",
        "catalyst properties",
        "acid sites",
        "basic sites",
    ]
    thermodynamics_keywords = [
        "gibbs",
        "reaction gibbs energy",
        "thermodynamic",
        "enthalpy",
        "calculation",
    ]
    performance_keywords = [
        "conversion",
        "selectivity",
        "product distribution",
        "catalytic performance",
        "catalytic tests",
        "ethanol coupling",
        "ethanol conversion",
        "butanol selectivity",
        "reaction conditions",
    ]

    if any(keyword in context for keyword in literature_keywords):
        return "literature_comparison"
    if any(keyword in context for keyword in characterization_keywords):
        return "characterization"
    if any(keyword in context for keyword in thermodynamics_keywords):
        return "thermodynamics"
    if any(keyword in context for keyword in performance_keywords):
        return "performance"
    return "unknown"


def has_strong_literature_signal(rows: list[list[Any]]) -> bool:
    """Detect tables that compare prior literature rather than report this paper's experiments."""
    header_text = normalise_header(" ".join(clean_cell(cell) for row in rows[:4] for cell in row if clean_cell(cell)))
    literature_tokens = {
        "ref",
        "refs",
        "reference",
        "references",
        "literature",
        "comparison",
    }
    tokens = set(header_text.split())
    return bool(tokens & literature_tokens) or "reported in literature" in header_text


def combined_column_header(rows: list[list[Any]], header_index: int, column_index: int) -> str:
    """合并同一列附近的多行表头。

    参数:
        rows: 表格二维行列结构。
        header_index: 当前认为是表头结束的行号。
        column_index: 要合并的列号。

    返回:
        同一列上方几行非空文本合并后的表头字符串。
    """
    start_index = max(0, header_index - 4)
    header_parts: list[str] = []
    for row in rows[start_index : header_index + 1]:
        if column_index >= len(row):
            continue
        cell = clean_cell(row[column_index])
        if cell and cell not in header_parts:
            header_parts.append(cell)
        if normalise_header(cell) in {"buoh", "butoh", "butanol", "1 butanol", "n butanol", "sbuoh"}:
            for parent_row in rows[start_index : header_index + 1]:
                for left_index in range(column_index, -1, -1):
                    parent_cell = clean_cell(parent_row[left_index]) if left_index < len(parent_row) else ""
                    if parent_cell and "selectivity" in normalise_header(parent_cell):
                        if parent_cell not in header_parts:
                            header_parts.append(parent_cell)
                        break
    return " ".join(header_parts)


def infer_unit_from_header(header: str, field_name: str) -> str | None:
    """从表头中推断字段单位。

    参数:
        header: 原始表头文本。
        field_name: 已映射到的目标字段名。

    返回:
        单位字符串，例如 ``MPa``、``K``、``h-1``；无法判断时返回 None。
    """
    normalised = normalise_header(header)
    for token, unit in HEADER_UNITS.get(field_name, []):
        if token in normalised:
            return unit
    return None


def value_has_unit(value: str) -> bool:
    """判断单元格值是否已经包含单位。

    参数:
        value: 单元格字符串。

    返回:
        如果包含字母或百分号，则认为已经有单位。
    """
    return bool(re.search(r"[A-Za-z%]", value))


def normalise_table_value(value: str, field_name: str, header: str) -> str:
    """标准化表格单元格值，并根据表头补单位。

    参数:
        value: 单元格原始值。
        field_name: 目标字段名。
        header: 对应列的表头文本。

    返回:
        补充单位或转换后的字段值。例如 Celsius 会转成 Kelvin。
    """
    unit = infer_unit_from_header(header, field_name)
    if field_name == "Gas Mix":
        gas_text = value.lower()
        if "water" in gas_text or "aqueous" in gas_text:
            return ""
        if not re.search(r"ethanol|methanol|butanol|alcohol|n2|nitrogen|ar|argon|h2|helium|feed", gas_text):
            return ""
    if not value or not unit or value_has_unit(value):
        return value
    if value.strip() in {"-", "–"}:
        return value
    if not re.search(r"\d", value):
        return value
    if field_name == "Temperature / K" and unit == "C":
        numbers = [float(number) for number in re.findall(r"\d+(?:\.\d+)?", value)]
        if len(numbers) >= 2:
            converted = [round(number + 273.15) for number in numbers]
            return f"{min(converted)}-{max(converted)}"
        if len(numbers) == 1:
            return str(round(numbers[0] + 273.15))
    return f"{value} {unit}"


def extract_table_context_fields(
    rows: list[list[Any]],
    header_index: int,
    page_text: str = "",
) -> dict[str, str]:
    """从表格标题和表头区域抽取整张表共享的反应条件。

    参数:
        rows: 表格二维行列结构。
        header_index: 表头结束行号。

    返回:
        字段名到字段值的映射。只抽取条件字段，不抽取 catalyst/performance。
    """
    header_text = " ".join(
        clean_cell(cell)
        for row in rows[: header_index + 1]
        for cell in row
        if clean_cell(cell)
    )
    # PDF table extractors often place shared reaction conditions in a footnote
    # after the data rows. Scan the full table, but only after the table has
    # already been classified as performance-related by its headers/content.
    context_text = " ".join(
        clean_cell(cell)
        for row in rows
        for cell in row
        if clean_cell(cell)
    )
    if not re.search(r"reaction|condition|tested|operated|conversion|selectivity", context_text, flags=re.IGNORECASE):
        return {}

    fields: dict[str, str] = {}
    temperature_match = re.search(r"(?:T\s*=|temperature\s*(?:=|:|of)?\s*)(\d+(?:\.\d+)?)\s*K\b", context_text, flags=re.IGNORECASE)
    if temperature_match:
        fields["Temperature / K"] = temperature_match.group(1)

    pressure_match = re.search(r"(\d+(?:\.\d+)?\s*(?:kPa|MPa|bar|atm))", context_text, flags=re.IGNORECASE)
    if pressure_match:
        fields["Pressure"] = pressure_match.group(1)

    gas_match = re.search(
        r"(\d+(?:\.\d+)?\s*(?:vol\.\s*)?%\s*(?:ethanol|methanol|butanol|alcohol)\s*/\s*[A-Za-z0-9]+)",
        context_text,
        flags=re.IGNORECASE,
    )
    if gas_match:
        fields["Gas Mix"] = gas_match.group(1)

    # Feed/carrier wording is frequently placed in the paragraph beside a table
    # rather than in the table cells. Restrict this page-level fallback to gas
    # composition only; other condition fields remain table-local.
    gas_context = f"{context_text} {page_text}"
    if "Gas Mix" not in fields and re.search(r"ethanol", gas_context, flags=re.IGNORECASE):
        carrier_match = re.search(
            r"\b(N2|nitrogen|Ar|argon)\b[^.]{0,60}\bcarrier\s+gas\b",
            gas_context,
            flags=re.IGNORECASE,
        )
        if carrier_match:
            carrier = carrier_match.group(1)
            fields["Gas Mix"] = "ethanol/N2" if carrier.lower() in {"n2", "nitrogen"} else "ethanol/Ar"

    loading_match = re.search(
        r"(?:catalyst\s*(?:amount|mass|weight|charge)?|(?:amount|mass|weight)\s+of\s+(?:the\s+)?catalyst)\s*"
        r"(?::|=|of|was|were|is)?\s*(\d+(?:\.\d+)?)\s*g\b",
        context_text,
        flags=re.IGNORECASE,
    )
    if loading_match:
        fields["Loading / g"] = loading_match.group(1)

    for label, field_name in [
        ("LHSV", "LHSV / h-1"),
        ("WHSV", "WHSV / h-1"),
        ("GHSV", "GHSV / h-1"),
    ]:
        velocity_match = re.search(
            rf"{label}\s*(?:=|of)?\s*(\d+(?:\.\d+)?)\s*h\s*-?1",
            context_text,
            flags=re.IGNORECASE,
        )
        if velocity_match:
            fields[field_name] = velocity_match.group(1)

    return fields


def find_header_row(rows: list[list[Any]]) -> tuple[int, dict[int, str]] | None:
    """寻找最可能的表头行。

    参数:
        rows: 表格二维行列结构。

    返回:
        ``(header_index, column_mapping)``；如果找不到足够目标字段则返回 None。
    """
    best: tuple[int, dict[int, str]] | None = None
    best_count = 0

    for row_index, row in enumerate(rows[:8]):
        cleaned_row = [clean_cell(cell) for cell in row]
        numeric_cell_count = sum(1 for cell in cleaned_row if re.search(r"\d+(?:\.\d+)?", cell))
        if numeric_cell_count >= 2 and not any(
            re.search(r"\b(sample|catalyst|material|conversion|conv|selectivity|temperature|pressure)\b", cell, flags=re.IGNORECASE)
            for cell in cleaned_row
        ):
            continue
        mapping: dict[int, str] = {}
        for column_index, cell in enumerate(row):
            header = combined_column_header(rows, row_index, column_index)
            field_name = map_header_to_field(header)
            if field_name:
                mapping[column_index] = field_name
        if len(mapping) > best_count:
            best = (row_index, mapping)
            best_count = len(mapping)

    if best_count < 2:
        return None
    return best


def is_likely_prose_table(rows: list[list[Any]]) -> bool:
    """判断表格是否像正文段落误识别结果。

    参数:
        rows: 表格二维行列结构。

    返回:
        如果大量单元格很长、平均词数过高，则返回 True。
    """
    cells = [clean_cell(cell) for row in rows for cell in row if clean_cell(cell)]
    if not cells:
        return True

    long_cells = [cell for cell in cells if len(cell.split()) >= 10]
    avg_words = sum(len(cell.split()) for cell in cells) / len(cells)
    return (len(long_cells) / len(cells)) > 0.35 or avg_words > 8


def has_numeric_data(row: list[str]) -> bool:
    """判断数据行是否包含数字。

    参数:
        row: 清洗后的表格行。

    返回:
        如果任一单元格包含数字，则返回 True。
    """
    return any(re.search(r"\d+(?:\.\d+)?", cell) for cell in row)


def looks_like_table_catalyst(value: str) -> bool:
    """Conservative catalyst check for filtering Camelot prose false positives."""
    value = clean_cell(value)
    if not value or len(value) > 60:
        return False
    if len(value.split()) > 4:
        return False
    if re.search(r"\b(received|revised|accepted|published|figure|process|reaction|several)\b", value, flags=re.IGNORECASE):
        return False
    return bool(re.search(r"[A-Z][a-z]?", value) and ("/" in value or "-" in value or "%" in value or re.search(r"\d", value)))


def has_plausible_performance_row(data_rows: list[list[str]], mapping: dict[int, str]) -> bool:
    """Check whether a mapped table has at least one row-shaped performance record."""
    catalyst_columns = [index for index, field in mapping.items() if field == "Catalyst"]
    performance_columns = [
        index for index, field in mapping.items() if field in {"Conversion / %", "Selectivity / %"}
    ]
    if not catalyst_columns or not performance_columns:
        return False
    for row in data_rows:
        has_catalyst = any(index < len(row) and looks_like_table_catalyst(row[index]) for index in catalyst_columns)
        has_performance = any(index < len(row) and re.fullmatch(r"\s*\d+(?:\.\d+)?\s*%?\s*", row[index]) for index in performance_columns)
        if has_catalyst and has_performance:
            return True
    return False


def extract_group_catalyst(row: list[str]) -> str | None:
    """Extract catalyst labels used as group headers inside a table."""
    non_empty = [clean_cell(cell) for cell in row if clean_cell(cell)]
    if len(non_empty) != 1:
        return None
    text = non_empty[0]
    match = re.search(r"\b([A-Z][a-z]?)_?(\d+(?:\.\d+)?)\s*,?\s*%", text)
    if match:
        metal = match.group(1)
        amount = float(match.group(2))
        return f"{amount:g}% {metal}"
    if looks_like_table_catalyst(text) and not re.search(r"\d+(?:\.\d+)?\s*$", text):
        return text
    return None


def initial_group_catalyst(rows: list[list[Any]], header_index: int) -> str | None:
    """Find a catalyst group label placed immediately above a repeated table header."""
    start_index = max(0, header_index - 4)
    for row in reversed(rows[start_index : header_index + 1]):
        cleaned_row = [clean_cell(cell) for cell in row]
        group_catalyst = extract_group_catalyst(cleaned_row)
        if group_catalyst:
            return group_catalyst
    return None


def is_likely_footnote_or_caption(row: list[str]) -> bool:
    """判断一行是否像脚注、caption 或说明文字。

    参数:
        row: 清洗后的表格行。

    返回:
        如果该行不应作为实验数据行，则返回 True。
    """
    joined = " ".join(row).strip()
    if not joined:
        return True
    lower = joined.lower()
    if lower.startswith(("table ", "figure ", "fig. ")):
        return True
    if len(joined.split()) >= 18:
        return True
    if any(token in lower for token in ["reference", "included.", "denoted as", "copyright"]):
        return True
    return False


def is_useful_table_mapping(mapping: dict[int, str]) -> bool:
    """判断表头映射是否足够有用。

    参数:
        mapping: 列号到目标字段名的映射。

    返回:
        如果同时包含实验条件/身份字段和性能/测量字段，则返回 True。
    """
    fields = set(mapping.values())
    identity_or_condition = {
        "Catalyst",
        "Temperature / K",
        "Gas Mix",
        "Flow rate / mL min-1",
        "LHSV / h-1",
        "WHSV / h-1",
        "GHSV / h-1",
        "Pressure",
    }
    measured = {"Conversion / %", "Selectivity / %", "Loading / g"}
    return bool(fields & identity_or_condition) and bool(fields & measured)


def parser_quality_bonus(table: dict[str, Any]) -> float:
    """根据解析器来源和 Camelot 指标给表格加权。

    参数:
        table: 原始表格字典。

    返回:
        质量加分。Camelot accuracy 高、whitespace 低会得到更高加分。
    """
    parser_name = str(table.get("parser", "unknown"))
    if parser_name == "camelot_lattice":
        bonus = 0.4
    elif parser_name == "camelot_stream":
        bonus = 0.2
    elif parser_name == "pdfplumber":
        bonus = 0.1
    else:
        bonus = 0.0

    accuracy = table.get("accuracy")
    whitespace = table.get("whitespace")
    if isinstance(accuracy, int | float):
        bonus += max(0.0, min(float(accuracy), 100.0)) / 100.0
    if isinstance(whitespace, int | float):
        bonus += max(0.0, 1.0 - min(float(whitespace), 100.0) / 100.0) * 0.3
    return bonus


def score_table_candidate(table: dict[str, Any], page_text: str = "") -> TableCandidate | None:
    """给单张表格打分，并转换成 TableCandidate。

    参数:
        table: 原始表格字典，可能来自 pdfplumber 或 Camelot。

    返回:
        有效表格返回 TableCandidate；无效表格返回 None。

    说明:
        这个函数是表格融合的核心。它会过滤正文误识别表格、找表头、
        统计有效数据行，并根据字段覆盖度和解析器质量计算 score。
    """
    rows = table.get("rows", [])
    if is_likely_prose_table(rows):
        return None

    table_role = classify_table_role(table, rows, page_text)

    header_result = find_header_row(rows)
    if not header_result:
        return None

    header_index, column_mapping = header_result
    if not is_useful_table_mapping(column_mapping):
        return None

    fields = set(column_mapping.values())
    if (
        table_role in {"characterization", "thermodynamics", "unknown"}
        and "Catalyst" in fields
        and fields & {"Conversion / %", "Selectivity / %"}
        and not has_strong_literature_signal(rows)
    ):
        table_role = "performance"
    elif (
        table_role in {"characterization", "thermodynamics", "unknown"}
        and fields & {"Conversion / %", "Selectivity / %"}
        and any(extract_group_catalyst(row) for row in rows)
        and not has_strong_literature_signal(rows)
    ):
        table_role = "performance"
    elif has_strong_literature_signal(rows):
        table_role = "literature_comparison"

    data_rows: list[list[str]] = []
    total_cells = 0
    empty_cells = 0
    for row in rows[header_index + 1 :]:
        cleaned_row = [clean_cell(cell) for cell in row]
        total_cells += len(cleaned_row)
        empty_cells += sum(1 for cell in cleaned_row if not cell)
        if not any(cleaned_row):
            continue
        if not has_numeric_data(cleaned_row):
            continue
        if is_likely_footnote_or_caption(cleaned_row):
            continue
        data_rows.append(cleaned_row)

    if not data_rows:
        return None

    if fields & {"Conversion / %", "Selectivity / %"}:
        if "Catalyst" in fields and not has_plausible_performance_row(data_rows, column_mapping):
            return None
        if "Catalyst" not in fields and not any(extract_group_catalyst(row) for row in rows):
            return None

    measured_count = len(fields & {"Conversion / %", "Selectivity / %"})
    condition_count = len(
        fields
        & {
            "Catalyst",
            "Loading / g",
            "Temperature / K",
            "Gas Mix",
            "Flow rate / mL min-1",
            "LHSV / h-1",
            "WHSV / h-1",
            "GHSV / h-1",
            "Pressure",
        }
    )
    empty_ratio = empty_cells / total_cells if total_cells else 1.0
    score = (
        len(fields) * 3.0
        + measured_count * 2.0
        + condition_count * 1.0
        + min(len(data_rows), 12) * 0.5
        + parser_quality_bonus(table)
        - empty_ratio * 2.0
    )
    if table_role == "performance":
        score += 2.0
    elif table_role in {"characterization", "literature_comparison", "thermodynamics"}:
        score -= 6.0
    confidence = max(0.45, min(0.9, 0.5 + score / 40.0))
    return TableCandidate(
        table=table,
        header_index=header_index,
        column_mapping=column_mapping,
        data_rows=data_rows,
        score=score,
        confidence=confidence,
        table_role=table_role,
    )


def normalise_signature_text(text: str) -> str:
    """标准化文本用于重复表格判断。

    参数:
        text: 表头或数据单元格文本。

    返回:
        小写、去噪后的签名文本。
    """
    text = clean_cell(text).lower()
    text = re.sub(r"[^a-z0-9.%+-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def candidate_row_tokens(candidate: TableCandidate) -> set[str]:
    """从表格候选的数据行构建 token 集合。

    参数:
        candidate: 表格候选对象。

    返回:
        用于比较表格相似度的 token 集合。
    """
    tokens: set[str] = set()
    for row in candidate.data_rows[:8]:
        for column_index in candidate.column_mapping:
            if column_index >= len(row):
                continue
            cell = normalise_signature_text(row[column_index])
            if cell:
                tokens.add(cell)
    return tokens


def jaccard(left: set[str], right: set[str]) -> float:
    """计算两个集合的 Jaccard 相似度。

    参数:
        left: 左侧 token 集合。
        right: 右侧 token 集合。

    返回:
        交集大小 / 并集大小；用于重复检测。
    """
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def is_duplicate_table(left: TableCandidate, right: TableCandidate) -> bool:
    """判断两个表格候选是否可能是同一张表。

    参数:
        left: 一个表格候选。
        right: 另一个表格候选。

    返回:
        如果同页、字段相似且数据行相似，则认为是重复表格。
    """
    if left.table.get("page") != right.table.get("page"):
        return False

    left_fields = set(left.column_mapping.values())
    right_fields = set(right.column_mapping.values())
    field_similarity = jaccard(left_fields, right_fields)
    if field_similarity < 0.7:
        return False

    row_similarity = jaccard(candidate_row_tokens(left), candidate_row_tokens(right))
    row_count_close = abs(len(left.data_rows) - len(right.data_rows)) <= 2
    return row_similarity >= 0.45 or (field_similarity >= 0.9 and row_count_close)


def select_best_tables(tables: list[dict[str, Any]], page_text_by_number: dict[int, str] | None = None) -> list[TableCandidate]:
    """融合 pdfplumber 和 Camelot 表格结果。

    参数:
        tables: parse_pdf.py 中收集到的所有原始表格。

    返回:
        去重后保留下来的最佳 TableCandidate 列表。
    """
    candidates = [
        candidate
        for table in tables
        if (
            candidate := score_table_candidate(
                table,
                (page_text_by_number or {}).get(table.get("page") or -1, ""),
            )
        ) is not None
    ]
    candidates.sort(key=lambda candidate: candidate.score, reverse=True)

    selected: list[TableCandidate] = []
    for candidate in candidates:
        if any(is_duplicate_table(candidate, existing) for existing in selected):
            continue
        selected.append(candidate)
    selected.sort(
        key=lambda candidate: (
            candidate.table.get("page") or 0,
            candidate.table.get("table_index") or 0,
            str(candidate.table.get("parser", "")),
        )
    )
    return selected


def extract_table_evidence(doc: dict[str, Any]) -> list[FieldEvidence]:
    """从 parsed document 的表格中抽取字段证据。

    参数:
        doc: parse_pdf.py 生成的 parsed document。

    返回:
        表格来源的 FieldEvidence 列表。
    """
    paper_id = doc["paper_id"]
    evidence_list: list[FieldEvidence] = []
    page_text_by_number = {
        page.get("page"): page.get("text", "")
        for page in doc.get("text_pages", [])
    }

    for candidate in select_best_tables(doc["tables"], page_text_by_number=page_text_by_number):
        if candidate.table_role != "performance":
            continue
        table = candidate.table
        rows = table.get("rows", [])
        header_index = candidate.header_index
        column_mapping = candidate.column_mapping
        page = table.get("page")
        context_fields = extract_table_context_fields(
            rows,
            header_index,
            page_text=page_text_by_number.get(page, ""),
        )
        table_index = table.get("table_index")
        parser_name = str(table.get("parser", "unknown"))
        current_group_catalyst = initial_group_catalyst(rows, header_index)

        for row_offset, cleaned_row in enumerate(candidate.data_rows, start=1):
            group_catalyst = extract_group_catalyst(cleaned_row)
            if group_catalyst:
                current_group_catalyst = group_catalyst
                continue
            source_id = f"{parser_name}_page_{page}_table_{table_index}_{candidate.table_role}_row_{row_offset}"
            if "Catalyst" not in column_mapping.values() and current_group_catalyst:
                evidence_list.append(
                    FieldEvidence(
                        paper_id=paper_id,
                        field_name="Catalyst",
                        value=current_group_catalyst,
                        raw_value=current_group_catalyst,
                        source_type="table",
                        page=page,
                        evidence_text=" | ".join(cleaned_row),
                        source_id=source_id,
                        confidence=candidate.confidence,
                        extractor=f"table_group_catalyst_v1:{parser_name}",
                    )
                )
            for column_index, field_name in column_mapping.items():
                if field_name not in TARGET_COLUMNS:
                    continue
                if column_index >= len(cleaned_row):
                    continue
                value = normalise_table_value(
                    cleaned_row[column_index],
                    field_name,
                    clean_cell(rows[header_index][column_index]),
                )
                if not value:
                    continue

                evidence_list.append(
                    FieldEvidence(
                        paper_id=paper_id,
                        field_name=field_name,
                        value=value,
                        raw_value=value,
                        source_type="table",
                        page=page,
                        evidence_text=" | ".join(cleaned_row),
                        source_id=source_id,
                        confidence=candidate.confidence,
                        extractor=f"table_fusion_header_mapping_v2:{parser_name}",
                    )
                )

            for field_name, value in context_fields.items():
                if field_name in column_mapping.values():
                    continue
                evidence_list.append(
                    FieldEvidence(
                        paper_id=paper_id,
                        field_name=field_name,
                        value=value,
                        raw_value=value,
                        source_type="table",
                        page=page,
                        evidence_text=" ".join(
                            clean_cell(cell)
                            for header_row in rows[: header_index + 1]
                            for cell in header_row
                            if clean_cell(cell)
                        ),
                        source_id=source_id,
                        confidence=candidate.confidence,
                        extractor=f"table_context_conditions_v1:{parser_name}",
                    )
                )

    return evidence_list


def main() -> None:
    """命令行入口，用于单独测试表格字段抽取效果。"""
    parser = argparse.ArgumentParser(description="Extract field evidence from parsed PDF tables.")
    parser.add_argument("--parsed", type=Path, required=True, help="Parsed PDF JSON file.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output JSON path. Defaults to <parsed stem>_table_evidence.json.",
    )
    args = parser.parse_args()

    doc = json.loads(args.parsed.read_text(encoding="utf-8"))
    evidence_list = extract_table_evidence(doc)

    out_path = args.out or args.parsed.with_name(f"{args.parsed.stem}_table_evidence.json")
    out_path.write_text(
        json.dumps([record.to_dict() for record in evidence_list], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    print(f"Input: {args.parsed}")
    print(f"Table field evidence records: {len(evidence_list)}")
    print(f"Output: {out_path}")
    by_field: dict[str, int] = {}
    for record in evidence_list:
        by_field[record.field_name] = by_field.get(record.field_name, 0) + 1
    for field_name in TARGET_COLUMNS:
        print(f"  - {field_name}: {by_field.get(field_name, 0)}")


if __name__ == "__main__":
    main()
