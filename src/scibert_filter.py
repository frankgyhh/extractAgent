"""SciBERT 候选文本筛选模块。

当前主流程使用 semantic similarity 方法：

candidate windows -> SciBERT embeddings -> query embeddings -> cosine similarity -> relevant windows

注意：SciBERT 不直接抽取最终字段值。它只负责筛选更可能相关的文本窗口。
具体数值和字段仍由 extract_text.py 中的规则/正则表达式完成。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np


MODEL_NAME = "allenai/scibert_scivocab_uncased"
SUPPORTED_LABELS = {"relevant", "irrelevant"}
DEFAULT_SIMILARITY_QUERIES = [
    "catalytic reaction conditions including temperature pressure feed flow rate space velocity and catalyst loading",
    "ethanol conversion butanol selectivity catalytic performance yield and reaction results",
    "catalyst testing in a fixed bed reactor with ethanol feed gas mixture and reaction conditions",
    "Guerbet reaction experiment with catalyst composition temperature pressure WHSV GHSV and product selectivity",
]


def require_scibert_dependencies() -> tuple[Any, Any, Any, Any]:
    """导入 SciBERT 相关依赖。

    返回:
        torch、AutoModel、AutoTokenizer、LogisticRegression、train_test_split。

    抛出:
        RuntimeError: 如果 torch / transformers / scikit-learn 未安装。
    """
    try:
        import torch
        from sklearn.linear_model import LogisticRegression
        from sklearn.model_selection import train_test_split
        from transformers import AutoModel, AutoTokenizer
    except ImportError as exc:
        raise RuntimeError(
            "SciBERT filtering requires optional dependencies: "
            "torch, transformers, and scikit-learn. Install them before running "
            "src/scibert_filter.py."
        ) from exc

    return torch, AutoModel, AutoTokenizer, LogisticRegression, train_test_split


def load_candidates(path: Path) -> list[dict[str, Any]]:
    """读取候选窗口 JSON。

    参数:
        path: candidate_filter.py 生成的 candidates JSON 路径。

    返回:
        候选窗口字典列表。
    """
    return json.loads(path.read_text(encoding="utf-8"))


def select_training_candidates(candidate_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """选择可用于 weak classifier 训练的候选窗口。

    参数:
        candidate_list: 候选窗口列表。

    返回:
        只保留 weak_label 为 relevant 或 irrelevant 的候选窗口。

    说明:
        这是早期 weak-classifier 路线使用的函数；当前主流程不使用该路线。
    """
    return [candidate for candidate in candidate_list if candidate["weak_label"] in SUPPORTED_LABELS]


def mean_pool(last_hidden_state: Any, attention_mask: Any, torch: Any) -> Any:
    """对 token embeddings 做 masked mean pooling。

    参数:
        last_hidden_state: SciBERT 输出的 token-level embeddings。
        attention_mask: tokenizer 输出的 attention mask，用于忽略 padding token。
        torch: 已导入的 torch 模块对象。

    返回:
        每条文本一个向量的句子/窗口 embedding。
    """
    mask = attention_mask.unsqueeze(-1).expand(last_hidden_state.size()).float()
    summed = torch.sum(last_hidden_state * mask, dim=1)
    counts = torch.clamp(mask.sum(dim=1), min=1e-9)
    return summed / counts


def embed_texts(texts: list[str], batch_size: int = 8, model_path: str = MODEL_NAME) -> np.ndarray:
    """用 SciBERT 把文本列表编码为向量。

    参数:
        texts: 需要编码的文本列表。
        batch_size: 每批送入模型的文本数量。
        model_path: 本地模型目录或 Hugging Face 模型名。

    返回:
        numpy 数组，每一行对应一条文本的 embedding。
    """
    torch, AutoModel, AutoTokenizer, _, _ = require_scibert_dependencies()
    tokenizer = AutoTokenizer.from_pretrained(model_path)
    model = AutoModel.from_pretrained(model_path)
    model.eval()

    embedding_list: list[np.ndarray] = []
    with torch.no_grad():
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            encoded = tokenizer(
                batch,
                padding=True,
                truncation=True,
                max_length=256,
                return_tensors="pt",
            )
            output = model(**encoded)
            pooled = mean_pool(output.last_hidden_state, encoded["attention_mask"], torch)
            embedding_list.append(pooled.cpu().numpy())

    if not embedding_list:
        return np.empty((0, 0))
    return np.vstack(embedding_list)


def normalise_embeddings(embeddings: np.ndarray) -> np.ndarray:
    """对 embedding 做 L2 归一化，便于计算 cosine similarity。

    参数:
        embeddings: 原始 embedding 矩阵。

    返回:
        每一行长度归一化后的 embedding 矩阵。
    """
    norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
    norms = np.clip(norms, a_min=1e-12, a_max=None)
    return embeddings / norms


def max_query_similarity(candidate_embeddings: np.ndarray, query_embeddings: np.ndarray) -> np.ndarray:
    """计算每个候选窗口与 query descriptions 的最大相似度。

    参数:
        candidate_embeddings: 候选窗口 embeddings。
        query_embeddings: query descriptions embeddings。

    返回:
        每个候选窗口一个分数，表示它和任意 query 的最高 cosine similarity。
    """
    candidate_norm = normalise_embeddings(candidate_embeddings)
    query_norm = normalise_embeddings(query_embeddings)
    similarities = candidate_norm @ query_norm.T
    return similarities.max(axis=1)


def predict_candidates_by_similarity(
    candidate_list: list[dict[str, Any]],
    queries: list[str] | None = None,
    batch_size: int = 8,
    model_path: str = MODEL_NAME,
    threshold: float = 0.65,
) -> list[dict[str, Any]]:
    """使用 SciBERT semantic similarity 给候选窗口打标签。

    参数:
        candidate_list: 候选窗口列表。
        queries: 描述“相关实验信息”的 query 文本；None 时使用默认 query。
        batch_size: SciBERT embedding 批大小。
        model_path: SciBERT 模型路径。
        threshold: 相似度阈值，高于该值标记为 relevant。

    返回:
        增加 scibert_label、scibert_confidence 等字段后的候选窗口列表。
    """
    queries = queries or DEFAULT_SIMILARITY_QUERIES
    candidate_texts = [candidate["text"] for candidate in candidate_list]
    candidate_embeddings = embed_texts(candidate_texts, batch_size=batch_size, model_path=model_path)
    query_embeddings = embed_texts(queries, batch_size=batch_size, model_path=model_path)
    score_list = max_query_similarity(candidate_embeddings, query_embeddings)

    new_list: list[dict[str, Any]] = []
    for candidate, score in zip(candidate_list, score_list, strict=True):
        updated = dict(candidate)
        updated["scibert_label"] = "relevant" if float(score) >= threshold else "irrelevant"
        updated["scibert_confidence"] = float(score)
        updated["scibert_model"] = model_path
        updated["scibert_method"] = "semantic_similarity"
        updated["scibert_threshold"] = threshold
        new_list.append(updated)
    return new_list


def select_hybrid_candidates(candidate_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep baseline candidates and add semantically relevant SciBERT candidates.

    SciBERT is used as an evidence-ranking and recall-enhancement component, not
    as a hard gate. A candidate accepted by the existing rule-based baseline is
    always retained. A candidate rejected by the baseline is additionally kept
    only when SciBERT assigns it the ``relevant`` label.
    """
    baseline_labels = {"relevant", "ambiguous"}
    new_list: list[dict[str, Any]] = []
    for candidate in candidate_list:
        updated = dict(candidate)
        baseline_kept = updated.get("weak_label") in baseline_labels
        scibert_kept = updated.get("scibert_label") == "relevant"
        score = float(updated.get("scibert_confidence", 0.55))
        score_confidence = min(0.80, max(0.40, 0.35 + 0.35 * score))

        updated["hybrid_label"] = "relevant" if baseline_kept or scibert_kept else "irrelevant"
        updated["hybrid_reason"] = (
            "baseline_and_scibert"
            if baseline_kept and scibert_kept
            else "baseline_fallback"
            if baseline_kept
            else "scibert_expansion"
            if scibert_kept
            else "excluded"
        )
        updated["hybrid_confidence"] = max(0.55, score_confidence) if baseline_kept else score_confidence
        new_list.append(updated)
    return new_list


