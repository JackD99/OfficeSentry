-- When each client was told about the extra data Office Sentry can keep (extra_data.py), and by whom. A row for each time
-- it was switched on, so what a past reading held can still be told; without one that's going, none of it is kept.
CREATE TABLE extra_data_told (
    id         INTEGER PRIMARY KEY,
    tenant_id  INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    items      TEXT NOT NULL,     -- the kinds of data on the list they were told about: a JSON list of extra_data.ITEMS keys
    told_at    TEXT NOT NULL,
    told_by    TEXT NOT NULL,
    stopped_at TEXT,              -- NULL while it's going
    stopped_by TEXT,
    forget_at  TEXT,              -- when somebody asked for what was kept until then to be deleted
    forgotten_at TEXT             -- when it had been; cleared by a restore, which can bring it back
);
CREATE INDEX extra_data_told_tenant ON extra_data_told (tenant_id, told_at);
CREATE UNIQUE INDEX extra_data_told_going ON extra_data_told (tenant_id) WHERE stopped_at IS NULL;
