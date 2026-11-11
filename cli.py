"""ccctx command line interface."""
import typer
from rich.console import Console
from rich.table import Table

import repos as repo_core
import ingest as ingest_core
import search as search_core
import hybrid as hybrid_core
import incremental as inc_core
import graph as graph_core
import wiki as wiki_core
import memory as mem_core
import evaluate as eval_core
import feedback as fb_core

app = typer.Typer(help="ccctx - code context server")
repo_app = typer.Typer(help="Manage indexed repositories")
app.add_typer(repo_app, name="repo")
wiki_app = typer.Typer(help="Module wiki")
app.add_typer(wiki_app, name="wiki")
mem_app = typer.Typer(help="Memory")
app.add_typer(mem_app, name="memory")

console = Console()

@repo_app.command("add")
def repo_add(
    path: str = typer.Argument(..., help="Local path to the repository"),
    name: str = typer.Option(..., "--name", "-n", help="Short name"),
):
    """Register a repository."""
    try:
        r = repo_core.add_repo(path, name)
    except ValueError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    console.print(f"[green]registered[/green] {r['name']} -> {r['path']}")


@repo_app.command("list")
def repo_list():
    """List registered repositories."""
    rows = repo_core.list_repos()
    if not rows:
        console.print("[yellow]no repositories registered[/yellow]")
        return

    table = Table()
    for col in ("NAME", "PATH", "FILES", "SYMBOLS"):
        table.add_column(col)
    for r in rows:
        table.add_row(r["name"], r["path"], str(r["files"]), str(r["symbols"]))
    console.print(table)

@app.command("ingest")
def ingest_cmd(
    repo: str = typer.Argument(...),
    full: bool = typer.Option(False, "--full", help="Rebuild from scratch"),
    force: bool = typer.Option(False, "--force", help="Re-scan even if SHA unchanged"),
):
    """Index or re-index a repository."""
    s = inc_core.reingest(repo, full, force)
    if s["status"] == "up-to-date":
        console.print(f"[green]{repo} already up-to-date[/green] ({s['sha'][:8]})")
        return
    console.print(
        f"{s['status']}: +{s['added']} added, ~{s['changed']} changed, "
        f"-{s['removed']} removed, {s['unchanged']} unchanged"
    )
    console.print(f"Indexed {s['symbols']} symbols in {s['seconds']}s")
    console.print("[yellow]run `python cli.py embed` to vectorise new symbols[/yellow]")


@app.command("symbols")
def symbols_cmd(repo: str = typer.Option(..., "--repo"), limit: int = 5):
    """Show a random sample of indexed symbols."""
    t = Table()
    for c in ("NAME", "KIND", "PATH", "LINES"):
        t.add_column(c)
    for r in ingest_core.sample_symbols(repo, limit):
        t.add_row(r["name"], r["kind"], r["path"], f"{r['start']}-{r['end']}")
    console.print(t)


@app.command("stats")
def stats_cmd(repo: str = typer.Option(None, "--repo")):
    """Symbol counts by language and kind."""
    t = Table()
    for c in ("LANGUAGE", "KIND", "COUNT"):
        t.add_column(c)
    for r in ingest_core.stats_by_language(repo):
        t.add_row(r["language"], r["kind"], str(r["count"]))
    console.print(t)

@app.command("embed")
def embed_cmd():
    """Embed all symbols that don't have a vector yet."""
    n = search_core.embed_pending()
    console.print(f"[green]embedded {n} symbols[/green]")
    search_core.build_index()
    console.print("[green]HNSW index ready[/green]")


@app.command("search")
def search_cmd(
    query: str = typer.Argument(...),
    repo: str = typer.Option(None, "--repo"),
    limit: int = typer.Option(10, "--limit"),
    mode: str = typer.Option("hybrid", "--mode", help="vector | text | hybrid"),
    rerank: bool = typer.Option(False, "--rerank/--no-rerank"),
):
    """Search indexed code."""
    hits = hybrid_core.search(query, limit, repo, mode, rerank)
    if not hits:
        console.print("[yellow]no results[/yellow]")
        return
    t = Table(title=f"mode={mode}")
    for c in ("SCORE", "RERANK", "NAME", "KIND", "REPO", "PATH", "LINES"):
        t.add_column(c)
    for h in hits:
        t.add_row(str(h["score"]), str(h.get("rerank_score", "-")), h["name"] or "-",
                  h["kind"], h["repo"], h["path"], f"{h['start']}-{h['end']}")
    console.print(t)

@app.command("graph-build")
def graph_build_cmd(repo: str = typer.Argument(...)):
    """Extract call and import edges."""
    s = graph_core.build_graph(repo)
    console.print(f"[green]{s['calls']} calls, {s['imports']} imports[/green]")


@app.command("callers")
def callers_cmd(name: str = typer.Argument(...), repo: str = typer.Option(None, "--repo")):
    """What calls this symbol."""
    rows = graph_core.callers(name, repo)
    if not rows:
        console.print("[yellow]no callers found[/yellow]")
        return
    t = Table(title=f"callers of {name} ({len(rows)})")
    for c in ("CALLER", "KIND", "REPO", "PATH", "LINES"):
        t.add_column(c)
    for r in rows:
        t.add_row(r["name"], r["kind"], r["repo"], r["path"], f"{r['start']}-{r['end']}")
    console.print(t)


