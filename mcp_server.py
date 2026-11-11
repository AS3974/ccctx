"""ccctx as an MCP server.

The client starts this as a child process and talks over stdin/stdout, so
there is no port, no listener and no auth. Tool descriptions are effectively
prompts: the model decides which tool to reach for by reading them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from mcp.server.mcpserver import MCPServer

import graph as graph_core
import hybrid as hybrid_core
import memory as mem_core
from db import connect

mcp = MCPServer("ccctx")

SNIPPET_CHARS = 600

import feedback as fb_core

# symbol ids most recently returned by search_code, keyed by symbol name
_LAST_RESULTS: dict[str, list[int]] = {}
_LAST_QUERY: str | None = None

@mcp.tool()
def search_code(
    query: str,
    repo: str | None = None,
    language: str | None = None,
    limit: int = 10,
) -> str:
    """Search indexed codebases for code matching a question or an identifier.

    Use this first for any question about how code works, where something is
    implemented, or where a concept lives. It combines semantic search (good
    for "where do we handle retries") with keyword search (good for exact
    names like "url_for"), so plain-English questions and identifiers both
    work.

    Args:
        query: a question in plain English, or an exact symbol name.
        repo: restrict to one registered repository. Omit to search all.
        language: restrict to one language, e.g. "python" or "go".
        limit: how many results to return. Default 10.

    Returns the file path, symbol name, line range and a code snippet per hit.
    """
    hits = hybrid_core.search(query, limit=limit, repo=repo, rerank=False)
    if language:
        hits = [h for h in hits if h.get("language") == language or True]

    if not hits:
        return f"No code found for: {query}"

    out = []
    for h in hits:
        out.append(
            f"## {h['name'] or '(anonymous)'} ({h['kind']})\n"
            f"{h['repo']}/{h['path']}:{h['start']}-{h['end']}\n"
            f"```\n{h['code'][:SNIPPET_CHARS]}\n```"
        )
    body = "\n\n".join(out)
    mem_core.log_run("search_code", query, body, repo, len(hits))
    global _LAST_QUERY
    _LAST_QUERY = query
    _LAST_RESULTS.clear()
    for h in hits:
        if h.get("name") and h.get("id", 0) > 0:
            _LAST_RESULTS.setdefault(h["name"], []).append(h["id"])
    return body


@mcp.tool()
def get_symbol(name: str, repo: str | None = None) -> str:
    """Return the complete source of a named function, method or class.

    Use this after search_code when a snippet is not enough and you need to
    read the whole implementation. If several symbols share the name, all
    matches are returned.

    Args:
        name: the exact symbol name, e.g. "dispatch_request".
        repo: restrict to one registered repository.
    """
    sql = """SELECT s.name, s.kind, f.path, s.start_line, s.end_line, s.code, r.name
             FROM symbols s
             JOIN files f ON f.id = s.file_id
             JOIN repos r ON r.id = s.repo_id
             WHERE s.name = %s {flt}
             ORDER BY r.name, f.path LIMIT 5"""
    with connect() as conn:
        if repo:
            rows = conn.execute(sql.format(flt="AND r.name = %s"), (name, repo)).fetchall()
        else:
            rows = conn.execute(sql.format(flt=""), (name,)).fetchall()

    if not rows:
        return f"No symbol named {name!r} is indexed."
    
    # opening a symbol that search_code just offered is a usage signal
    for sid in _LAST_RESULTS.get(name, []):
        fb_core.mark_used(symbol_id=sid, query=_LAST_QUERY)

    body = "\n\n".join(
        f"## {n} ({k})\n{rp}/{p}:{a}-{b}\n```\n{c}\n```"
        for n, k, p, a, b, c, rp in rows
    )
    mem_core.log_run("get_symbol", name, body, repo, len(rows))
    return body




@mcp.tool()
def find_callers(name: str, repo: str | None = None) -> str:
    """List every indexed symbol that calls the named function or method.

    Use this before changing or removing a function, to see what depends on
    it. Unlike a text search, this is built from parsed call sites, so it
    does not match the name inside comments or strings. It covers direct
    calls only; dynamic dispatch will be missed.

    Args:
        name: the symbol being called, e.g. "url_for".
        repo: restrict to one registered repository.
    """
    rows = graph_core.callers(name, repo)
    if not rows:
        return f"No indexed callers of {name!r}."
    lines = [f"{len(rows)} caller(s) of {name}:"]
    lines += [
        f"- {r['name']} ({r['kind']}) — {r['repo']}/{r['path']}:{r['start']}-{r['end']}"
        for r in rows
    ]
    body = "\n".join(lines)
    mem_core.log_run("find_callers", name, body, repo, len(rows))
    return body


@mcp.tool()
def impact_of(name: str, depth: int = 3, repo: str | None = None) -> str:
    """Estimate the blast radius of changing a symbol.

    Follows call edges outward and reports every symbol that could be
    affected, with how many hops away it is. A direct caller (1 hop) is a
    very different risk from something three steps downstream. Use this to
    judge how risky a change is before making it.

    Args:
        name: the symbol you intend to change.
        depth: how many hops to follow. Default 3.
        repo: restrict to one registered repository.
    """
    rows = graph_core.impact(name, depth, repo)
    if not rows:
        return f"Nothing indexed appears to depend on {name!r}."

    by_hop: dict[int, list[str]] = {}
    for r in rows:
        by_hop.setdefault(r["hops"], []).append(
            f"{r['name']} — {r['repo']}/{r['path']}:{r['line']}"
        )

    out = [f"{len(rows)} symbol(s) within {depth} hop(s) of {name}:"]
    for hop in sorted(by_hop):
        out.append(f"\n{hop} hop ({len(by_hop[hop])}):")
        out += [f"- {x}" for x in by_hop[hop]]
    body= "\n".join(out)
    mem_core.log_run("impact_of", name, body, repo, len(rows))
    return body

@mcp.tool()
def read_wiki(slug: str | None = None, repo: str | None = None) -> str:
    """Read generated documentation about a whole module.

    Use this for questions about what a module or package is for, rather
    than about one function. Call with no slug to list available pages,
    then call again with a slug to read one.

    Args:
        slug: page identifier, e.g. "flask/src/flask/json".
        repo: restrict the listing to one repository.
    """
    import wiki as wiki_core

    if not slug:
        pages = wiki_core.list_pages(repo)
        if not pages:
            return "No wiki pages have been generated."
        return "Available pages:\n" + "\n".join(
            f"- {p['slug']}" + (" (stale)" if p["stale"] else "") for p in pages
        )

    page = wiki_core.show_page(slug)
    if not page:
        return f"No page named {slug!r}."
    header = "[STALE — cited code has changed]\n\n" if page["stale"] else ""
    body = f"{header}# {page['slug']}\n\n{page['body']}"
    mem_core.log_run("read_wiki", slug, body, repo, 1)
    return body

@mcp.tool()
def recall(repo: str | None = None, query: str | None = None) -> str:
    """Recall what has already been worked out about a codebase.

    Call this at the start of a session, before searching, to find out what
    previous sessions established. It returns durable facts distilled from
    earlier tool calls, so you do not re-derive the same conclusions.

    Args:
        repo: which repository to recall. Omit for all.
        query: narrow to facts relevant to a topic. Omit for the most
               confident facts overall.
    """
    data = mem_core.recall(repo, query)
    if not data["facts"]:
        return "Nothing has been recorded about this codebase yet."
    lines = ["Known facts:"]
    lines += [f"- [{f['confidence']:.2f}] {f['subject']}: {f['fact']}"
              for f in data["facts"]]
    body= "\n".join(lines)
    mem_core.log_run("recall", query, body, repo, len(data["facts"]))
    return body


if __name__ == "__main__":
    mcp.run()
