-- Links for auditors and insurers (share_links.py, web/share.py): one evidence pack of one client, opened without
-- an account until the link expires (30 days at most) or is revoked. Only the SHA-256 digest of the link's secret
-- is stored; the link itself is shown once, when it's made. hint is its last four characters, for lists.
--
-- A link never shows live data: page is the pack's page as it was when shared, and its downloads are files in the
-- client's report history (issued_reports). It stops working when the person who made it no longer has access to
-- the client, so created_by_id is checked on every open (NULL once their account is deleted, which also stops it).
CREATE TABLE share_links (
    id             INTEGER PRIMARY KEY,
    tenant_id      INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    scheme         TEXT NOT NULL,
    title          TEXT NOT NULL,                 -- the scheme's title then
    name           TEXT NOT NULL,                 -- who it was shared with, as the page says
    token_hash     TEXT NOT NULL UNIQUE,
    hint           TEXT NOT NULL DEFAULT '',
    page           TEXT NOT NULL,                 -- the frozen page (HTML)
    created_by_id  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_by     TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    expires_at     TEXT NOT NULL,
    opens          INTEGER NOT NULL DEFAULT 0,
    last_opened_at TEXT,
    last_address   TEXT,
    revoked_at     TEXT,
    revoked_by     TEXT
);
CREATE INDEX share_links_tenant ON share_links (tenant_id);
CREATE INDEX share_links_creator ON share_links (created_by_id);

-- A link's downloads, by extension.
CREATE TABLE share_link_files (
    link_id    INTEGER NOT NULL REFERENCES share_links(id) ON DELETE CASCADE,
    ext        TEXT NOT NULL,
    issued_id  INTEGER NOT NULL REFERENCES issued_reports(id) ON DELETE CASCADE,
    PRIMARY KEY (link_id, ext)
) WITHOUT ROWID;
CREATE INDEX share_link_files_issued ON share_link_files (issued_id);

-- Links that didn't work, by address, for the last 15 minutes only: an address with too many is refused for a
-- while, so nobody can try links fast. Never what was tried.
CREATE TABLE share_refusals (
    id  INTEGER PRIMARY KEY,
    ip  TEXT NOT NULL,
    ts  TEXT NOT NULL
);
CREATE INDEX share_refusals_ip ON share_refusals (ip, ts);
