"""Core repo registry logic. No CLI, no MCP — plain functions."""
from pathlib import Path

from db import connect


def add_repo(path: str, name: str) -> dict:
    """Register a local directory as an indexable repository."""
    resolved = Path(path).expanduser().resolve()
    if not resolved.is_dir():
        raise ValueError(f"not a directory: {resolved}")

    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO repos (name, path) VALUES (%s, %s)
            ON CONFLICT (name) DO UPDATE SET path = EXCLUDED.path
            RETURNING id, name, path
            """,
            (name, str(resolved)),
        ).fetchone()

    return {"id": row[0], "name": row[1], "path": row[2]}


def list_repos() -> list[dict]:
    """All registered repos with file and symbol counts."""
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT r.name,
                   r.path,
                   (SELECT count(*) FROM files   f WHERE f.repo_id = r.id),
                   (SELECT count(*) FROM symbols s WHERE s.repo_id = r.id),
                   r.last_commit_sha
            FROM repos r
            ORDER BY r.name
            """
        ).fetchall()

    return [
        {"name": n, "path": p, "files": f, "symbols": s, "sha": sha}
        for n, p, f, s, sha in rows
    ]