@app.command("calls")
def calls_cmd(name: str = typer.Argument(...), repo: str = typer.Option(None, "--repo")):
    """What this symbol calls."""
    rows = graph_core.calls_from(name, repo)
    if not rows:
        console.print("[yellow]no calls found[/yellow]")
        return
    t = Table(title=f"{name} calls")
    t.add_column("CALLEE"); t.add_column("RESOLVED")
    for r in rows:
        t.add_row(r["name"], "yes" if r["resolved"] else "no")
    console.print(t)


@app.command("impact")
def impact_cmd(
    name: str = typer.Argument(...),
    depth: int = typer.Option(3, "--depth"),
    repo: str = typer.Option(None, "--repo"),
):
    """Blast radius of changing this symbol."""
    rows = graph_core.impact(name, depth, repo)
    if not rows:
        console.print("[yellow]nothing affected[/yellow]")
        return
    t = Table(title=f"impact of {name}, depth {depth} ({len(rows)})")
    for c in ("HOPS", "NAME", "KIND", "REPO", "PATH", "LINE"):
        t.add_column(c)
    for r in rows:
        t.add_row(str(r["hops"]), r["name"], r["kind"], r["repo"], r["path"], str(r["line"]))
    console.print(t)

@wiki_app.command("build")
def wiki_build(
    repo: str = typer.Option(..., "--repo"),
    stale_only: bool = typer.Option(False, "--stale-only"),
):
    """Generate wiki pages for modules with enough symbols."""
    s = wiki_core.build_wiki(repo, stale_only)
    console.print(f"[green]{s['built']} pages built[/green], {s['skipped_small']} modules too small")
    n = wiki_core.embed_pages()
    console.print(f"[green]{n} pages embedded[/green]")


@wiki_app.command("list")
def wiki_list(repo: str = typer.Option(None, "--repo")):
    """List wiki pages."""
    t = Table()
    for c in ("SLUG", "STALE", "CITATIONS", "BUILT"):
        t.add_column(c)
    for p in wiki_core.list_pages(repo):
        t.add_row(p["slug"], "yes" if p["stale"] else "-", str(p["citations"]),
                  str(p["built"])[:19])
    console.print(t)


@wiki_app.command("show")
def wiki_show(slug: str = typer.Argument(...)):
    """Print a wiki page."""
    p = wiki_core.show_page(slug)
    if not p:
        console.print("[yellow]no such page[/yellow]")
        return
    if p["stale"]:
        console.print("[red]STALE — cited code has changed[/red]")
    console.print(p["body"])


@wiki_app.command("citations")
def wiki_cites(slug: str = typer.Argument(...)):
    """Show a page's citations and whether they still resolve."""
    t = Table()
    for c in ("RESOLVES", "NAME", "KIND", "PATH", "LINE"):
        t.add_column(c)
    for c in wiki_core.page_citations(slug):
        t.add_row("yes" if c["resolves"] else "NO", c["name"] or "-",
                  c["kind"] or "-", c["path"] or "-", str(c["line"] or "-"))
    console.print(t)

@mem_app.command("list")
def mem_list(repo: str = typer.Option(None, "--repo"), limit: int = 20):
    """Recent tool calls."""
    t = Table()
    for c in ("ID", "TOOL", "QUESTION", "N", "DONE"):
        t.add_column(c)
    for r in mem_core.list_runs(repo, limit):
        t.add_row(str(r["id"]), r["tool"], (r["question"] or "")[:50],
                  str(r["n"] or "-"), "yes" if r["done"] else "-")
    console.print(t)


@mem_app.command("consolidate")
def mem_consolidate(repo: str = typer.Option(..., "--repo")):
    """Distil runs into facts."""
    s = mem_core.consolidate(repo)
    console.print(f"[green]{s['runs']} runs -> {s['new']} new, {s['merged']} merged[/green]")


@mem_app.command("facts")
def mem_facts(repo: str = typer.Option(None, "--repo"), limit: int = 50):
    """Stored facts."""
    t = Table()
    for c in ("CONF", "SUBJECT", "FACT", "RUNS"):
        t.add_column(c)
    for f in mem_core.list_facts(repo, limit):
        t.add_row(f"{f['confidence']:.2f}", f["subject"], f["fact"][:70],
                  str(len(f["runs"])))
    console.print(t)

@app.command("eval")
def eval_cmd(
    gold: str = typer.Option("gold.json", "--gold"),
    with_feedback: bool = typer.Option(False, "--with-feedback"),
    rerank: bool = typer.Option(False, "--rerank"),
    mode: str = typer.Option("hybrid", "--mode"),
    show_misses: bool = typer.Option(False, "--misses"),
):
    """Measure recall@10 against a gold set."""
    r = eval_core.evaluate(gold, use_feedback=with_feedback, rerank=rerank, mode=mode)
    console.print(f"Questions: {r['questions']}")
    console.print(f"recall@10: {r['recall@10']} ({r['hits']}/{r['questions']})")
    if show_misses:
        for m in r["misses"]:
            console.print(f"\n[yellow]{m['question']}[/yellow]")
            console.print(f"  expected: {m['expected']}")
            console.print(f"  got: {m['got']}")


@app.command("feedback")
def feedback_cmd(repo: str = typer.Option(None, "--repo")):
    """Show recorded feedback with decayed weights."""
    t = Table()
    for c in ("NAME", "PATH", "QUERY", "WEIGHT"):
        t.add_column(c)
    for f in fb_core.list_feedback(repo):
        t.add_row(f["name"] or "-", f["path"] or "-", (f["query"] or "")[:40],
                  str(f["weight"]))
    console.print(t)

if __name__ == "__main__":
    app()