def train_classifier(
    train_candidate_list: list[dict[str, Any]],
    model_path: str = MODEL_NAME,
) -> tuple[Any, dict[str, float]]:
    """训练早期 weak-label 轻量分类器。

    参数:
        train_candidate_list: 带 relevant / irrelevant weak_label 的候选窗口。
        model_path: SciBERT 模型路径。

    返回:
        训练好的 LogisticRegression 分类器和简单验证指标。

    说明:
        当前 run_pipeline.py 主流程不使用该函数，保留它主要用于后续实验对比。
    """
    _, _, _, LogisticRegression, train_test_split = require_scibert_dependencies()
    texts = [candidate["text"] for candidate in train_candidate_list]
    labels = [candidate["weak_label"] for candidate in train_candidate_list]
    label_to_id = {"irrelevant": 0, "relevant": 1}
    y = np.array([label_to_id[label] for label in labels])
    x = embed_texts(texts, model_path=model_path)

    metrics: dict[str, float] = {}
    if len(set(y.tolist())) == 2 and len(y) >= 10:
        x_train, x_test, y_train, y_test = train_test_split(
            x,
            y,
            test_size=0.25,
            random_state=42,
            stratify=y,
        )
        classifier = LogisticRegression(max_iter=1000, class_weight="balanced")
        classifier.fit(x_train, y_train)
        metrics["validation_accuracy"] = float(classifier.score(x_test, y_test))
    else:
        classifier = LogisticRegression(max_iter=1000, class_weight="balanced")
        classifier.fit(x, y)
        metrics["validation_accuracy"] = float("nan")

    return classifier, metrics


