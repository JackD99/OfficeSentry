-- Renewals to prepare (renewals.py): how many licences somebody decided to renew, and why.
--
-- One row for each subscription of a renewal, and one for each licence to add beside them. Kept by the date it renews,
-- so next year's renewal of the same subscription starts afresh. No price is kept: what it costs is worked out from the
-- licence prices as they are.
CREATE TABLE renewal_plans (
    id           INTEGER PRIMARY KEY,
    tenant_id    INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    due          TEXT NOT NULL,             -- YYYY-MM-DD, or '' when Microsoft gives no date
    subscription TEXT NOT NULL DEFAULT '',  -- Microsoft's ID for it; '' for a licence to add
    part         TEXT NOT NULL,             -- the licence's part number
    was          INTEGER,                   -- how many there were when it was saved; NULL when that wasn't known
    suggested    INTEGER,                   -- what Office Sentry suggested then; NULL when it couldn't
    quantity     INTEGER NOT NULL,
    reason       TEXT NOT NULL DEFAULT '',  -- the client reads this
    set_by       TEXT NOT NULL,
    set_at       TEXT NOT NULL,
    UNIQUE (tenant_id, due, subscription, part)
);
