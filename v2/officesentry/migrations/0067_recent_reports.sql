-- The reports each member of staff opened last (web/recent.py), newest highest id: the jump box, the Reports page and
-- the report menus list them. Which report on which client (NULL: across every client), and nothing about when, so
-- it goes with the person and with the client. Only the newest few are kept per person.
CREATE TABLE recent_reports (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tenant_id   INTEGER REFERENCES tenants(id) ON DELETE CASCADE,
    report_key  TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_recent_reports ON recent_reports(user_id, COALESCE(tenant_id, 0), report_key);
CREATE INDEX idx_recent_reports_tenant ON recent_reports(tenant_id);
