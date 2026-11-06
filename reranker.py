"""Cross-encoder reranking.

The bi-encoder embeds query and code separately, so it can scan everything
but judges bluntly. A cross-encoder reads query and code *together* in one
pass — far more accurate, far too slow for the whole table. So: retrieve
wide and cheap, rerank narrow and precise.
"""

from functools import lru_cache

MODEL_NAME = "BAAI/bge-reranker-base"
SCORE_FLOOR = 0.05       # cross-encoder scores separate cleanly around zero
MAX_CHARS = 2000        # truncate long chunks; the model has a 512-token window


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import CrossEncoder

    return CrossEncoder(MODEL_NAME, max_length=512)


def rerank(query: str, hits: list[dict], limit: int = 10) -> list[dict]:
    """Re-score candidates against the query and keep the best."""
    if not hits:
        return []

    pairs = [
        (query, f"{h['kind']} {h['name'] or ''} in {h['path']}\n{h['code'][:MAX_CHARS]}")
        for h in hits
    ]
    scores = _model().predict(pairs)

    scored = []
    for h, s in zip(hits, scores):
        item = dict(h)
        item["rerank_score"] = round(float(s), 3)
        scored.append(item)

    scored.sort(key=lambda x: x["rerank_score"], reverse=True)
    return [x for x in scored if x["rerank_score"] >= SCORE_FLOOR][:limit]
