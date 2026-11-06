-- ccctx graph edges (Step 6)

CREATE TABLE IF NOT EXISTS imports (
    id          SERIAL PRIMARY KEY,
    repo_id     INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    from_file   INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    module      TEXT NOT NULL,              -- raw module string as written
    to_file     INTEGER REFERENCES files(id) ON DELETE CASCADE  -- NULL if unresolved
);

CREATE TABLE IF NOT EXISTS calls (
    id          SERIAL PRIMARY KEY,
    repo_id     INTEGER NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    caller_id   INTEGER NOT NULL REFERENCES symbols(id) ON DELETE CASCADE,
    callee_name TEXT NOT NULL,              -- name as called
    callee_id   INTEGER REFERENCES symbols(id) ON DELETE CASCADE  -- NULL if unresolved
);

CREATE INDEX IF NOT EXISTS idx_imports_from   ON imports (from_file);
CREATE INDEX IF NOT EXISTS idx_calls_caller   ON calls (caller_id);
CREATE INDEX IF NOT EXISTS idx_calls_callee   ON calls (callee_id);
CREATE INDEX IF NOT EXISTS idx_calls_cname    ON calls (callee_name);
