"""Extract and query the code graph.

We will not catch everything — dynamic dispatch, reflection, aliased imports
all slip through. A graph that captures most direct calls is still enormously
useful; it just must not be presented as complete.
"""

from pathlib import Path

from tree_sitter_language_pack import get_parser

from db import connect

CALL_NODES = {"python": "call", "go": "call_expression",
              "javascript": "call_expression", "typescript": "call_expression"}

IMPORT_NODES = {
    "python": ("import_statement", "import_from_statement"),
    "go": ("import_spec",),
    "javascript": ("import_statement",),
    "typescript": ("import_statement",),
}


def _callee_name(node, language: str) -> str | None:
    """The function being called, ignoring the receiver (obj.method -> method)."""
    fn = node.child_by_field_name("function")
    if fn is None and node.children:
        fn = node.children[0]
    if fn is None:
        return None

    if fn.type in ("attribute", "selector_expression", "member_expression"):
        last = fn.children[-1]
        return last.text.decode("utf-8", "replace")
    if fn.type == "identifier":
        return fn.text.decode("utf-8", "replace")
    return None


def _walk_calls(node, language, out):
    if node.type == CALL_NODES.get(language):
        name = _callee_name(node, language)
        if name:
            out.append((name, node.start_point[0] + 1))
    for c in node.children:
        _walk_calls(c, language, out)


def _walk_imports(node, language, out):
    if node.type in IMPORT_NODES.get(language, ()):
        text = node.text.decode("utf-8", "replace").strip().strip('"')
        out.append(text)
    for c in node.children:
        _walk_imports(c, language, out)


def build_graph(repo: str) -> dict:
    """Parse every indexed file again, this time for edges."""
    with connect() as conn:
        row = conn.execute("SELECT id, path FROM repos WHERE name=%s", (repo,)).fetchone()
        if not row:
            raise ValueError(f"repo not registered: {repo}")
        repo_id, repo_path = row[0], Path(row[1])

        conn.execute("DELETE FROM calls   WHERE repo_id=%s", (repo_id,))
        conn.execute("DELETE FROM imports WHERE repo_id=%s", (repo_id,))

        files = conn.execute(
            "SELECT id, path, language FROM files WHERE repo_id=%s", (repo_id,)
        ).fetchall()

        # name -> symbol id, for resolving calls. Ambiguous names keep the first.
        defs = {}
        for sid, nm in conn.execute(
            "SELECT id, name FROM symbols WHERE repo_id=%s AND name IS NOT NULL", (repo_id,)
        ).fetchall():
            defs.setdefault(nm, sid)

        n_calls = n_imports = 0

        for file_id, rel, language in files:
            if language not in CALL_NODES:
                continue
            fpath = repo_path / rel
            try:
                source = fpath.read_bytes()
            except Exception:
                continue

            tree = get_parser(language).parse(source)

            mods = []
            _walk_imports(tree.root_node, language, mods)
            if mods:
                conn.cursor().executemany(
                    "INSERT INTO imports (repo_id, from_file, module) VALUES (%s,%s,%s)",
                    [(repo_id, file_id, m[:500]) for m in mods],
                )
                n_imports += len(mods)

            # attribute each call to the symbol whose line range contains it
            symbols = conn.execute(
                """SELECT id, start_line, end_line FROM symbols
                   WHERE file_id=%s AND name IS NOT NULL
                   ORDER BY (end_line - start_line)""",
                (file_id,),
            ).fetchall()
            if not symbols:
                continue

            found = []
            _walk_calls(tree.root_node, language, found)

            rows = []
            for name, line in found:
                owner = next(
                    (sid for sid, a, b in symbols if a <= line <= b), None
                )
                if owner is None:
                    continue
                callee = defs.get(name)
                if callee == owner:
                    continue  # ignore self-recursion
                rows.append((repo_id, owner, name, callee))

            if rows:
                conn.cursor().executemany(
                    """INSERT INTO calls (repo_id, caller_id, callee_name, callee_id)
                       VALUES (%s,%s,%s,%s)""",
                    rows,
                )
                n_calls += len(rows)

    return {"calls": n_calls, "imports": n_imports}


def _resolve(conn, name: str, repo: str | None):
    sql = """SELECT s.id, s.name, s.kind, f.path, s.start_line, s.end_line
             FROM symbols s JOIN files f ON f.id=s.file_id JOIN repos r ON r.id=s.repo_id
             WHERE s.name = %s {flt} ORDER BY s.id LIMIT 5"""
    if repo:
        return conn.execute(sql.format(flt="AND r.name=%s"), (name, repo)).fetchall()
    return conn.execute(sql.format(flt=""), (name,)).fetchall()


def callers(name: str, repo: str | None = None) -> list[dict]:
    """Which symbols call this one."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT DISTINCT s.name, s.kind, f.path, s.start_line, s.end_line, r.name
               FROM calls c
               JOIN symbols s ON s.id = c.caller_id
               JOIN files f   ON f.id = s.file_id
               JOIN repos r   ON r.id = s.repo_id
               WHERE c.callee_name = %s {flt}
               ORDER BY f.path, s.start_line""".format(
                flt="AND r.name = %s" if repo else ""
            ),
            (name, repo) if repo else (name,),
        ).fetchall()
    return [{"name": n, "kind": k, "path": p, "start": a, "end": b, "repo": rp}
            for n, k, p, a, b, rp in rows]


def calls_from(name: str, repo: str | None = None) -> list[dict]:
    """What this symbol calls."""
    with connect() as conn:
        targets = _resolve(conn, name, repo)
        if not targets:
            return []
        ids = [t[0] for t in targets]
        rows = conn.execute(
            """SELECT DISTINCT c.callee_name, c.callee_id IS NOT NULL
               FROM calls c WHERE c.caller_id = ANY(%s)
               ORDER BY c.callee_name""",
            (ids,),
        ).fetchall()
    return [{"name": n, "resolved": r} for n, r in rows]


def impact(name: str, depth: int = 3, repo: str | None = None) -> list[dict]:
    """Blast radius: everything that could be affected, with hop distance."""
    sql = """
        WITH RECURSIVE up(id, hops) AS (
            SELECT c.caller_id, 1
            FROM calls c
            WHERE c.callee_name = %s
          UNION
            SELECT c.caller_id, u.hops + 1
            FROM up u
            JOIN symbols s ON s.id = u.id
            JOIN calls c   ON c.callee_name = s.name
            WHERE u.hops < %s
        )
        SELECT s.name, s.kind, f.path, s.start_line, r.name, min(up.hops)
        FROM up
        JOIN symbols s ON s.id = up.id
        JOIN files f   ON f.id = s.file_id
        JOIN repos r   ON r.id = s.repo_id
        {flt}
        GROUP BY s.name, s.kind, f.path, s.start_line, r.name
        ORDER BY min(up.hops), f.path
    """
    with connect() as conn:
        if repo:
            rows = conn.execute(sql.format(flt="WHERE r.name = %s"),
                                (name, depth, repo)).fetchall()
        else:
            rows = conn.execute(sql.format(flt=""), (name, depth)).fetchall()
    return [{"name": n, "kind": k, "path": p, "line": ln, "repo": rp, "hops": h}
            for n, k, p, ln, rp, h in rows]
