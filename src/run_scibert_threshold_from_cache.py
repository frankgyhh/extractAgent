"""Reuse cached SciBERT candidate scores to test different thresholds.

This script does not re-parse PDFs and does not re-run SciBERT embeddings.
It reads parsed documents and ``*_candidates_scibert.json`` files from a
previous SciBERT run, changes the relevant/irrelevant label by threshold, then
rebuilds text evidence, local records, experiment records and Excel outputs.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from build_local_records import build_local_records, load_evidence_files, write_json
from export_excel import export_excel
from extract_table_like_text import extract_table_like_text_evidence
from extract_tables import extract_table_evidence
from extract_text import extract_candidate_evidence
from link_records import link_local_records
from postprocess_experiments import postprocess_experiments


def dump_json(path: Path, data: object) -> None:
    """Write JSON with UTF-8 encoding."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_json(path: Path) -> Any:
    """Read JSON with UTF-8 encoding."""
    return json.loads(path.read_text(encoding="utf-8"))


def relabel_candidates(candidate_list: list[dict[str, Any]], threshold: float) -> list[dict[str, Any]]:
    """Update SciBERT labels using an existing scibert_confidence score."""
    new_list: list[dict[str, Any]] = []
    for candidate in candidate_list:
        updated = dict(candidate)
        score = float(updated.get("scibert_confidence", 0.0))
        updated["scibert_label"] = "relevant" if score >= threshold else "irrelevant"
        updated["scibert_threshold"] = threshold
        new_list.append(updated)
    return new_list


def process_cached_paper(parsed_path: Path, cached_dir: Path, output_dir: Path, threshold: float) -> dict[str, Path]:
    """Rebuild one paper from cached parsed JSON and SciBERT scores."""
    stem = parsed_path.stem
    doc = load_json(parsed_path)

    parsed_dir = output_dir / "parsed"
    evidence_dir = output_dir / "evidence"
    local_dir = output_dir / "local_records"
    experiment_dir = output_dir / "experiments"
    export_dir = output_dir / "exports"

    copied_parsed_path = parsed_dir / f"{stem}.json"
    dump_json(copied_parsed_path, doc)

    cached_candidates_path = cached_dir / "parsed" / f"{stem}_candidates_scibert.json"
    candidate_list = relabel_candidates(load_json(cached_candidates_path), threshold)
    candidates_path = parsed_dir / f"{stem}_candidates_scibert_t{threshold:g}.json"
    dump_json(candidates_path, candidate_list)

    text_list = extract_candidate_evidence(
        doc,
        candidate_list,
        label_field="scibert_label",
        allowed_labels={"relevant"},
    )
    text_evidence_path = evidence_dir / f"{stem}_scibert_t{threshold:g}_text_evidence.json"
    dump_json(text_evidence_path, [record.to_dict() for record in text_list])

    table_list = extract_table_evidence(doc)
    table_evidence_path = evidence_dir / f"{stem}_table_evidence.json"
    dump_json(table_evidence_path, [record.to_dict() for record in table_list])

    table_like_list = extract_table_like_text_evidence(doc)
    table_like_path = evidence_dir / f"{stem}_table_like_text_evidence.json"
    dump_json(table_like_path, [record.to_dict() for record in table_like_list])

    evidence_list = load_evidence_files([text_evidence_path, table_evidence_path, table_like_path])
    local_list = build_local_records(evidence_list)
    local_records_path = local_dir / f"{stem}_local_records.json"
    field_evidence_path = local_dir / f"{stem}_field_evidence.json"
    write_json(local_records_path, [record.to_dict() for record in local_list])
    write_json(field_evidence_path, [record.to_dict() for record in evidence_list])

    raw_list = link_local_records(local_list)
    raw_path = experiment_dir / f"{stem}_raw_experiments.json"
    dump_json(raw_path, [record.to_dict() for record in raw_list])

    final_list = postprocess_experiments(raw_list, local_records=local_list)
    experiments_path = experiment_dir / f"{stem}_experiments.json"
    dump_json(experiments_path, [record.to_dict() for record in final_list])

    excel_path = export_dir / f"{stem}_results.xlsx"
    export_excel(
        experiments_path=experiments_path,
        output_path=excel_path,
        evidence_path=field_evidence_path,
        local_records_path=local_records_path,
    )

    return {
        "experiments": experiments_path,
        "field_evidence": field_evidence_path,
        "local_records": local_records_path,
        "excel": excel_path,
    }


def main() -> None:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description="Run cached SciBERT threshold experiment.")
    parser.add_argument("--cached-run", type=Path, required=True, help="Previous SciBERT output directory.")
    parser.add_argument("--out", type=Path, required=True, help="Output directory for this threshold run.")
    parser.add_argument("--threshold", type=float, required=True, help="SciBERT similarity threshold.")
    args = parser.parse_args()

    parsed_paths = sorted((args.cached_run / "parsed").glob("*.json"))
    parsed_paths = [path for path in parsed_paths if not path.name.endswith("_candidates.json") and "_candidates_" not in path.name]

    all_experiments: list[dict[str, Any]] = []
    all_evidence: list[dict[str, Any]] = []
    all_local_records: list[dict[str, Any]] = []

    for parsed_path in parsed_paths:
        print(f"Processing cached: {parsed_path.stem}")
        paths = process_cached_paper(parsed_path, args.cached_run, args.out, args.threshold)
        all_experiments.extend(load_json(paths["experiments"]))
        all_evidence.extend(load_json(paths["field_evidence"]))
        all_local_records.extend(load_json(paths["local_records"]))

    combined_dir = args.out / "combined"
    combined_experiments_path = combined_dir / "all_experiments.json"
    combined_evidence_path = combined_dir / "all_field_evidence.json"
    combined_local_records_path = combined_dir / "all_local_records.json"
    combined_excel_path = args.out / "exports" / "all_results_scibert.xlsx"

    dump_json(combined_experiments_path, all_experiments)
    dump_json(combined_evidence_path, all_evidence)
    dump_json(combined_local_records_path, all_local_records)
    export_excel(
        experiments_path=combined_experiments_path,
        output_path=combined_excel_path,
        evidence_path=combined_evidence_path,
        local_records_path=combined_local_records_path,
    )
    print(f"Combined excel: {combined_excel_path}")


if __name__ == "__main__":
    main()
