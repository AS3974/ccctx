"""Episodic log and semantic facts.

Every tool call is recorded raw. That log alone is not much use — by next
week it is thousands of rows with no way to find anything. So it gets
distilled into durable facts, each traceable back to the runs it came from.
Near-duplicates merge rather than accumulating fifty variations of the same
observation.
"""

import json
import re

from db import connect
from embedder import embed_documents, embed_query
from llm import generate

RESULT_CHARS = 1500          # how much of a tool result we keep in the log
MERGE_SIMILARITY = 0.80      # above this, two facts are the same fact

DISTIL_SYSTEM = (
    "You turn a log of code-search queries into durable facts about a codebase. "
    "Only state what the log supports. A fact must be useful to someone opening "
    "this codebase next week — not a record of who asked what."
)

DISTIL_PROMPT = """Below are recent tool calls against the repository "{repo}".

{log}

Extract up to {limit} durable facts about the codebase itself.

Rules:
- A fact describes the code, not the question. Good: "Request dispatch is
  handled by dispatch_request in src/flask/app.py". Bad: "Someone asked about
  routing".
- Skip anything you cannot support from the log.
- subject is a short noun phrase, two to four words.
- confidence is 0.0 to 1.0: how well the log supports the fact.

Return ONLY a JSON array, no prose:
[{{"subject": "...", "fact": "...", "confidence": 0.8}}]"""


