-- Security data read through the day, between the nightly collections (daytime.py).

-- One row for each client and data source that's read by day, updated in place: a quiet day adds nothing.
-- base_run_id: the nightly run (or one somebody asked for) these reads came after; a newer one starts afresh.
-- read_at: when the last read that got everything began. previous_at: the complete read before it, by night or by
-- day, so what the last one found is known to have happened between the two. next_read_at: when it's due again.
-- failures, error: the failed reads in a row, and why. requests: how many the last read made.
CREATE TABLE day_reads (
    tenant_id    INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    collector    TEXT NOT NULL,
    base_run_id  INTEGER NOT NULL,
    read_at      TEXT,
    previous_at  TEXT,
    next_read_at TEXT NOT NULL,
    failures     INTEGER NOT NULL DEFAULT 0,
    error        TEXT,
    requests     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, collector)
) WITHOUT ROWID;
CREATE INDEX idx_day_reads_due ON day_reads (next_read_at);

-- What a data source holds now, when a read by day found it changed since base_run_id: one for each client and
-- source, replaced by the next. It's never a run, so the history, trends and What changed's starting points only ever
-- see the nightly ones, and it counts only while base_run_id is still the source's newest (day_pictures.py).
CREATE TABLE day_pictures (
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    collector   TEXT NOT NULL,
    base_run_id INTEGER NOT NULL,
    read_at     TEXT NOT NULL,
    objects     BLOB NOT NULL,  -- {kind: [[object id, data], ...]}, compressed as run objects are
    metrics     TEXT NOT NULL,  -- {key: value}
    PRIMARY KEY (tenant_id, collector)
);

-- One row for each risky change somebody asked to be told about (activity_alerts.py), whether the night or a read by day
-- came across it first. event_id is Microsoft's, so it's kept, and sent, once.
-- state: 'waiting' to be sent, 'sent', or 'dropped' (nothing would take it for days). batch: the message it's in, once
-- one was put together, so trying again leaves out a destination that took it the first time.
CREATE TABLE change_alerts (
    id            INTEGER PRIMARY KEY,
    tenant_id     INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    event_id      TEXT NOT NULL,
    kind          TEXT NOT NULL,
    severity      TEXT NOT NULL,
    text          TEXT NOT NULL,
    event         TEXT NOT NULL,  -- the change as adminactivity.normalise stored it (JSON)
    noted_at      TEXT NOT NULL,
    state         TEXT NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting', 'sent', 'dropped')),
    state_at      TEXT,
    try_at        TEXT NOT NULL,
    failing_since TEXT,
    batch         TEXT,
    UNIQUE (tenant_id, event_id)
);
CREATE INDEX idx_change_alerts_waiting ON change_alerts (try_at) WHERE state = 'waiting';

-- A sync's alerts that no destination took are tried again at try_at, as the changes above are. NULL: not tried yet.
ALTER TABLE finding_alerts ADD COLUMN try_at TEXT;
ALTER TABLE finding_alerts ADD COLUMN failing_since TEXT;

-- A data source that started or stopped failing while nothing could be sent (a lockdown, or after a restore), and what
-- people last heard of it: 1 for failing. Once alerts go out again, it's told if that has changed (alerts.py), going by
-- a run that ended then or later: a restore can put back runs from before what people last heard.
CREATE TABLE held_run_alerts (
    tenant_id  INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    collector  TEXT NOT NULL,
    was_failed INTEGER NOT NULL,
    since      TEXT NOT NULL,  -- when the first run that was held ended
    PRIMARY KEY (tenant_id, collector)
) WITHOUT ROWID;
