-- Audit log alerts through the day (auditlog/day.py): the add-on's clients are read between the nightly
-- collections too, and what's worth an alert is kept until it has been sent.
--
-- On each client's audit_feeds row, where its reading has got to. read_at: the last read that worked, by night or by
-- day. next_read_at: when the next day read is due (NULL: as soon as there's a turn). read_error and read_failures:
-- why the day reads are failing, and how many in a row. refused_since: when Microsoft started refusing them.
-- reading_since: a read that started and hasn't finished; when the next one finds it set, records already stored may
-- not have been looked at for alerts. found_at: the last day read that stored something new, which the stored totals
-- of Files and mailbox access depend on.
ALTER TABLE audit_feeds ADD COLUMN read_at TEXT;
ALTER TABLE audit_feeds ADD COLUMN next_read_at TEXT;
ALTER TABLE audit_feeds ADD COLUMN read_error TEXT;
ALTER TABLE audit_feeds ADD COLUMN read_failures INTEGER NOT NULL DEFAULT 0;
ALTER TABLE audit_feeds ADD COLUMN refused_since TEXT;
ALTER TABLE audit_feeds ADD COLUMN reading_since TEXT;
ALTER TABLE audit_feeds ADD COLUMN found_at TEXT;

-- One row per thing worth an alert (auditlog/ledger.py). key is the same however often the same record is read, so
-- it's stored, and sent, once. about is what tells repeats apart: who deleted, whose mailbox was opened by whom. n is
-- how many files a mass delete's alert named, counted from started_at.
--
-- state: 'waiting' to be sent, 'sent', or 'dropped' (nothing would take it for days). try_at: when to try next.
-- failing_since: when sending it first failed; a lockdown clears it, so time nothing could be sent never counts.
-- batch: the message it's in, once one was put together. Trying again sends the same message, so a destination that
-- took it the first time can be left out.
CREATE TABLE audit_alerts (
    id             INTEGER PRIMARY KEY,
    tenant_id      INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    key            TEXT NOT NULL,
    kind           TEXT NOT NULL,
    severity       TEXT NOT NULL,
    about          TEXT NOT NULL DEFAULT '',
    text           TEXT NOT NULL,
    actor          TEXT NOT NULL DEFAULT '',
    detail         TEXT NOT NULL DEFAULT '',
    ip             TEXT NOT NULL DEFAULT '',
    n              INTEGER NOT NULL DEFAULT 1,
    started_at     TEXT NOT NULL,
    happened_at    TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    state          TEXT NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting', 'sent', 'dropped')),
    state_at       TEXT,
    try_at         TEXT NOT NULL,
    failing_since  TEXT,
    batch          TEXT,
    UNIQUE (tenant_id, key)
);
CREATE INDEX idx_audit_alerts_waiting ON audit_alerts (try_at) WHERE state = 'waiting';
CREATE INDEX idx_audit_alerts_about ON audit_alerts (tenant_id, kind, about, happened_at);
