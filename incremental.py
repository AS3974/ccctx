"""Incremental re-indexing: only touch what changed.

A stale index is worse than no index, because you cannot tell when to trust
it. But a full re-ingest is slow enough that you stop doing it. So: compare
each file's content hash against what we stored, and re-parse only the
differences. Deleted files take their symbols with them.
"""

import hashlib
import subprocess
import time
from pathlib import Path

import pathspec

from chunker import chunk_source, detect_language
from db import connect
from ingest import MAX_FILE_BYTES, SKIP_DIRS, _is_binary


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
        return pathspec.PathSpec.from_lines(
            "gitwildmatch", f.read_text(errors="replace").splitlines()
        )
    except Exception:
        return None


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _scan_worktree(repo_path: Path, spec) -> dict[str, tuple[str, str, str]]:
    """Return {relative_path: (language, content_hash, source)} for indexable files."""
    found = {}
    for path in sorted(repo_path.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue

        rel = path.relative_to(repo_path).as_posix()
        if spec and spec.match_file(rel):
            continue

        language = detect_language(path)
        if language is None:
            continue
        if path.stat().st_size > MAX_FILE_BYTES:
            continue
        if _is_binary(path):
            continue

        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue

        found[rel] = (language, _hash(source), source)
    return found


def _index_file(conn, repo_id, rel, language, content_hash, source, sha) -> int:
    """Replace one file's row and symbols. Returns symbols written."""
    conn.execute("DELETE FROM files WHERE repo_id = %s AND path = %s", (repo_id, rel))

    chunks, _ = chunk_source(source, language)
    if not chunks:
        return 0

    file_id = conn.execute(
        """INSERT INTO files (repo_id, path, language, commit_sha, content_hash)
           VALUES (%s,%s,%s,%s,%s) RETURNING id""",
        (repo_id, rel, language, sha, content_hash),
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
    return len(chunks)


def reingest(name: str, full: bool = False, force: bool = False) -> dict:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, path, last_commit_sha FROM repos WHERE name = %s", (name,)
        ).fetchone()
    if not row:
        raise ValueError(f"repo not registered: {name}")
    repo_id, repo_path, last_sha = row[0], Path(row[1]), row[2]

    started = time.time()
    sha = _git_sha(repo_path)

    if not full and not force and sha and sha == last_sha:
        return {"status": "up-to-date", "sha": sha}

    spec = _gitignore(repo_path)
    worktree = _scan_worktree(repo_path, spec)

    with connect() as conn:
        if full:
            conn.execute("DELETE FROM files WHERE repo_id = %s", (repo_id,))
            stored = {}
        else:
            stored = {
                p: h for p, h in conn.execute(
                    "SELECT path, content_hash FROM files WHERE repo_id = %s", (repo_id,)
                ).fetchall()
            }

        added = [p for p in worktree if p not in stored]
        removed = [p for p in stored if p not in worktree]
        changed = [
            p for p in worktree
            if p in stored and stored[p] != worktree[p][1]
        ]

        # orphaned chunks poison a search index; drop them first
        for rel in removed:
            conn.execute(
                "DELETE FROM files WHERE repo_id = %s AND path = %s", (repo_id, rel)
            )

        symbols = 0
        for rel in added + changed:
            language, content_hash, source = worktree[rel]
            symbols += _index_file(conn, repo_id, rel, language, content_hash, source, sha)

        conn.execute(
            "UPDATE repos SET last_commit_sha = %s, indexed_at = now() WHERE id = %s",
            (sha, repo_id),
        )

    return {
        "status": "full" if full else "incremental",
        "added": len(added),
        "changed": len(changed),
        "removed": len(removed),
        "unchanged": len(worktree) - len(added) - len(changed),
        "symbols": symbols,
        "seconds": round(time.time() - started, 1),
        "sha": sha,
    }
