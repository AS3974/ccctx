"""Generate and maintain module-level wiki pages.

Search answers narrow questions well, but "what does this module do" is not
written down in any single chunk. So we write it down — from the symbols and
the import edges we already extracted.
"""

from collections import defaultdict

from db import connect
from embedder import embed_documents
from llm import generate

MIN_SYMBOLS = 10        # below this, a page is not worth generating
MAX_SYMBOLS_IN_PROMPT = 40

SYSTEM = (
    "You document code modules for other engineers. You are given a module's "
    "symbol list and its imports — nothing else. Write only what those facts "
    "support. Never invent behaviour you cannot see. Be concise and concrete."
)

TEMPLATE = """Module: {module} ({repo})

Symbols defined here ({n_total} total, showing {n_shown}):
{symbols}

Modules and packages it imports:
{imports}

Write a short page with exactly these three sections:

## Purpose
Two or three sentences on what this module is for, inferred from its symbols.

## Key symbols
Four to six bullets, each naming a real symbol from the list above and saying
what it does in one line.

## Dependencies
Two or three sentences on what it relies on, based on the imports.

No preamble, no closing remarks. Start with "## Purpose"."""


def _module_of(path: str) -> str:
    parts = path.rsplit("/", 1)
    return parts[0] if len(parts) == 2 else "(root)"


def build_wiki(repo: str, only_stale: bool = False) -> dict:
    with connect() as conn:
        row = conn.execute("SELECT id FROM repos WHERE name=%s", (repo,)).fetchone()
        if not row:
            raise ValueError(f"repo not registered: {repo}")
        repo_id = row[0]

        rows = conn.execute(
            """SELECT s.id, s.name, s.kind, f.path, s.start_line, s.end_line, s.commit_sha
               FROM symbols s JOIN files f ON f.id = s.file_id
               WHERE s.repo_id = %s AND s.name IS NOT NULL
               ORDER BY f.path, s.start_line""",
            (repo_id,),
        ).fetchall()

        imports = defaultdict(set)
        for path, module in conn.execute(
            """SELECT f.path, i.module FROM imports i
               JOIN files f ON f.id = i.from_file WHERE i.repo_id = %s""",
            (repo_id,),
        ).fetchall():
            imports[_module_of(path)].add(module[:80])

        stale_slugs = set()
        if only_stale:
            stale_slugs = {
                s for (s,) in conn.execute(
                    "SELECT slug FROM wiki_pages WHERE repo_id=%s AND stale", (repo_id,)
                ).fetchall()
            }

    modules = defaultdict(list)
    for sid, name, kind, path, a, b, sha in rows:
        modules[_module_of(path)].append((sid, name, kind, a, b, sha))

    built, skipped = 0, 0
    for module, syms in sorted(modules.items()):
        if len(syms) < MIN_SYMBOLS:
            skipped += 1
            continue

        slug = f"{repo}/{module}"
        if only_stale and slug not in stale_slugs:
            continue

        shown = syms[:MAX_SYMBOLS_IN_PROMPT]
        symbol_lines = "\n".join(f"- {n} ({k}) lines {a}-{b}" for _, n, k, a, b, _ in shown)
        import_lines = "\n".join(f"- {m}" for m in sorted(imports.get(module, ()))[:25]) or "- (none detected)"

        body = generate(
            TEMPLATE.format(
                module=module, repo=repo, n_total=len(syms), n_shown=len(shown),
                symbols=symbol_lines, imports=import_lines,
            ),
            system=SYSTEM,
        )

        with connect() as conn:
            page_id = conn.execute(
                """INSERT INTO wiki_pages (repo_id, slug, module, title, body, stale, built_at)
                   VALUES (%s,%s,%s,%s,%s,false, now())
                   ON CONFLICT (repo_id, slug) DO UPDATE
                   SET body = EXCLUDED.body, stale = false,
                       built_at = now(), embedding = NULL
                   RETURNING id""",
                (repo_id, slug, module, module, body),
            ).fetchone()[0]

            conn.execute("DELETE FROM wiki_citations WHERE page_id = %s", (page_id,))
            conn.cursor().executemany(
                "INSERT INTO wiki_citations (page_id, symbol_id, commit_sha) VALUES (%s,%s,%s)",
                [(page_id, sid, sha) for sid, _, _, _, _, sha in shown],
            )

        built += 1
        print(f"  built {slug}")

    return {"built": built, "skipped_small": skipped}


