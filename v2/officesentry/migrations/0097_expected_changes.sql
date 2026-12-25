-- "We expected this", said about a change on Admin activity (expected_changes.py). Kept only here, never sent to
-- Microsoft. Rows are only added: taking it back is another row, so what was said before stays. A row goes with the
-- change it's about, when the audit log's period ends.
CREATE TABLE expected_changes (
    id          INTEGER PRIMARY KEY,
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    happened_at TEXT NOT NULL,         -- when the change was made
    events      TEXT NOT NULL,         -- JSON: Microsoft's IDs for the events in it that were worth a second look
    change      TEXT NOT NULL,         -- JSON: the change in words, as it was shown to whoever said it
    expected    INTEGER NOT NULL,      -- 1: expected. 0: taken back
    note        TEXT NOT NULL DEFAULT '',
    said_by     TEXT NOT NULL,
    same_person INTEGER NOT NULL,      -- 1: it was made by the person who said it, as far as can be told
    said_at     TEXT NOT NULL
);
CREATE INDEX idx_expected_changes_tenant ON expected_changes(tenant_id, happened_at);
