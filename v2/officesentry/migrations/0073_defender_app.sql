-- The Defender app (defender_app.py): a second small app, like the audit log add-on's, that reads Defender for
-- Endpoint for the clients that have it.
--
-- app_connections.kind gains 'defender'. SQLite can't change a CHECK, and making the table again would run its
-- foreign keys (ON DELETE SET NULL on tenants), so the column is made again instead: same name, values and default.
ALTER TABLE app_connections ADD COLUMN new_kind TEXT NOT NULL DEFAULT 'main'
    CHECK (new_kind IN ('main', 'audit', 'defender'));
UPDATE app_connections SET new_kind = kind;
ALTER TABLE app_connections DROP COLUMN kind;
ALTER TABLE app_connections RENAME COLUMN new_kind TO kind;

-- One row per client asked to approve it. approved_at only says someone came back from Microsoft's consent page
-- through the client's link; consented_at is set by signing in as the app, and granted is the permissions Microsoft
-- put in that sign-in's token (a JSON list of Microsoft's names).
CREATE TABLE defender_approvals (
    tenant_id      INTEGER PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    connection_id  INTEGER REFERENCES app_connections(id) ON DELETE SET NULL,
    sent_at        TEXT,
    sent_by        TEXT,
    approved_at    TEXT,
    consented_at   TEXT,
    granted        TEXT,
    checked_at     TEXT,
    check_error    TEXT,
    created_at     TEXT NOT NULL
);
