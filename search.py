"""Embed stored symbols, and search them by meaning."""

from db import connect
from embedder import embed_documents, embed_query, symbol_text

ABSOLUTE_FLOOR = 0.62   # top hit must clear this, or the query has no answer
RELATIVE_WINDOW = 0.10  # keep hits within this much of the top hit


def embed_pending(batch: int = 256) -> int:
    """Embed every symbol that has no vector yet. Returns how many were done."""
    total = 0
    while True:
        with connect() as conn:
            rows = conn.execute(
                """SELECT s.id, s.name, s.kind, f.path, s.code
                   FROM symbols s JOIN files f ON f.id = s.file_id
                   WHERE s.embedding IS NULL
                   LIMIT %s""",
                (batch,),
            ).fetchall()

            if not rows:
                return total

            texts = [symbol_text(n, k, p, c) for _, n, k, p, c in rows]
            vectors = embed_documents(texts)

            conn.cursor().executemany(
                "UPDATE symbols SET embedding = %s WHERE id = %s",
                [(str(v), rid) for v, (rid, *_) in zip(vectors, rows)],
            )
            total += len(rows)
        print(f"  embedded {total}")


def build_index() -> None:
    """HNSW index for fast approximate nearest-neighbour search."""
    with connect() as conn:
        conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_symbols_embedding
               ON symbols USING hnsw (embedding vector_cosine_ops)"""
        )


def search(query: str, limit: int = 10, repo: str | None = None) -> list[dict]:
    """Semantic search. Results below the similarity floor are discarded."""
    qvec = str(embed_query(query))

    sql = """
        SELECT s.name, s.kind, f.path, s.start_line, s.end_line, s.code,
               r.name AS repo, 1 - (s.embedding <=> %s) AS similarity
        FROM symbols s
        JOIN files f ON f.id = s.file_id
        JOIN repos r ON r.id = s.repo_id
        WHERE s.embedding IS NOT NULL
        {repo_filter}
        ORDER BY s.embedding <=> %s
        LIMIT %s
    """
    if repo:
        sql = sql.format(repo_filter="AND r.name = %s")
        params = (qvec, repo, qvec, limit)
    else:
        sql = sql.format(repo_filter="")
        params = (qvec, qvec, limit)

    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()

        hits = [
        {
            "name": n, "kind": k, "path": p, "start": a, "end": b,
            "code": c, "repo": rp, "score": round(sim, 3),
        }
        for n, k, p, a, b, c, rp, sim in rows
    ]
    if not hits or hits[0]["score"] < ABSOLUTE_FLOOR:
        return []
    cutoff = hits[0]["score"] - RELATIVE_WINDOW
    return [h for h in hits if h["score"] >= cutoff]
