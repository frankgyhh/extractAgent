"""项目主入口：运行完整 Guerbet 文献抽取流程。

本模块负责把所有子模块串起来：
PDF 解析 -> 文本/表格字段证据 -> LocalRecord -> ExperimentRecord -> Excel。
具体字段抽取规则不写在这里，而是在 extract_text.py 和 extract_tables.py 中。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from tkinter import Tk, filedialog, messagebox

from build_local_records import build_local_records, load_evidence_files, write_json
from candidate_filter import build_candidates
from export_excel import export_excel
from extract_tables import extract_table_evidence
from extract_table_like_text import extract_table_like_text_evidence
from extract_text import extract_candidate_evidence, extract_text_evidence
from link_records import link_local_records
from parse_pdf import parse_pdf
from postprocess_experiments import postprocess_experiments
from scibert_filter import predict_candidates_by_similarity, select_hybrid_candidates

DEFAULT_OUTPUT_DIR = Path("outputs/current")
DEFAULT_SCIBERT_MODEL_DIR = Path("models/scibert_scivocab_uncased")


def dump_json(path: Path, data: object) -> None:
    """把 Python 对象写成 UTF-8 JSON 文件。

    参数:
        path: 输出 JSON 文件路径。
        data: 任意可被 json.dumps 序列化的对象。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def clear_excel_exports(output_dir: Path) -> None:
    """Remove Excel files left by an earlier run of the same extraction route."""
    export_dir = output_dir / "exports"
    if not export_dir.exists():
        return
    for excel_path in export_dir.glob("*.xlsx"):
        excel_path.unlink()


def process_pdf(
    pdf_path: Path,
    output_dir: Path,
    use_camelot: bool,
    use_candidates: bool,
    text_mode: str,
    scibert_model_path: str,
    scibert_batch_size: int,
    scibert_similarity_threshold: float,
    export_individual: bool = True,
) -> dict[str, Path]:
    """处理单篇 PDF 的完整流程。

    参数:
        pdf_path: 当前要处理的 PDF 文件。
        output_dir: 本次运行的总输出目录。
        use_camelot: 是否启用 Camelot 表格解析；正式流程默认为 True。
        use_candidates: 是否先构建候选文本窗口，再做文本抽取。
        text_mode: 文本路线，当前支持 ``candidate`` 和 ``scibert-similarity``。
        scibert_model_path: SciBERT 本地模型路径或 Hugging Face 模型名。
        scibert_batch_size: SciBERT embedding 批大小。
        scibert_similarity_threshold: SciBERT 相似度过滤阈值。

    返回:
        各类中间文件和最终 Excel 的路径字典。
    """
    stem = pdf_path.stem
    parsed_dir = output_dir / "parsed"
    evidence_dir = output_dir / "evidence"
    local_dir = output_dir / "local_records"
    experiment_dir = output_dir / "experiments"
    export_dir = output_dir / "exports"

    # parse pdf
    doc = parse_pdf(pdf_path, parsed_dir, use_camelot=use_camelot)
    parsed_path = parsed_dir / f"{stem}.json"
    dump_json(parsed_path, doc)

    evidence_paths: list[Path] = []

    # extract text evidence
    if text_mode == "scibert-similarity":
        candidate_list = build_candidates(doc)
        candidates_path = parsed_dir / f"{stem}_candidates.json"
        candidate_data = [asdict(candidate) for candidate in candidate_list]
        dump_json(candidates_path, candidate_data)

        scibert_data = predict_candidates_by_similarity(
            candidate_data,
            batch_size=scibert_batch_size,
            model_path=scibert_model_path,
            threshold=scibert_similarity_threshold,
        )
        print(
            "  scibert-similarity: "
            f"threshold={scibert_similarity_threshold}"
        )
        scibert_candidates_path = parsed_dir / f"{stem}_candidates_scibert.json"
        dump_json(scibert_candidates_path, scibert_data)
        hybrid_data = select_hybrid_candidates(scibert_data)
        hybrid_candidates_path = parsed_dir / f"{stem}_candidates_hybrid.json"
        dump_json(hybrid_candidates_path, hybrid_data)
        text_list = extract_candidate_evidence(
            doc,
            hybrid_data,
            label_field="hybrid_label",
            allowed_labels={"relevant"},
            confidence_field="hybrid_confidence",
        )
        text_suffix = "scibert_hybrid_text_evidence"
    elif use_candidates:
        candidate_list = build_candidates(doc)
        candidates_path = parsed_dir / f"{stem}_candidates.json"
        candidate_data = [asdict(candidate) for candidate in candidate_list]
        dump_json(candidates_path, candidate_data)
        text_list = extract_candidate_evidence(doc, candidate_data)
        text_suffix = "candidate_text_evidence"
        scibert_candidates_path = None
        hybrid_candidates_path = None
    else:
        candidates_path = None
        scibert_candidates_path = None
        hybrid_candidates_path = None
        text_list = extract_text_evidence(doc)
        text_suffix = "text_evidence"

    text_evidence_path = evidence_dir / f"{stem}_{text_suffix}.json"
    dump_json(text_evidence_path, [record.to_dict() for record in text_list])
    evidence_paths.append(text_evidence_path)

    # extract table evidence
    table_list = extract_table_evidence(doc)
    table_evidence_path = evidence_dir / f"{stem}_table_evidence.json"
    dump_json(table_evidence_path, [record.to_dict() for record in table_list])
    evidence_paths.append(table_evidence_path)

    # extract table-like text fallback evidence
    table_like_text_list = extract_table_like_text_evidence(doc)
    table_like_text_evidence_path = evidence_dir / f"{stem}_table_like_text_evidence.json"
    dump_json(table_like_text_evidence_path, [record.to_dict() for record in table_like_text_list])
    evidence_paths.append(table_like_text_evidence_path)

    # build local records
    evidence_list = load_evidence_files(evidence_paths)
    local_list = build_local_records(evidence_list)

    local_records_path = local_dir / f"{stem}_local_records.json"
    field_evidence_path = local_dir / f"{stem}_field_evidence.json"
    write_json(local_records_path, [record.to_dict() for record in local_list])
    write_json(field_evidence_path, [record.to_dict() for record in evidence_list])

    # link records
    raw_list = link_local_records(local_list)
    raw_experiments_path = experiment_dir / f"{stem}_raw_experiments.json"
    dump_json(raw_experiments_path, [record.to_dict() for record in raw_list])

    # postprocess and export
    final_list = postprocess_experiments(raw_list, local_records=local_list)
    experiments_path = experiment_dir / f"{stem}_experiments.json"
    dump_json(experiments_path, [record.to_dict() for record in final_list])

    result = {
        "parsed": parsed_path,
        "text_evidence": text_evidence_path,
        "table_evidence": table_evidence_path,
        "table_like_text_evidence": table_like_text_evidence_path,
        "field_evidence": field_evidence_path,
        "local_records": local_records_path,
        "raw_experiments": raw_experiments_path,
        "experiments": experiments_path,
    }
    if export_individual:
        excel_path = export_dir / f"{stem}_results.xlsx"
        export_excel(
            experiments_path=experiments_path,
            output_path=excel_path,
            evidence_path=field_evidence_path,
            local_records_path=local_records_path,
        )
        result["excel"] = excel_path
    if candidates_path:
        result["candidates"] = candidates_path
    if scibert_candidates_path:
        result["scibert_candidates"] = scibert_candidates_path
    if hybrid_candidates_path:
        result["hybrid_candidates"] = hybrid_candidates_path
    return result


