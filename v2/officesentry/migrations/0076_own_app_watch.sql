-- Watching for misuse of Office Sentry's own Microsoft app (own_app.py), and the checklist for replacing every key
-- (key_checklist.py).
--
-- The ID of each token Microsoft gave this server lately: not the token, and no use to anyone. The client's sign-in
-- log gives the same ID, which is how a sign-in is known to be ours. Pruned after a few days.
CREATE TABLE own_app_tokens (
    token_id  TEXT PRIMARY KEY,
    issued_at TEXT NOT NULL
) WITHOUT ROWID;

-- The addresses this server signs in to Microsoft from: proven by one of the tokens above (proven_at), or said to be
-- ours by an Administrator (confirmed_*). An IPv6 one is its /64.
CREATE TABLE own_app_addresses (
    address      TEXT PRIMARY KEY,
    first_seen   TEXT NOT NULL,
    last_seen    TEXT NOT NULL,
    proven_at    TEXT,
    confirmed_at TEXT,
    confirmed_by TEXT
) WITHOUT ROWID;

-- Signs of misuse: a way to sign in as the app that Office Sentry didn't add ('secret', 'certificate',
-- 'federated'), something it may do that Office Sentry never asked for ('permission', 'role'), or a sign-in that
-- wasn't ours ('secret_used', 'certificate_used', 'federated_used', 'address').
-- subject is what tells one from the next: the credential's key ID, the certificate's thumbprint or the address.
-- detail is JSON for the page, never a key or a secret. gone_at: a credential no longer there at the last look.
-- told_at: in a security alert. known_*: an Administrator said what it is.
CREATE TABLE own_app_signs (
    id         INTEGER PRIMARY KEY,
    tenant_id  INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    client_id  TEXT NOT NULL,
    kind       TEXT NOT NULL,
    subject    TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '{}',
    first_seen TEXT NOT NULL,
    last_seen  TEXT NOT NULL,
    gone_at    TEXT,
    told_at    TEXT,
    known_at   TEXT,
    known_by   TEXT,
    note       TEXT,
    UNIQUE (tenant_id, client_id, kind, subject)
);

-- The checklist for replacing every key. One at a time is under way. baseline: the certificates' thumbprints and the
-- worker's public key ID when it was started, to tell a new key from the old one. record: how each step stood when it
-- was finished. No key or secret is in either.
CREATE TABLE key_replacements (
    id          INTEGER PRIMARY KEY,
    reason      TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    started_by  TEXT NOT NULL,
    baseline    TEXT NOT NULL,
    finished_at TEXT,
    finished_by TEXT,
    record      TEXT
);
CREATE UNIQUE INDEX idx_key_replacements_under_way ON key_replacements((1)) WHERE finished_at IS NULL;

-- state: 'done' (somebody said the old one no longer works) or 'left_out' (it doesn't apply here). What Office Sentry
-- can see for itself isn't kept: it looks again each time.
CREATE TABLE key_replacement_steps (
    replacement_id INTEGER NOT NULL REFERENCES key_replacements(id) ON DELETE CASCADE,
    step           TEXT NOT NULL,
    state          TEXT NOT NULL,
    done_at        TEXT NOT NULL,
    done_by        TEXT NOT NULL,
    PRIMARY KEY (replacement_id, step)
) WITHOUT ROWID;

-- Alerts about our app are on from the start, for whoever has already chosen which security alerts to get too.
UPDATE settings SET value = value || ',our_app' WHERE key = 'alerts.portal' AND value <> '';
