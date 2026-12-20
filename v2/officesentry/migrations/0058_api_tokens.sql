-- The read-only API (api/tokens.py, web/api.py): personal access tokens for staff. Each token belongs to one
-- person and never sees more than they do: every request is checked against that person's role, grants and
-- overrides as they are at that moment, as their pages are. Only the token's SHA-256 digest is stored, as for
-- sessions; the token itself is shown once, when it's made. hint is its last four characters, for lists.
CREATE TABLE api_tokens (
    id             INTEGER PRIMARY KEY,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    token_hash     TEXT NOT NULL UNIQUE,
    hint           TEXT NOT NULL DEFAULT '',
    scopes         TEXT NOT NULL DEFAULT 'read',  -- space-separated; 2.7.0 has "read" only
    created_at     TEXT NOT NULL,
    expires_at     TEXT NOT NULL,                 -- every token expires: 90 days by default, a year at most
    last_used_at   TEXT,
    last_address   TEXT,
    revoked_at     TEXT,
    revoked_by     TEXT
);
CREATE INDEX api_tokens_user ON api_tokens (user_id);

-- Requests with a token that didn't work, by address, for the last 15 minutes only (bearer.py): an address
-- with too many is refused for a while, so nobody can try tokens fast. Never the token that was tried.
CREATE TABLE api_refusals (
    id  INTEGER PRIMARY KEY,
    ip  TEXT NOT NULL,
    ts  TEXT NOT NULL
);
CREATE INDEX api_refusals_ip ON api_refusals (ip, ts);

-- Requests per token and minute, for the last few minutes only (web/api.py): a token past its limit waits for
-- the next minute. Kept here rather than in memory so the portal's worker processes share one count.
CREATE TABLE api_usage (
    token_id  INTEGER NOT NULL REFERENCES api_tokens(id) ON DELETE CASCADE,
    minute    TEXT NOT NULL,                     -- 2026-12-20T17:05
    requests  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (token_id, minute)
) WITHOUT ROWID;

-- Making and using tokens is a capability (permissions.py, "api.tokens"). The built-in staff roles that hold
-- every "see" capability get it, as the code's templates have it; a role an MSP changed gets it too, since it
-- only reads what that role already sees. The API itself stays off until an admin turns it on (setting
-- api.enabled).
UPDATE roles SET capabilities = json_insert(capabilities, '$[#]', 'api.tokens')
    WHERE key IN ('team_leader', 'second_line', 'auditor')
      AND json_valid(capabilities)
      AND NOT EXISTS (SELECT 1 FROM json_each(roles.capabilities) WHERE value = 'api.tokens');
