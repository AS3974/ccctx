"""Walk a registered repo, chunk its files, store symbols."""

import subprocess
import time
from pathlib import Path

import pathspec

from chunker import chunk_source, detect_language
from db import connect

MAX_FILE_BYTES = 1_000_000  # raise if a real source file gets skipped

SKIP_DIRS = {
    ".git", "node_modules", "vendor", "__pycache__", ".venv", "venv",
    "dist", "build", "target", ".tox", ".mypy_cache", ".pytest_cache",
    "site-packages", ".idea", ".vscode",
}


def _git_sha(repo_path: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_path, capture_output=True, text=True, timeout=10,
        )
        return out.stdout.strip() or None
    except Exception:
        return None


def _gitignore(repo_path: Path):
    f = repo_path / ".gitignore"
    if not f.exists():
        return None
    try:
        return pathspec.PathSpec.from_lines("gitwildmatch", f.read_text(errors="replace").splitlines())
    except Exception:
        return None


def _is_binary(path: Path) -> bool:
    try:
        return b"\0" in path.open("rb").read(4096)
    except Exception:
        return True


def ingest_repo(name: str, limit: int | None = None) -> dict:
    with connect() as conn:
        row = conn.execute("SELECT id, path FROM repos WHERE name = %s", (name,)).fetchone()
    if not row:
        raise ValueError(f"repo not registered: {name}")
    repo_id, repo_path = row[0], Path(row[1])

    started = time.time()
    sha = _git_sha(repo_path)
    spec = _gitignore(repo_path)

    stats = {"scanned": 0, "ignored": 0, "binary": 0, "too_large": 0,
             "no_language": 0, "symbols": 0, "fallback_files": 0, "skipped_names": []}

    with connect() as conn:
        # full re-index of this repo; incremental arrives in Step 5
        conn.execute("DELETE FROM files WHERE repo_id = %s", (repo_id,))

        for path in sorted(repo_path.rglob("*")):
            if not path.is_file():
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue

            rel = path.relative_to(repo_path).as_posix()

            if spec and spec.match_file(rel):
                stats["ignored"] += 1
                continue

            language = detect_language(path)
            if language is None:
                stats["no_language"] += 1
                continue

            size = path.stat().st_size
            if size > MAX_FILE_BYTES:
                stats["too_large"] += 1
                stats["skipped_names"].append(f"{rel} ({size // 1024}KB)")
                continue

            if _is_binary(path):
                stats["binary"] += 1
                continue

            try:
                source = path.read_text(encoding="utf-8", errors="replace")
            except Exception:
                stats["binary"] += 1
                continue

            chunks, parsed = chunk_source(source, language)
            if not chunks:
                continue
            if not parsed:
                stats["fallback_files"] += 1

            file_id = conn.execute(
                """INSERT INTO files (repo_id, path, language, commit_sha)
                   VALUES (%s, %s, %s, %s) RETURNING id""",
                (repo_id, rel, language, sha),
            ).fetchone()[0]

            conn.cursor().executemany(
                """INSERT INTO symbols
                   (file_id, repo_id, name, kind, language, start_line, end_line, code, commit_sha)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                [
                    (file_id, repo_id, c["name"], c["kind"], language,
                     c["start_line"], c["end_line"], c["code"], sha)
                    for c in chunks
                ],
            )

            stats["scanned"] += 1
            stats["symbols"] += len(chunks)

            if limit and stats["scanned"] >= limit:
                break

        conn.execute(
            "UPDATE repos SET last_commit_sha = %s, indexed_at = now() WHERE id = %s",
            (sha, repo_id),
        )

    stats["seconds"] = round(time.time() - started, 1)
    return stats


def stats_by_language(repo: str | None = None) -> list[dict]:
    sql = """SELECT s.language, s.kind, count(*)
             FROM symbols s JOIN repos r ON r.id = s.repo_id
             {where}
             GROUP BY s.language, s.kind ORDER BY s.language, count(*) DESC"""
    with connect() as conn:
        if repo:
            rows = conn.execute(sql.format(where="WHERE r.name = %s"), (repo,)).fetchall()
        else:
            rows = conn.execute(sql.format(where="")).fetchall()
    return [{"language": a, "kind": b, "count": c} for a, b, c in rows]


def sample_symbols(repo: str, limit: int = 5) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT s.name, s.kind, f.path, s.start_line, s.end_line
               FROM symbols s
               JOIN files f ON f.id = s.file_id
               JOIN repos r ON r.id = s.repo_id
               WHERE r.name = %s AND s.name IS NOT NULL
               ORDER BY random() LIMIT %s""",
            (repo, limit),
        ).fetchall()
    return [{"name": n, "kind": k, "path": p, "start": a, "end": b} for n, k, p, a, b in rows]
