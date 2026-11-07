-- ccctx memory (Step 9)

-- episodic: a raw log of everything that happened
CREATE TABLE IF NOT EXISTS runs (
    id          SERIAL PRIMARY KEY,
    repo_id     INTEGER REFERENCES repos(id) ON DELETE CASCADE,
    tool        TEXT NOT NULL,
    question    TEXT,
    result      TEXT,
    n_results   INTEGER,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    consolidated BOOLEAN NOT NULL DEFAULT false
);

-- semantic: durable facts distilled from runs
CREATE TABLE IF NOT EXISTS facts (
    id          SERIAL PRIMARY KEY,
    repo_id     INTEGER REFERENCES repos(id) ON DELETE CASCADE,
    subject     TEXT NOT NULL,
    fact        TEXT NOT NULL,
    confidence  REAL NOT NULL DEFAULT 0.5,
    run_ids     INTEGER[] NOT NULL DEFAULT '{}',
    embedding   vector(768),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_runs_repo   ON runs (repo_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_uncons ON runs (consolidated) WHERE NOT consolidated;
CREATE INDEX IF NOT EXISTS idx_facts_repo  ON facts (repo_id);
CREATE INDEX IF NOT EXISTS idx_facts_subj  ON facts (subject);
