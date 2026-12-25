-- Old findings (old_findings.py): what the team decided about findings that have been open for months. Kept in Office
-- Sentry's own database, never written to a client's tenant and never shown to a client.
-- "Not part of our service": a note on a finding that stays open. Nothing that counts findings reads it.
ALTER TABLE findings ADD COLUMN outside_by TEXT;
ALTER TABLE findings ADD COLUMN outside_at TEXT;
ALTER TABLE findings ADD COLUMN outside_note TEXT;

-- One decision about one check's old findings, at any number of clients, so it can be undone as one.
CREATE TABLE finding_decisions (
    id       INTEGER PRIMARY KEY,
    kind     TEXT NOT NULL CHECK (kind IN ('hand', 'project', 'accept', 'outside')),
    rule_key TEXT NOT NULL,
    said     TEXT NOT NULL,             -- what was decided, in words
    note     TEXT NOT NULL DEFAULT '',  -- why, for the team
    made_by  TEXT NOT NULL,
    made_at  TEXT NOT NULL
);

-- What it covered. before: what to put back when it's undone (JSON).
CREATE TABLE finding_decision_items (
    decision_id INTEGER NOT NULL REFERENCES finding_decisions(id) ON DELETE CASCADE,
    finding_id  INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    before      TEXT NOT NULL DEFAULT '{}',
    undone_by   TEXT,
    undone_at   TEXT,
    PRIMARY KEY (decision_id, finding_id)
) WITHOUT ROWID;
CREATE INDEX finding_decision_items_finding ON finding_decision_items (finding_id);
CREATE INDEX finding_decision_items_tenant ON finding_decision_items (tenant_id);

-- Its words can be about a client, so they go when the last of its findings does (an erased client, retention).
CREATE TRIGGER finding_decision_done AFTER DELETE ON finding_decision_items
WHEN NOT EXISTS (SELECT 1 FROM finding_decision_items WHERE decision_id = OLD.decision_id)
BEGIN
    DELETE FROM finding_decisions WHERE id = OLD.decision_id;
END;
