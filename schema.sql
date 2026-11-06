-- ccctx schema (Step 1)
-- Run against the Postgres container on port 5433.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS repos (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    path            TEXT NOT NULL,
    last_commit_sha TEXT,
    indexed_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS files (
    id          SERIAL PRIMARY KEY,
    repo_id     INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    path        TEXT NOT NULL,          -- relative to repo root
    language    TEXT,
    commit_sha  TEXT,                   -- repo SHA when this file was last indexed
    indexed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (repo_id, path)
);

CREATE TABLE IF NOT EXISTS symbols (
    id          SERIAL PRIMARY KEY,
    file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    repo_id     INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    name        TEXT,                   -- NULL for fallback window chunks
    kind        TEXT,                   -- function | method | class | chunk
    language    TEXT,
    start_line  INTEGER NOT NULL,
    end_line    INTEGER NOT NULL,
    code        TEXT NOT NULL,
    commit_sha  TEXT,
    embedding   vector(384),            -- stays NULL until Step 3
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_files_repo    ON files (repo_id);
CREATE INDEX IF NOT EXISTS idx_symbols_file  ON symbols (file_id);
CREATE INDEX IF NOT EXISTS idx_symbols_repo  ON symbols (repo_id);
CREATE INDEX IF NOT EXISTS idx_symbols_name  ON symbols (name);