def mark_stale(repo: str) -> int:
    """Flag pages whose cited symbols have moved on from the SHA they cited."""
    with connect() as conn:
        n = conn.execute(
            """UPDATE wiki_pages p SET stale = true
               WHERE p.repo_id = (SELECT id FROM repos WHERE name = %s)
                 AND (
                   EXISTS (
                     SELECT 1 FROM wiki_citations c
                     JOIN symbols s ON s.id = c.symbol_id
                     WHERE c.page_id = p.id AND s.commit_sha IS DISTINCT FROM c.commit_sha
                   )
                   OR EXISTS (
                     SELECT 1 FROM wiki_citations c
                     WHERE c.page_id = p.id
                       AND NOT EXISTS (SELECT 1 FROM symbols s WHERE s.id = c.symbol_id)
                   )
                    OR EXISTS (
                     SELECT 1 FROM wiki_citations c
                     WHERE c.page_id = p.id
                       AND (c.symbol_id IS NULL
                            OR NOT EXISTS (SELECT 1 FROM symbols s WHERE s.id = c.symbol_id))
                   )
                 )""",
            (repo,),
        ).rowcount
    return n


def embed_pages() -> int:
    """Embed wiki pages so they rank alongside code in search."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, slug, body FROM wiki_pages WHERE embedding IS NULL"
        ).fetchall()
        if not rows:
            return 0
        vectors = embed_documents([f"module {slug}\n{body}" for _, slug, body in rows])
        conn.cursor().executemany(
            "UPDATE wiki_pages SET embedding = %s WHERE id = %s",
            [(str(v), rid) for v, (rid, *_) in zip(vectors, rows)],
        )
    return len(rows)


def list_pages(repo: str | None = None) -> list[dict]:
    sql = """SELECT p.slug, p.stale, p.built_at,
                    (SELECT count(*) FROM wiki_citations c WHERE c.page_id = p.id)
             FROM wiki_pages p JOIN repos r ON r.id = p.repo_id {flt}
             ORDER BY p.slug"""
    with connect() as conn:
        if repo:
            rows = conn.execute(sql.format(flt="WHERE r.name = %s"), (repo,)).fetchall()
        else:
            rows = conn.execute(sql.format(flt="")).fetchall()
    return [{"slug": s, "stale": st, "built": b, "citations": c} for s, st, b, c in rows]


def show_page(slug: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT slug, body, stale, built_at FROM wiki_pages WHERE slug = %s", (slug,)
        ).fetchone()
    if not row:
        return None
    return {"slug": row[0], "body": row[1], "stale": row[2], "built": row[3]}


def page_citations(slug: str) -> list[dict]:
    """Every citation, and whether it still resolves to a live symbol."""
    with connect() as conn:
        rows = conn.execute(
            """SELECT c.symbol_id, s.name, s.kind, f.path, s.start_line
               FROM wiki_citations c
               JOIN wiki_pages p ON p.id = c.page_id
               LEFT JOIN symbols s ON s.id = c.symbol_id
               LEFT JOIN files f   ON f.id = s.file_id
               WHERE p.slug = %s
               ORDER BY f.path, s.start_line""",
            (slug,),
        ).fetchall()
    return [
        {"symbol_id": sid, "name": n, "kind": k, "path": p, "line": ln,
         "resolves": n is not None}
        for sid, n, k, p, ln in rows
    ]
