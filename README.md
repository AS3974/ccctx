# ccctx

A local code-context server: indexes codebases, serves them to AI coding agents over MCP, and gets better with use. Everything runs on your machine — no API keys, no code leaving the box.

Built from [Coding Challenge #139](https://codingchallenges.substack.com/p/coding-challenge-139-code-context).

## What it does

AI coding assistants start every session knowing nothing. They grep around, work out how the project fits together, then forget it all. `ccctx` is the missing layer: a persistent, searchable index that any MCP client can query.

```
repos → AST chunks → embeddings → hybrid search ─┬→ MCP tools (Claude, Cursor)
                          ↓                      └→ CLI
                    call graph · wiki · memory
```

## Features

| | |
|---|---|
| **AST chunking** | Tree-sitter cuts at function/class boundaries, not arbitrary line windows |
| **Hybrid search** | Vector + keyword, fused with reciprocal rank fusion |
| **Incremental indexing** | Content hashes; only changed files are re-parsed |
| **Call graph** | `callers`, `calls`, and blast radius to 3 hops |
| **Self-written wiki** | Module pages with foreign-key citations and staleness detection |
| **Memory** | Logs tool calls, distils them into facts, serves them back via `recall` |
| **Usage feedback** | Capped 20% boost with 30-day half-life decay |
| **Evaluation** | recall@10 against a gold set |

## Stack

Python · PostgreSQL + pgvector · Tree-sitter · nomic-embed-text · Ollama · MCP

Deviates from the challenge's Oracle 26ai in favour of Postgres: ~1GB RAM instead of ~8GB, and the hybrid fusion and graph queries are written rather than configured.

## MCP tools

`search_code` · `get_symbol` · `find_callers` · `impact_of` · `read_wiki` · `recall`

## Setup

```bash
docker run -d --name ccctx-db \
  -e POSTGRES_PASSWORD=ccctx -e POSTGRES_USER=ccctx -e POSTGRES_DB=ccctx \
  -p 5433:5432 -v ccctx-data:/var/lib/postgresql/data \
  pgvector/pgvector:pg17

pip install "psycopg[binary]" pgvector tree-sitter tree-sitter-language-pack \
            sentence-transformers mcp typer rich pathspec python-dotenv ollama

docker exec -i ccctx-db psql -U ccctx -d ccctx < schema.sql
docker exec -i ccctx-db psql -U ccctx -d ccctx < graph_schema.sql
docker exec -i ccctx-db psql -U ccctx -d ccctx < wiki_schema.sql
docker exec -i ccctx-db psql -U ccctx -d ccctx < memory_schema.sql
docker exec -i ccctx-db psql -U ccctx -d ccctx < feedback_schema.sql

cp .env.example .env
```

## Usage

```bash
python cli.py repo add ../ccctx-repos/flask --name flask
python cli.py ingest flask
python cli.py embed
python cli.py graph-build flask
python cli.py wiki build --repo flask

python cli.py search "how are incoming requests routed to handlers"
python cli.py impact url_for --depth 3
python cli.py eval --gold gold.json
```

Add to an MCP client:

```json
{
  "mcpServers": {
    "ccctx": {
      "command": "<path-to-python>",
      "args": ["<path-to>/mcp_server.py"],
      "cwd": "<path-to-ccctx>"
    }
  }
}
```

## Results

recall@10 of **0.95** (19/20) on the included gold set.

Three findings worth noting:

- The challenge's fixed 0.3 similarity floor doesn't transfer to nomic embeddings, whose scores cluster in a narrow band. Replaced with a relative floor.
- A cross-encoder reranker (`bge-reranker-base`) *lowered* retrieval quality on code — it ranked a test helper above the real request dispatcher. Kept in the repo, disabled by default.
- Wiki pages were crowding out code in results. Capping them at 2 per result set took recall@10 from 0.80 to 0.95.
