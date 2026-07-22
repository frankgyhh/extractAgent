"""Fallback extractor for table-like text blocks.

This module handles cases where a PDF table is not recovered by pdfplumber or
Camelot, but the page text still contains a readable table-like sequence.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from models import FieldEvidence


TABLE_CONTEXT_TERMS = {
    "table",
    "catalytic parameters",
    "conversion",
    "conv",
    "selectivity",
    "butoh",
}


def clean_page_text(text: str) -> str:
    """Normalize noisy PDF page text while keeping row-like spacing usable."""
    text = text.replace("\u2212", "-")
    text = text.replace("\u2013", "-")
    text = text.replace("\u2014", "-")
    text = text.replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def has_table_like_performance_context(text: str) -> bool:
    """Return True when a text block looks like a catalyst performance table."""
    lowered = text.lower()
    return all(term in lowered for term in ["table", "conv", "butoh"]) and any(
        term in lowered for term in TABLE_CONTEXT_TERMS
    )


def extract_context_conditions(text: str) -> dict[str, str]:
    """Extract shared reaction conditions from the table title or nearby text."""
    fields: dict[str, str] = {}

    temp_match = re.search(r"\bT\s*=\s*(\d+(?:\.\d+)?)\s*K\b", text, flags=re.IGNORECASE)
    if temp_match:
        fields["Temperature / K"] = temp_match.group(1)

    pressure_match = re.search(r"\bP\s*=\s*(\d+(?:\.\d+)?)\s*bar\b", text, flags=re.IGNORECASE)
    if pressure_match:
        pressure_bar = float(pressure_match.group(1))
        fields["Pressure"] = f"{pressure_bar / 10:g} MPa"

    loading_match = re.search(r"loaded\s*\(?\s*(\d+(?:\.\d+)?)\s*g\s*\)?", text, flags=re.IGNORECASE)
    if loading_match:
        fields["Loading / g"] = loading_match.group(1)

    if "Loading / g" not in fields:
        loading_match = re.search(
            r"(?:amount|mass|weight)\s+of\s+(?:the\s+)?catalyst\s*(?:was|were|is|:|=|of)?\s*(\d+(?:\.\d+)?)\s*g\b|"
            r"catalyst\s*:\s*(\d+(?:\.\d+)?)\s*g\b",
            text,
            flags=re.IGNORECASE,
        )
        if loading_match:
            fields["Loading / g"] = next(value for value in loading_match.groups() if value is not None)

    gas_match = re.search(
        r"(\d+(?:\.\d+)?\s*g\s*h\s*-?1\s+(?:of\s+)?(?:ethanol|methanol|butanol|alcohol))|"
        r"(\d+(?:\.\d+)?\s*(?:vol\.\s*)?%\s*(?:ethanol|methanol|butanol|alcohol)\s*/\s*[A-Za-z0-9]+)|"
        r"((?:ethanol|methanol|butanol|alcohol)\s*/\s*(?:N2|Ar|nitrogen|argon))",
        text,
        flags=re.IGNORECASE,
    )
    if gas_match:
        fields["Gas Mix"] = next(value for value in gas_match.groups() if value is not None)

    flow_match = re.search(
        r"(?:ethanol|feed|reactant)\s+(?:flow\s+rate|flow)\s*(?:of|was|is|:|=)?\s*"
        r"(\d+(?:\.\d+)?)\s*(?:mL\s*(?:min\s*-?1)?|mL/min|sccm)",
        text,
        flags=re.IGNORECASE,
    )
    if flow_match:
        fields["Flow rate / mL min-1"] = flow_match.group(1)

    return fields


def iter_performance_rows(text: str) -> list[tuple[str, str, str, str]]:
    """Parse rows like ``5Cu-Mg/G 7.5 8.9 26 26 ...`` from table-like text."""
    row_pattern = re.compile(
        r"\b(?P<catalyst>\d+\s*Cu(?:-[A-Za-z]+)?/[A-Za-z]+)\s+"
        r"(?P<numbers>(?:\d+(?:\.\d+)?\s+){5,}\d+(?:\.\d+)?)"
        r"(?=\s+\d+\s*Cu(?:-|/)|\s+[a-z]Copper|\s+Figure|\s*$)",
        flags=re.IGNORECASE,
    )
    row_list: list[tuple[str, str, str, str]] = []
    for match in row_pattern.finditer(text):
        catalyst = re.sub(r"\s+", "", match.group("catalyst"))
        numbers = re.findall(r"\d+(?:\.\d+)?", match.group("numbers"))
        if len(numbers) < 4:
            continue
        conversion = numbers[2]
        butanol_selectivity = numbers[3]
        evidence_text = match.group(0)
        row_list.append((catalyst, conversion, butanol_selectivity, evidence_text))
    return row_list


def make_evidence(
    paper_id: str,
    page: int | None,
    source_id: str,
    field_name: str,
    value: str,
    evidence_text: str,
) -> FieldEvidence:
    """Create one FieldEvidence object for a table-like text field."""
    return FieldEvidence(
        paper_id=paper_id,
        field_name=field_name,
        value=value,
        raw_value=value,
        source_type="table_like_text",
        page=page,
        evidence_text=evidence_text,
        source_id=source_id,
        confidence=0.78,
        extractor="table_like_text_performance_v1",
    )


def extract_table_like_text_evidence(doc: dict[str, Any]) -> list[FieldEvidence]:
    """Extract field evidence from table-like text recovered from PDF pages."""
    paper_id = doc["paper_id"]
    evidence_list: list[FieldEvidence] = []

    for page_data in doc.get("text_pages", []):
        page = page_data.get("page")
        text = clean_page_text(page_data.get("text", ""))
        if not has_table_like_performance_context(text):
            continue

        context_fields = extract_context_conditions(text)
        row_list = iter_performance_rows(text)
        if len(row_list) < 3:
            continue

        for row_index, (catalyst, conversion, selectivity, evidence_text) in enumerate(row_list, start=1):
            source_id = f"table_like_text_page_{page}_row_{row_index}"
            row_fields = {
                "Catalyst": catalyst,
                "Conversion / %": conversion,
                "Selectivity / %": selectivity,
                **context_fields,
            }
            for field_name, value in row_fields.items():
                evidence_list.append(
                    make_evidence(
                        paper_id=paper_id,
                        page=page,
                        source_id=source_id,
                        field_name=field_name,
                        value=value,
                        evidence_text=evidence_text,
                    )
                )

    return evidence_list


def main() -> None:
    """Command line entry for testing table-like text extraction."""
    parser = argparse.ArgumentParser(description="Extract table-like text evidence from parsed PDF JSON.")
    parser.add_argument("--parsed", type=Path, required=True, help="Parsed PDF JSON file.")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON path.")
    args = parser.parse_args()

    doc = json.loads(args.parsed.read_text(encoding="utf-8"))
    evidence_list = extract_table_like_text_evidence(doc)
    out_path = args.out or args.parsed.with_name(f"{args.parsed.stem}_table_like_text_evidence.json")
    out_path.write_text(
        json.dumps([record.to_dict() for record in evidence_list], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Table-like text evidence records: {len(evidence_list)}")
    print(f"Output: {out_path}")


if __name__ == "__main__":
    main()
