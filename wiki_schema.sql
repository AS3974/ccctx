-- ccctx wiki (Step 8)

CREATE TABLE IF NOT EXISTS wiki_pages (
    id          SERIAL PRIMARY KEY,
    repo_id     INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    slug        TEXT NOT NULL,              -- e.g. flask/json
    module      TEXT NOT NULL,              -- directory path inside the repo
    title       TEXT NOT NULL,
    body        TEXT NOT NULL,
    stale       BOOLEAN NOT NULL DEFAULT false,
    embedding   vector(768),
    built_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (repo_id, slug)
);

-- citations are rows, not prose: a foreign key cannot point at code that is gone
CREATE TABLE IF NOT EXISTS wiki_citations (
    id          SERIAL PRIMARY KEY,
    page_id     INTEGER NOT NULL REFERENCES wiki_pages(id) ON DELETE CASCADE,
    symbol_id   INTEGER NOT NULL REFERENCES symbols(id) ON DELETE CASCADE,
    commit_sha  TEXT                        -- SHA when cited; drives staleness
);

CREATE INDEX IF NOT EXISTS idx_wiki_repo  ON wiki_pages (repo_id);
CREATE INDEX IF NOT EXISTS idx_wcite_page ON wiki_citations (page_id);
CREATE INDEX IF NOT EXISTS idx_wcite_sym  ON wiki_citations (symbol_id);
