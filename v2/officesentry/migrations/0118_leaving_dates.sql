-- The day somebody leaves a client, as the client told the team (leaving.py): shown on their page and on Coming up, and
-- checked the day after. Kept in Office Sentry's own database, never written to a client's tenant, and never shown to a
-- client. Who looks after it is kept with everything else that's handed on, in item_state (due:Leaver:<user_id>).
CREATE TABLE leaving_dates (
    id        INTEGER PRIMARY KEY,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    user_id   TEXT NOT NULL,              -- Microsoft's ID for the account
    last_day  TEXT NOT NULL,              -- YYYY-MM-DD, where the MSP is
    note      TEXT NOT NULL DEFAULT '',
    said_by   TEXT NOT NULL,
    said_at   TEXT NOT NULL,
    looked_at INTEGER,                    -- the last read of the client's accounts it was checked against (runs.id)
    told_at   TEXT,                       -- when whoever looks after it was emailed that the account is still open
    UNIQUE (tenant_id, user_id)
);
