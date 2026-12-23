-- When a release changes what a check looks for (Rule.revised), the first look with the changed check opens and
-- closes findings although nothing changed at the client. They're marked, so they aren't alerted, emailed or
-- counted as new or fixed: "opened" or "closed", empty for everything else.
ALTER TABLE findings ADD COLUMN check_update TEXT;

-- The version of each changed check a client was last judged with.
CREATE TABLE check_revisions (
    tenant_id INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    rule_key  TEXT NOT NULL,
    revised   TEXT NOT NULL,
    PRIMARY KEY (tenant_id, rule_key)
);
