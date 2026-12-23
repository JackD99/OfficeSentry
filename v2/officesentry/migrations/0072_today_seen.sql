-- What each member of staff has seen on Today (today_seen.py): a line they opened or marked as seen, and when. The
-- finding, collection or deadline behind it never changes. `parts` is what the line was about then (short hashes), so
-- one more deadline or failure makes it new again. It goes with the person and with the client.
CREATE TABLE today_seen (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tenant_id  INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    item_key   TEXT NOT NULL,
    seen_at    TEXT NOT NULL,
    parts      TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, tenant_id, item_key)
) WITHOUT ROWID;
CREATE INDEX idx_today_seen_tenant ON today_seen(tenant_id);

-- Where a person's Today starts: anything older was there before their first visit. Someone who already used Today
-- starts from their last visit, so nothing they had been shown turns new.
ALTER TABLE users ADD COLUMN today_from TEXT;
UPDATE users SET today_from = today_opened_at;
