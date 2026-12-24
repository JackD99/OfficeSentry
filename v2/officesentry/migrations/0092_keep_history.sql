-- What can't be fetched later: each time a finding opened and closed, and how it closed (finding_history.py), and which
-- Secure Score controls changed on which day, since Microsoft only gives the last 90 (score_history.py).

-- A finding's row holds the time it's open now, or was last. opened_at says when that began also when a changed check
-- opened it again, which reopened_at leaves out. The "after" columns are when Microsoft was last read before it showed:
-- it happened between the two. NULL: not known.
ALTER TABLE findings ADD COLUMN opened_at TEXT;
ALTER TABLE findings ADD COLUMN opened_after TEXT;
ALTER TABLE findings ADD COLUMN resolved_after TEXT;
ALTER TABLE findings ADD COLUMN resolved_how TEXT;  -- 'put_right', 'removed' or 'not_applicable'; NULL: can't be told
UPDATE findings SET opened_at = MAX(first_seen, IFNULL(reopened_at, ''));

-- The times before that, a row for each.
CREATE TABLE past_findings (
    id             INTEGER PRIMARY KEY,
    finding_id     INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    tenant_id      INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    severity       TEXT NOT NULL,      -- as it was when it closed
    opened_at      TEXT NOT NULL,
    opened_after   TEXT,
    resolved_at    TEXT NOT NULL,
    resolved_after TEXT,
    resolved_how   TEXT,
    check_update   TEXT                -- as in findings: what a changed check did to it
);
CREATE INDEX idx_past_findings_finding ON past_findings(finding_id);
CREATE INDEX idx_past_findings_tenant ON past_findings(tenant_id, resolved_at);

-- When each check last gave an answer about a client, so that what it finds next can be put between two times.
CREATE TABLE checks_answered (
    tenant_id INTEGER PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    checks    TEXT NOT NULL            -- JSON: check -> [when, the ids it couldn't check then; null: too many to list]
);

-- The days of Secure Score read.
CREATE TABLE secure_score_days (
    tenant_id     INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    day           TEXT NOT NULL,       -- YYYY-MM-DD, Microsoft's own
    current_score REAL,
    max_score     REAL,
    PRIMARY KEY (tenant_id, day)
) WITHOUT ROWID;

-- A control as it was from a day on, until its next row. Every control has one on the first day kept.
CREATE TABLE secure_score_changes (
    tenant_id  INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    control    TEXT NOT NULL,
    day        TEXT NOT NULL,
    score      REAL,
    percentage REAL,
    status     TEXT,                   -- Microsoft's implementationStatus, in its words
    gone       INTEGER NOT NULL DEFAULT 0,  -- 1: Microsoft no longer lists it
    PRIMARY KEY (tenant_id, control, day)
) WITHOUT ROWID;
