-------- General Notes------
Activating conda env is needed only when we run python code not for docker 

-------- Step 0 ------
Created new isolated env named ccctx, Python 3.11, skip prompts.
Switched into it. Packages install here, not system-wide.
Started a Postgres container on port 5433 with persistent storage, turned on the `vector` extension, and confirmed it loaded — your database can now store and search embeddings.
Keeps clones out of your repo as in your folder coz it is my code and pushed to github. ccctx = your code; ccctx-repos = other people’s code you’re indexing.
These 3 are the main package : tree_sitter_language_pack, sentence_transformers. Parser, embedder, MCP SDK.Checking if it's loaded is called import smoke test
--------- Step 1 --------
sql designing : repos, files, symbols - multi repo support, graphs edges, actual chuncks
created 3 tables in schema.sql
piped schema.sql into psql inside the container, which ran the SQL and created the tables.
\dt = “describe tables” — listed what now exists.
created db,cli,repos py files. db : Opens Postgres connections, reads credentials from .env; repos: The actual work — register a repo, list repos with counts ; cli: run the commands in cli it calls the necessary functions from repos.py
----------- Step 2 -------------
Step 2 = ingestion: walk the repo, parse with Tree-sitter, store chunks.
ingest using ingest.py --> chunck using chunker.py
tree sitter : parser library,Reads source text and builds a syntax tree by grammar rules.
----------- Step 3 ---------------
AI actually enters: embeddings and semantic search
Model : nomic-embed-text (need to alter the schema of symbols table as embedding will be vector(768), change defined value as we change model from all-MiniLM-L12-v2)
Where it runs : Locally via sentence-transformers, on your GPU
What gets embedded :	name + kind + path + code, not code alone - the path and name carry real meaning
Index: HNSW over the vector column
Floor: Drop results below 0.3 cosine similarity
------------- Step 4 ----------------
Problem: vector search is bad at exact names — searching url_for returned “things about URLs,” not the function itself.
hybrid.py: runs two searches — vectors for meaning, Postgres full-text for exact words — then fuses them with RRF (combines rank positions, ignores scores) and boosts exact name matches.
Schema: added a tsv column + GIN index so Postgres can do keyword search.
reranker.py: tried a cross-encoder to re-score the top candidates. It ranked a test helper above the real dispatcher, so we turned it off by default.
Result: --mode vector|text|hybrid works, hybrid is the default, and the reranker stays in the repo to be measured properly in Step 10.
----------------- Step 5 -------------------
schema change first: add a new col content hash
Re-indexing only the files that actually changed since last time, instead of re-parsing the whole repo.
It compares each file’s content hash against the stored one: new files get indexed, changed files get re-indexed, deleted files get dropped, unchanged files are left alone.
--------------------- Step 6 -------------------
callers: eg every symbol in Flask whose body contains a call to url_for
validate with grep = search text across files. findstr is the Windows version.
Caveat: only calls inside a function or class. A call at module level, outside any symbol, is dropped.
callers url_for → who calls url_for.
calls url_for → what url_for itself calls, inside its own body.
callers looks outward — who depends on it.
calls looks inward — what it depends on. Look inside url_for’s own code and list the functions it uses.
resolved: Whether we found where that function is defined.
validate: findstr /s /n "url_for(" ..\ccctx-repos\flask\src\*.py ..\ccctx-repos\flask\tests\*.py
Depth checking for dependency. What breaks if I change url_for function.
url_for          ← you change this
  ↑
login_view       calls url_for        → 1 hop
  ↑
handle_request   calls login_view     → 2 hops
  ↑
run_server       calls handle_request → 3 hops
----------------- Step 7 ----------------
Wrote into real client : by adding the paths to claude config file using extensions -> edit config. 
Add it next to preferences block
Developer settings available only in claude desktop
restart laptop to make local mcp running
mcp_server.py — a thin wrapper exposing four tools (search_code, get_symbol, find_callers, impact_of) over stdio
using Inspector, we tested it by hosting it locally using the wrapper