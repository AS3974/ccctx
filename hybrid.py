"""Hybrid search: vector + keyword, fused by reciprocal rank.

RRF discards both scoring scales and keeps only rank position, so the two
methods can be combined without pretending their scores are comparable.
"""

from db import connect
from embedder import embed_query

RRF_K = 60            # standard constant; damps the influence of top ranks
CANDIDATES = 50       # how many each method contributes before fusion
NAME_BOOST = 0.015    # nudge for an exact symbol-name match (the definition)
WIKI_BOOST = 0.002   # a module page is the better answer to a module-level question

def _vector_candidates(conn, query: str, repo: str | None) -> list[tuple]:
    qvec = str(embed_query(query))
    sql = """
        SELECT s.id
        FROM symbols s
        JOIN repos r ON r.id = s.repo_id
        WHERE s.embedding IS NOT NULL {flt}
        ORDER BY s.embedding <=> %s
        LIMIT %s
    """
    if repo:
        rows = conn.execute(sql.format(flt="AND r.name = %s"), (repo, qvec, CANDIDATES))
    else:
        rows = conn.execute(sql.format(flt=""), (qvec, CANDIDATES))
    return [r[0] for r in rows.fetchall()]


def _text_candidates(conn, query: str, repo: str | None) -> list[int]:
    sql = """
        SELECT s.id
        FROM symbols s
        JOIN repos r ON r.id = s.repo_id
        WHERE s.tsv @@ plainto_tsquery('english', %s) {flt}
        ORDER BY ts_rank(s.tsv, plainto_tsquery('english', %s)) DESC
        LIMIT %s
    """
    if repo:
        rows = conn.execute(sql.format(flt="AND r.name = %s"), (query, repo, query, CANDIDATES))
    else:
        rows = conn.execute(sql.format(flt=""), (query, query, CANDIDATES))
    return [r[0] for r in rows.fetchall()]

def _wiki_candidates(conn, query: str, repo: str | None) -> list[int]:
    """Wiki page ids, returned as negative numbers so they can't collide with symbol ids."""
    qvec = str(embed_query(query))
    sql = """SELECT p.id FROM wiki_pages p
             JOIN repos r ON r.id = p.repo_id
             WHERE p.embedding IS NOT NULL {flt}
             ORDER BY p.embedding <=> %s LIMIT %s"""
    if repo:
        rows = conn.execute(sql.format(flt="AND r.name = %s"), (repo, qvec, 10))
    else:
        rows = conn.execute(sql.format(flt=""), (qvec, 10))
    return [-r[0] for r in rows.fetchall()]


def _rrf(ranked_lists: list[list[int]]) -> dict[int, float]:
    scores: dict[int, float] = {}
    for ids in ranked_lists:
        for rank, sid in enumerate(ids, start=1):
            scores[sid] = scores.get(sid, 0.0) + 1.0 / (RRF_K + rank)
    return scores


def _hydrate(conn, ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}

    page_ids = [-i for i in ids if i < 0]
    sym_ids = [i for i in ids if i > 0]
    result: dict[int, dict] = {}

    if page_ids:
        for pid, slug, body in conn.execute(
            "SELECT id, slug, body FROM wiki_pages WHERE id = ANY(%s)", (page_ids,)
        ).fetchall():
            result[-pid] = {"id": -pid, "name": slug, "kind": "wiki",
                            "path": slug, "start": 0, "end": 0,
                            "code": body, "repo": slug.split("/")[0]}

    if sym_ids:
        rows = conn.execute(
            """SELECT s.id, s.name, s.kind, f.path, s.start_line, s.end_line,
                      s.code, r.name
               FROM symbols s
               JOIN files f ON f.id = s.file_id
               JOIN repos r ON r.id = s.repo_id
               WHERE s.id = ANY(%s)""",
            (sym_ids,),
        ).fetchall()
        for i, n, k, p, a, b, c, rp in rows:
            result[i] = {"id": i, "name": n, "kind": k, "path": p,
                         "start": a, "end": b, "code": c, "repo": rp}

    return result


def search(query: str, limit: int = 10, repo: str | None = None,
           mode: str = "hybrid", rerank: bool = False, use_feedback: bool = True) -> list[dict]:
    with connect() as conn:
        lists = []
        if mode in ("vector", "hybrid"):
            lists.append(_vector_candidates(conn, query, repo))
            lists.append(_wiki_candidates(conn, query, repo))
        if mode in ("text", "hybrid"):
            lists.append(_text_candidates(conn, query, repo))

        scores = _rrf(lists)
        if not scores:
            return []

        items = _hydrate(conn, list(scores.keys()))

    # exact name match is almost always the definition the reader wanted
    needle = query.strip().lower()
    for sid, item in items.items():
        if item["name"] and item["name"].lower() == needle:
            scores[sid] += NAME_BOOST
        if item["kind"] == "wiki":
            scores[sid] += WIKI_BOOST
        if use_feedback:
            from feedback import boost_factors
            for sid, factor in boost_factors(list(scores.keys())).items():
                scores[sid] *= factor

    MAX_WIKI = 2
    pool = limit * 5 if rerank else limit * 3
    ordered = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:pool]

    out, n_wiki = [], 0
    for sid, score in ordered:
        item = dict(items[sid])
        if item["kind"] == "wiki":
            if n_wiki >= MAX_WIKI:
                continue
            n_wiki += 1
        item["score"] = round(score, 4)
        out.append(item)
        if not rerank and len(out) >= limit:
            break
    if rerank:
        from reranker import rerank as rerank_hits
        reranked = rerank_hits(query, out, len(out))
        for h in reranked:
            h["score"] = round(h["score"] + 0.02 * h["rerank_score"], 4)
        reranked.sort(key=lambda x: x["score"], reverse=True)
        return reranked[:limit]
    return out[:limit]