def collect_pdfs(input_path: Path) -> list[Path]:
    """收集输入路径中的 PDF 文件。

    参数:
        input_path: 可以是单个 PDF 文件，也可以是包含 PDF 的文件夹。

    返回:
        PDF 路径列表。
    """
    if input_path.is_file():
        return [input_path]
    return sorted(input_path.glob("*.pdf"))


def select_pdfs_with_dialog(initial_dir: Path) -> list[Path]:
    """打开文件选择窗口，让用户在 VSCode 直接运行时选择 PDF。

    参数:
        initial_dir: 文件选择窗口默认打开的目录。

    返回:
        用户选择的 PDF 路径列表。
    """
    root = Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    selected_files = filedialog.askopenfilenames(
        title="Select PDF files to extract",
        initialdir=str(initial_dir),
        filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
    )
    root.destroy()
    return [Path(file_path) for file_path in selected_files]


def select_text_mode_with_dialog() -> str:
    """打开弹窗选择文本抽取路线。

    返回:
        ``scibert-similarity`` 表示使用 SciBERT 语义筛选；
        ``candidate`` 表示使用规则候选窗口 baseline。
    """
    root = Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    use_scibert = messagebox.askyesno(
        title="Select text extraction mode",
        message=(
            "Use SciBERT semantic-similarity filtering?\n\n"
            "Yes: SciBERT similarity + regex. Slower, no manual annotation required.\n"
            "No: keyword candidate + regex. Faster baseline route."
        ),
    )
    root.destroy()
    return "scibert-similarity" if use_scibert else "candidate"


