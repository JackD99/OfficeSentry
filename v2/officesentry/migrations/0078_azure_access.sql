-- Azure for one client (azure.py): off until somebody switches it on for that client. A client with no row has never
-- been asked about.
--
-- on_at/by: a member of staff wants it for this client. confirmed_at: Office Sentry signed in and Azure listed at
-- least one of the client's own subscriptions, so its Reader role is there; nothing is collected before that.
-- off_at/by: switched off since. checked_at, check_error and subscriptions: the last look, why it didn't work (NULL
-- when it did) and how many subscriptions it could see.
CREATE TABLE azure_access (
    tenant_id     INTEGER PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    on_at         TEXT,
    on_by         TEXT,
    confirmed_at  TEXT,
    off_at        TEXT,
    off_by        TEXT,
    checked_at    TEXT,
    check_error   TEXT,
    subscriptions INTEGER,
    created_at    TEXT NOT NULL
);
