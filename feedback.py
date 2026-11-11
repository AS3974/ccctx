"""Learn from which results actually turned out to be useful.

Returning a result and a result helping are different things. We record the
difference and let it nudge ranking — but only nudge. Feedback loops in
search eat themselves: popular results get boosted, so they get shown more,
so they get used more, until search only ever returns the same five things.
Hence a hard cap, and decay so old lessons fade.
"""

import math

from db import connect

MAX_BOOST = 0.20        # at most +20%, never enough to overrule relevance
HALF_LIFE_DAYS = 30.0   # a use is worth half as much after a month
SATURATION = 5.0        # uses needed to approach the cap


def mark_used(symbol_id: int | None = None, page_id: int | None = None,
              query: str | None = None, run_id: int | None = None) -> None:
    """Record that a returned result was actually used."""
    if symbol_id is None and page_id is None:
        return
    with connect() as conn:
        conn.execute(
            """INSERT INTO feedback (symbol_id, page_id, run_id, query)
               VALUES (%s,%s,%s,%s)""",
            (symbol_id, page_id, run_id, query),
        )


def boost_factors(ids: list[int]) -> dict[int, float]:
    """Return {hit_id: multiplier} in [1.0, 1.20].

    Positive ids are symbols, negative ids are wiki pages — the same
    convention hybrid.py uses.
    """
    if not ids:
        return {}

    sym_ids = [i for i in ids if i > 0]
    page_ids = [-i for i in ids if i < 0]
    weights: dict[int, float] = {}

    with connect() as conn:
        if sym_ids:
            rows = conn.execute(
                """SELECT symbol_id,
                          EXTRACT(EPOCH FROM (now() - created_at)) / 86400.0
                   FROM feedback
                   WHERE used AND symbol_id = ANY(%s)""",
                (sym_ids,),
            ).fetchall()
            for sid, age_days in rows:
                decayed = 0.5 ** (float(age_days) / HALF_LIFE_DAYS)
                weights[sid] = weights.get(sid, 0.0) + decayed

        if page_ids:
            rows = conn.execute(
                """SELECT page_id,
                          EXTRACT(EPOCH FROM (now() - created_at)) / 86400.0
                   FROM feedback
                   WHERE used AND page_id = ANY(%s)""",
                (page_ids,),
            ).fetchall()
            for pid, age_days in rows:
                decayed = 0.5 ** (float(age_days) / HALF_LIFE_DAYS)
                weights[-pid] = weights.get(-pid, 0.0) + decayed

    # saturating curve: each extra use matters less, and the cap is never passed
    return {
        hid: 1.0 + MAX_BOOST * (1.0 - math.exp(-w / SATURATION))
        for hid, w in weights.items()
    }


def list_feedback(repo: str | None = None, limit: int = 30) -> list[dict]:
    sql = """SELECT fb.id, s.name, f.path, fb.query, fb.created_at,
                    EXTRACT(EPOCH FROM (now() - fb.created_at)) / 86400.0
             FROM feedback fb
             LEFT JOIN symbols s ON s.id = fb.symbol_id
             LEFT JOIN files f   ON f.id = s.file_id
             LEFT JOIN repos r   ON r.id = s.repo_id
             {flt}
             ORDER BY fb.created_at DESC LIMIT %s"""
    with connect() as conn:
        if repo:
            rows = conn.execute(sql.format(flt="WHERE r.name = %s"), (repo, limit)).fetchall()
        else:
            rows = conn.execute(sql.format(flt=""), (limit,)).fetchall()
    return [
        {"id": i, "name": n, "path": p, "query": q, "at": t,
         "weight": round(0.5 ** (float(age) / HALF_LIFE_DAYS), 3)}
        for i, n, p, q, t, age in rows
    ]