def log_run(tool: str, question: str | None, result: str,
            repo: str | None = None, n_results: int | None = None) -> int:
    """Record one tool call. Never raises — logging must not break a query."""
    try:
        with connect() as conn:
            repo_id = None
            if repo:
                row = conn.execute("SELECT id FROM repos WHERE name=%s", (repo,)).fetchone()
                repo_id = row[0] if row else None
            return conn.execute(
                """INSERT INTO runs (repo_id, tool, question, result, n_results)
                   VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                (repo_id, tool, question, (result or "")[:RESULT_CHARS], n_results),
            ).fetchone()[0]
    except Exception:
        return -1


def list_runs(repo: str | None = None, limit: int = 20) -> list[dict]:
    sql = """SELECT r.id, r.tool, r.question, r.n_results, r.created_at, r.consolidated
             FROM runs r LEFT JOIN repos p ON p.id = r.repo_id {flt}
             ORDER BY r.created_at DESC LIMIT %s"""
    with connect() as conn:
        if repo:
            rows = conn.execute(sql.format(flt="WHERE p.name = %s"), (repo, limit)).fetchall()
        else:
            rows = conn.execute(sql.format(flt=""), (limit,)).fetchall()
    return [{"id": i, "tool": t, "question": q, "n": n, "at": a, "done": c}
            for i, t, q, n, a, c in rows]


def _parse_facts(text: str) -> list[dict]:
    """Pull a JSON array out of the model's reply, tolerating stray prose."""
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    out = []
    for d in data:
        if isinstance(d, dict) and d.get("subject") and d.get("fact"):
            out.append({
                "subject": str(d["subject"])[:200],
                "fact": str(d["fact"])[:1000],
                "confidence": float(d.get("confidence", 0.5)),
            })
    return out


def consolidate(repo: str, limit: int = 10) -> dict:
    """Turn unconsolidated runs into facts, merging near-duplicates."""
    with connect() as conn:
        row = conn.execute("SELECT id FROM repos WHERE name=%s", (repo,)).fetchone()
        if not row:
            raise ValueError(f"repo not registered: {repo}")
        repo_id = row[0]

        runs = conn.execute(
            """SELECT id, tool, question, result FROM runs
               WHERE repo_id = %s AND NOT consolidated
               ORDER BY created_at LIMIT 100""",
            (repo_id,),
        ).fetchall()

    if not runs:
        return {"runs": 0, "new": 0, "merged": 0}

    log = "\n\n".join(
        f"[run {rid}] tool={tool}\nquestion: {q}\nresult:\n{(res or '')[:700]}"
        for rid, tool, q, res in runs
    )
    raw = generate(
        DISTIL_PROMPT.format(repo=repo, log=log, limit=limit),
        system=DISTIL_SYSTEM,
    )
    candidates = _parse_facts(raw)
    run_ids = [r[0] for r in runs]

    new = merged = 0
    for c in candidates:
        vec = str(embed_query(f"{c['subject']}: {c['fact']}"))
        with connect() as conn:
            existing = conn.execute(
                """SELECT id, run_ids, confidence, 1 - (embedding <=> %s) AS sim
                   FROM facts
                   WHERE repo_id = %s AND embedding IS NOT NULL
                   ORDER BY embedding <=> %s LIMIT 1""",
                (vec, repo_id, vec),
            ).fetchone()

            if existing and existing[3] >= MERGE_SIMILARITY:
                fid, old_runs, old_conf, _ = existing
                conn.execute(
                    """UPDATE facts
                       SET run_ids = (SELECT array_agg(DISTINCT x)
                                      FROM unnest(%s::int[] || %s::int[]) AS x),
                           confidence = GREATEST(%s, %s),
                           updated_at = now()
                       WHERE id = %s""",
                    (old_runs, run_ids, old_conf, c["confidence"], fid),
                )
                merged += 1
            else:
                conn.execute(
                    """INSERT INTO facts (repo_id, subject, fact, confidence, run_ids, embedding)
                       VALUES (%s,%s,%s,%s,%s,%s)""",
                    (repo_id, c["subject"], c["fact"], c["confidence"], run_ids, vec),
                )
                new += 1

    with connect() as conn:
        conn.execute("UPDATE runs SET consolidated = true WHERE id = ANY(%s)", (run_ids,))

    return {"runs": len(runs), "new": new, "merged": merged}


def list_facts(repo: str | None = None, limit: int = 50) -> list[dict]:
    sql = """SELECT f.subject, f.fact, f.confidence, f.run_ids, f.updated_at
             FROM facts f LEFT JOIN repos r ON r.id = f.repo_id {flt}
             ORDER BY f.confidence DESC, f.updated_at DESC LIMIT %s"""
    with connect() as conn:
        if repo:
            rows = conn.execute(sql.format(flt="WHERE r.name = %s"), (repo, limit)).fetchall()
        else:
            rows = conn.execute(sql.format(flt=""), (limit,)).fetchall()
    return [{"subject": s, "fact": f, "confidence": c, "runs": r, "updated": u}
            for s, f, c, r, u in rows]


def recall(repo: str | None = None, query: str | None = None,
           limit: int = 10) -> dict:
    """What has already been worked out — facts plus recent activity."""
    if query:
        vec = str(embed_query(query))
        sql = """SELECT f.subject, f.fact, f.confidence
                 FROM facts f LEFT JOIN repos r ON r.id = f.repo_id
                 WHERE f.embedding IS NOT NULL {flt}
                 ORDER BY f.embedding <=> %s LIMIT %s"""
        with connect() as conn:
            if repo:
                rows = conn.execute(sql.format(flt="AND r.name = %s"),
                                    (repo, vec, limit)).fetchall()
            else:
                rows = conn.execute(sql.format(flt=""), (vec, limit)).fetchall()
        facts = [{"subject": s, "fact": f, "confidence": c} for s, f, c in rows]
    else:
        facts = [
            {"subject": f["subject"], "fact": f["fact"], "confidence": f["confidence"]}
            for f in list_facts(repo, limit)
        ]

    return {"facts": facts, "recent": list_runs(repo, 5)}


def embed_facts() -> int:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, subject, fact FROM facts WHERE embedding IS NULL"
        ).fetchall()
        if not rows:
            return 0
        vectors = embed_documents([f"{s}: {f}" for _, s, f in rows])
        conn.cursor().executemany(
            "UPDATE facts SET embedding = %s WHERE id = %s",
            [(str(v), rid) for v, (rid, *_) in zip(vectors, rows)],
        )
    return len(rows)
