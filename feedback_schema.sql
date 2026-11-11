-- ccctx feedback (Step 10)

CREATE TABLE IF NOT EXISTS feedback (
    id          SERIAL PRIMARY KEY,
    symbol_id   INTEGER REFERENCES symbols(id) ON DELETE CASCADE,
    page_id     INTEGER REFERENCES wiki_pages(id) ON DELETE CASCADE,
    run_id      INTEGER REFERENCES runs(id) ON DELETE SET NULL,
    query       TEXT,
    used        BOOLEAN NOT NULL DEFAULT true,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_feedback_symbol ON feedback (symbol_id);
CREATE INDEX IF NOT EXISTS idx_feedback_page   ON feedback (page_id);
CREATE INDEX IF NOT EXISTS idx_feedback_time   ON feedback (created_at DESC);
