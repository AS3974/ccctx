"""Measure retrieval quality against a gold set.

Without this, every tuning decision is three queries and a feeling. With it,
a change either moves recall@10 or it does not.
"""

import json
from pathlib import Path

import hybrid


def load_gold(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["questions"] if isinstance(data, dict) else data


def evaluate(gold_path: str, k: int = 10, use_feedback: bool = True,
             rerank: bool = False, mode: str = "hybrid") -> dict:
    gold = load_gold(gold_path)
    hits_at_k = 0
    misses = []

    for item in gold:
        question = item["question"]
        expected = item["expect_path"]
        repo = item.get("repo")

        results = hybrid.search(question, limit=k, repo=repo, mode=mode,
                                rerank=rerank, use_feedback=use_feedback)
        paths = [r["path"] for r in results]

        if any(expected in p for p in paths):
            hits_at_k += 1
        else:
            misses.append({"question": question, "expected": expected,
                           "got": paths[:3]})

    total = len(gold)
    return {
        "questions": total,
        "hits": hits_at_k,
        f"recall@{k}": round(hits_at_k / total, 3) if total else 0.0,
        "misses": misses,
    }
