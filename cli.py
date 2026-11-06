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

app = typer.Typer(help="ccctx - code context server")
repo_app = typer.Typer(help="Manage indexed repositories")
app.add_typer(repo_app, name="repo")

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

if __name__ == "__main__":
    app()