def main() -> None:
    """命令行/VSCode 主入口。

    如果没有命令行参数，会弹出 PDF 选择窗口。
    如果提供 ``--input``，则按命令行参数批处理单篇或多篇 PDF。
    """
    parser = argparse.ArgumentParser(description="Run the full local extraction pipeline.")
    parser.add_argument("--input", type=Path, default=None, help="PDF file or directory containing PDFs.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT_DIR, help="Pipeline output directory.")
    parser.add_argument(
        "--no-camelot",
        action="store_true",
        help="Disable Camelot table extraction for debugging or ablation runs.",
    )
    parser.add_argument(
        "--use-candidates",
        action="store_true",
        help="Use keyword candidate windows before text extraction.",
    )
    parser.add_argument(
        "--text-mode",
        choices=["both", "candidate", "scibert-similarity"],
        default="both",
        help="Run both routes by default, or only the selected baseline/SciBERT route.",
    )
    parser.add_argument(
        "--scibert-model-path",
        default=str(DEFAULT_SCIBERT_MODEL_DIR),
        help="Local SciBERT model directory or Hugging Face model name.",
    )
    parser.add_argument("--scibert-batch-size", type=int, default=8, help="SciBERT embedding batch size.")
    parser.add_argument(
        "--scibert-similarity-threshold",
        type=float,
        default=0.65,
        help="Cosine similarity threshold for --text-mode scibert-similarity.",
    )
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent.parent
    if len(sys.argv) == 1:
        selected_pdf_paths = select_pdfs_with_dialog(project_root)
        if not selected_pdf_paths:
            print("No PDF was selected. Pipeline stopped.")
            return
        args.input = None
        args.out = project_root / DEFAULT_OUTPUT_DIR
        args.use_camelot = True
        args.use_candidates = True
        print("No command-line arguments were provided.")
        print("Selected PDFs:")
        for selected_pdf_path in selected_pdf_paths:
            print(f"  {selected_pdf_path}")
        print(f"Default output: {args.out}")
        print("Default options: Camelot enabled; baseline and SciBERT routes will both run.")
    else:
        selected_pdf_paths = None
        args.use_camelot = not args.no_camelot
        if not args.out.is_absolute():
            args.out = project_root / args.out
        args.use_candidates = True

    scibert_model_path = args.scibert_model_path
    local_scibert_path = project_root / args.scibert_model_path
    if args.text_mode in {"both", "scibert-similarity"} and local_scibert_path.exists():
        scibert_model_path = str(local_scibert_path)

    if selected_pdf_paths is not None:
        pdf_paths = selected_pdf_paths
    elif args.input is None:
        raise ValueError("Please provide --input, or run without arguments to process the project folder.")
    else:
        pdf_paths = collect_pdfs(args.input)
    if not pdf_paths:
        raise FileNotFoundError(f"No PDF files found at {args.input}")

    text_modes = ["candidate", "scibert-similarity"] if args.text_mode == "both" else [args.text_mode]
    mode_names = {"candidate": "baseline", "scibert-similarity": "scibert"}

    print(f"PDFs: {len(pdf_paths)}")
    for text_mode in text_modes:
        mode_name = mode_names[text_mode]
        mode_output_dir = args.out / mode_name
        all_experiments: list[dict[str, object]] = []
        all_evidence: list[dict[str, object]] = []
        all_local_records: list[dict[str, object]] = []

        print(f"\n=== Running {mode_name}: {text_mode} ===")
        clear_excel_exports(mode_output_dir)
        for pdf_path in pdf_paths:
            print(f"\nProcessing: {pdf_path.name}")
            paths = process_pdf(
                pdf_path=pdf_path,
                output_dir=mode_output_dir,
                use_camelot=args.use_camelot,
                use_candidates=args.use_candidates,
                text_mode=text_mode,
                scibert_model_path=scibert_model_path,
                scibert_batch_size=args.scibert_batch_size,
                scibert_similarity_threshold=args.scibert_similarity_threshold,
                export_individual=len(pdf_paths) == 1,
            )
            for label, path in paths.items():
                print(f"  {label}: {path}")

            all_experiments.extend(json.loads(paths["experiments"].read_text(encoding="utf-8")))
            all_evidence.extend(json.loads(paths["field_evidence"].read_text(encoding="utf-8")))
            all_local_records.extend(json.loads(paths["local_records"].read_text(encoding="utf-8")))

        if len(pdf_paths) > 1:
            combined_dir = mode_output_dir / "combined"
            combined_experiments_path = combined_dir / "all_experiments.json"
            combined_evidence_path = combined_dir / "all_field_evidence.json"
            combined_local_records_path = combined_dir / "all_local_records.json"
            combined_excel_path = mode_output_dir / "exports" / f"all_results_{mode_name}.xlsx"

            dump_json(combined_experiments_path, all_experiments)
            dump_json(combined_evidence_path, all_evidence)
            dump_json(combined_local_records_path, all_local_records)
            export_excel(
                experiments_path=combined_experiments_path,
                output_path=combined_excel_path,
                evidence_path=combined_evidence_path,
                local_records_path=combined_local_records_path,
            )
            print(f"\nCombined excel ({mode_name}): {combined_excel_path}")

        print(f"Final Excel folder ({mode_name}): {mode_output_dir / 'exports'}")


if __name__ == "__main__":
    main()
