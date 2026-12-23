-- Picking up where a stopped worker left off (worker.py "What follows a run", once.py, delivery.py).
--
-- Only new tables and a column with a constant default: no existing row is rewritten.

-- Steps that mustn't happen twice (an email, a message to Teams), by what they are:
-- "schedule:5:2026-12". 'started' was written just before it was handed over, so one still there
-- after a crash may have gone; 'done' never happens again.
CREATE TABLE once (
    key       TEXT PRIMARY KEY,
    tenant_id INTEGER REFERENCES tenants(id) ON DELETE CASCADE,
    state     TEXT NOT NULL CHECK (state IN ('started', 'done')),
    at        TEXT NOT NULL
) WITHOUT ROWID;
CREATE INDEX idx_once_tenant ON once(tenant_id) WHERE tenant_id IS NOT NULL;

-- Findings a sync opened, written in the sync's own transaction and removed once every alert
-- about them has been sent (or found unnecessary).
CREATE TABLE finding_alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused: it names the alerts' steps in `once`
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    finding_ids TEXT NOT NULL,  -- JSON list
    created_at  TEXT NOT NULL
);
CREATE INDEX idx_finding_alerts_tenant ON finding_alerts(tenant_id);

-- Set from the moment a run finishes until what follows it is done: the findings brought up to date,
-- the alerts sent. It counts the workers that started on that; the one doing it holds the run's lease.
ALTER TABLE runs ADD COLUMN follow_up INTEGER NOT NULL DEFAULT 0;
CREATE INDEX idx_runs_follow_up ON runs(id) WHERE follow_up > 0;
