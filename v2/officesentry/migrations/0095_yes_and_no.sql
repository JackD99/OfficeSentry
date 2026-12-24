-- A client's people can answer a request with a yes or a no (client_portal.py). asked keeps what was asked in the words
-- they saw, since the same recommendation can ask something else another month. SQLite can't change a CHECK, so the
-- table is made again; nothing refers to it.
CREATE TABLE client_replies_new (
    id           INTEGER PRIMARY KEY,
    tenant_id    INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    item         TEXT NOT NULL,
    title        TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('done', 'question', 'yes', 'no')),
    message      TEXT NOT NULL DEFAULT '',
    asked        TEXT NOT NULL DEFAULT '',
    user_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    username     TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    answer       TEXT NOT NULL DEFAULT '',
    answered_by  TEXT,
    answered_at  TEXT,
    withdrawn_at TEXT
);
INSERT INTO client_replies_new (id, tenant_id, item, title, kind, message, user_id, username, created_at, answer,
                                answered_by, answered_at, withdrawn_at)
SELECT id, tenant_id, item, title, kind, message, user_id, username, created_at, answer, answered_by, answered_at,
       withdrawn_at
FROM client_replies;
DROP TABLE client_replies;
ALTER TABLE client_replies_new RENAME TO client_replies;
CREATE INDEX idx_client_replies_tenant ON client_replies(tenant_id, item, created_at);
