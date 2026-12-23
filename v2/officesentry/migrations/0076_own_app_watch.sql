-- Watching for misuse of Office Sentry's own Microsoft app (own_app.py), the checklist for replacing every key
-- (key_checklist.py), and limits on downloads (download_limits.py).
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

-- Files downloaded in the last hour, counted before each is made (download_limits.py). files: 10 for one covering
-- several clients (covers, how many), else 1. Emptied as they pass an hour.
CREATE TABLE download_claims (
    id        INTEGER PRIMARY KEY,
    user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tenant_id INTEGER REFERENCES tenants(id) ON DELETE CASCADE,
    files     INTEGER NOT NULL,
    covers    INTEGER NOT NULL DEFAULT 0,
    at        TEXT NOT NULL
);
CREATE INDEX idx_download_claims_user ON download_claims (user_id, at);

-- Which clients each API token has read, by hour (UTC): the clients for the last two hours, to count each once, and
-- how many for 60 days, to know what's usual for it.
CREATE TABLE api_reads (
    token_id  INTEGER NOT NULL REFERENCES api_tokens(id) ON DELETE CASCADE,
    hour      TEXT NOT NULL,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    PRIMARY KEY (token_id, hour, tenant_id)
) WITHOUT ROWID;
CREATE TABLE api_hours (
    token_id INTEGER NOT NULL REFERENCES api_tokens(id) ON DELETE CASCADE,
    hour     TEXT NOT NULL,
    clients  INTEGER NOT NULL,
    PRIMARY KEY (token_id, hour)
) WITHOUT ROWID;

-- Alerts about our app are on from the start, for whoever has already chosen which security alerts to get too.
UPDATE settings SET value = value || ',our_app' WHERE key = 'alerts.portal' AND value <> '';
