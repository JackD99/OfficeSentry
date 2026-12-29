-- A client group's value for a setting that otherwise applies to every client (client_settings.py). It reaches every
-- client in the group that has no value of its own (client_settings). Nothing is set for any group on upgrade.
--
-- value is stored as client_settings stores the same key, and price_margin as tenants.price_margin does.
CREATE TABLE group_settings (
    group_id    INTEGER NOT NULL REFERENCES tenant_groups(id) ON DELETE CASCADE,
    key         TEXT NOT NULL,
    value       TEXT NOT NULL,
    updated_by  TEXT,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (group_id, key)
) WITHOUT ROWID;

-- Where two of a client's groups set the same thing, the one with the lower rank wins. A group gets the next rank with
-- its first setting, so a new one never overrules a group that was there before. NULL until then.
ALTER TABLE tenant_groups ADD COLUMN settings_rank INTEGER;