def predict_candidates(
    candidate_list: list[dict[str, Any]],
    classifier: Any,
    batch_size: int = 8,
    model_path: str = MODEL_NAME,
) -> list[dict[str, Any]]:
    """使用 weak-label classifier 预测候选窗口相关性。

    参数:
        candidate_list: 需要预测的候选窗口。
        classifier: train_classifier() 得到的分类器。
        batch_size: SciBERT embedding 批大小。
        model_path: SciBERT 模型路径。

    返回:
        增加 scibert_label 和 scibert_confidence 的候选窗口列表。
    """
    texts = [candidate["text"] for candidate in candidate_list]
    x = embed_texts(texts, batch_size=batch_size, model_path=model_path)
    probabilities = classifier.predict_proba(x)

    new_list: list[dict[str, Any]] = []
    for candidate, probability in zip(candidate_list, probabilities, strict=True):
        relevant_probability = float(probability[1])
        updated = dict(candidate)
        updated["scibert_label"] = "relevant" if relevant_probability >= 0.5 else "irrelevant"
        updated["scibert_confidence"] = relevant_probability
        updated["scibert_model"] = model_path
        new_list.append(updated)
    return new_list


def main() -> None:
    """命令行入口，用于单独测试 SciBERT 候选窗口筛选。"""
    parser = argparse.ArgumentParser(description="Run SciBERT candidate filtering.")
    parser.add_argument("--candidates", type=Path, required=True, help="Candidate windows JSON.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output JSON path. Defaults to <candidate stem>_scibert.json.",
    )
    parser.add_argument("--batch-size", type=int, default=8, help="SciBERT embedding batch size.")
    parser.add_argument(
        "--method",
        choices=["weak-classifier", "similarity"],
        default="weak-classifier",
        help="SciBERT filtering method.",
    )
    parser.add_argument(
        "--similarity-threshold",
        type=float,
        default=0.65,
        help="Cosine similarity threshold for --method similarity.",
    )
    parser.add_argument(
        "--model-path",
        default=MODEL_NAME,
        help="Hugging Face model name or local SciBERT model directory.",
    )
    args = parser.parse_args()

    candidate_list = load_candidates(args.candidates)
    if args.method == "similarity":
        train_candidate_list = []
        metrics = {"validation_accuracy": float("nan")}
        new_list = predict_candidates_by_similarity(
            candidate_list,
            batch_size=args.batch_size,
            model_path=args.model_path,
            threshold=args.similarity_threshold,
        )
    else:
        train_candidate_list = select_training_candidates(candidate_list)
        if len(train_candidate_list) < 2:
            raise ValueError("Not enough relevant/irrelevant weak labels to train SciBERT filter.")

        classifier, metrics = train_classifier(train_candidate_list, model_path=args.model_path)
        new_list = predict_candidates(
            candidate_list,
            classifier,
            batch_size=args.batch_size,
            model_path=args.model_path,
        )

    out_path = args.out or args.candidates.with_name(f"{args.candidates.stem}_scibert.json")
    out_path.write_text(json.dumps(new_list, indent=2, ensure_ascii=False), encoding="utf-8")

    counts: dict[str, int] = {}
    for candidate in new_list:
        label = candidate["scibert_label"]
        counts[label] = counts.get(label, 0) + 1

    print(f"Input: {args.candidates}")
    print(f"Method: {args.method}")
    print(f"Training candidates: {len(train_candidate_list)}")
    print(f"Validation accuracy: {metrics['validation_accuracy']}")
    print(f"SciBERT relevant: {counts.get('relevant', 0)}")
    print(f"SciBERT irrelevant: {counts.get('irrelevant', 0)}")
    print(f"Output: {out_path}")


if __name__ == "__main__":
    main()
