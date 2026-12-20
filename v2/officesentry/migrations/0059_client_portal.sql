-- The client portal (client_portal.py, web/client_portal.py): what a client's own people see, and what they say
-- back about their recommendations. Kept in Office Sentry's own database; nothing is written to a tenant.
--
-- What a client's people see: one row for every client (tenant_id and group_id both NULL), one per client group
-- that has its own choice, and one per client that has its own. A client's own row wins, then its groups' rows
-- (a client in several sees only what every one of them shows), then the row for every client, then Office Sentry's
-- suggested set. shows is JSON: {"pages": [...], "reports": "all" or [...], "schemes": "all" or [...]}.
CREATE TABLE client_portal (
    id          INTEGER PRIMARY KEY,
    tenant_id   INTEGER UNIQUE REFERENCES tenants(id) ON DELETE CASCADE,
    group_id    INTEGER UNIQUE REFERENCES tenant_groups(id) ON DELETE CASCADE,
    shows       TEXT NOT NULL,
    updated_by  TEXT,
    updated_at  TEXT NOT NULL,
    CHECK (tenant_id IS NULL OR group_id IS NULL)
);
-- At most one row for every client.
CREATE UNIQUE INDEX idx_client_portal_default ON client_portal((1)) WHERE tenant_id IS NULL AND group_id IS NULL;

-- An install that already has client accounts keeps showing them every page, report and evidence scheme, as
-- before, until someone picks a set. Other installs start with the suggested set.
INSERT INTO client_portal (tenant_id, group_id, shows, updated_by, updated_at)
SELECT NULL, NULL,
       '{"pages": ["review", "grade", "findings", "replies", "history", "changes", "users", "emails"], "reports": "all", "schemes": "all"}',
       'upgrade', strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE EXISTS (SELECT 1 FROM users WHERE role = 'client');

-- What a client's people said about a recommendation on their home page: done on their side, or a question.
-- item is check:<rule key> or action:<report_actions id>; title is what they saw then, so the team knows what it
-- was about after the recommendation has gone. The team answers on the client's Client portal page; the answer
-- shows to the client beside the recommendation. A reply someone takes back is kept as withdrawn.
CREATE TABLE client_replies (
    id           INTEGER PRIMARY KEY,
    tenant_id    INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    item         TEXT NOT NULL,
    title        TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('done', 'question')),
    message      TEXT NOT NULL DEFAULT '',
    user_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    username     TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    answer       TEXT NOT NULL DEFAULT '',
    answered_by  TEXT,
    answered_at  TEXT,
    withdrawn_at TEXT
);
CREATE INDEX idx_client_replies_tenant ON client_replies(tenant_id, item, created_at);

-- "See as this client": a member of staff looking at one client's portal the way its people see it, on this
-- browser only, until they go back. Nothing can be changed meanwhile.
ALTER TABLE sessions ADD COLUMN see_as INTEGER REFERENCES tenants(id) ON DELETE SET NULL;
