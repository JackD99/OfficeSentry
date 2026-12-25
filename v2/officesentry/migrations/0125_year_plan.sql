-- A year's plan with costs (year_plan.py, web/year_plan.py): what the MSP said about each line, never what the line is.
--
-- A line is worked out from its record each time: a laptop, a subscription, one of Microsoft's changes or a project. The
-- primary key is that record, so nothing can be on a client's plan twice. Lines the MSP adds are here whole ('own').
-- The only price kept is the one typed as the client's: a cost that's worked out is never stored.
CREATE TABLE year_plan_lines (
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    source      TEXT NOT NULL CHECK (source IN ('laptop', 'renewal', 'change', 'project', 'own')),
    ref         TEXT NOT NULL,             -- the record's own key
    title       TEXT NOT NULL,             -- what it was called when saved, to name it once its record is gone
    detail      TEXT NOT NULL DEFAULT '',  -- for a line of the MSP's own; the client reads this
    due         TEXT NOT NULL DEFAULT '',  -- the renewal it was said of (YYYY-MM-DD): next year's starts afresh
    quarter     TEXT NOT NULL DEFAULT '',  -- 2027-Q1, or '' for when the record says
    price       REAL CHECK (price > 0),    -- the client's price, each for laptops; NULL when it isn't priced
    basis       INTEGER,                   -- how many licences the price was for
    shown       INTEGER NOT NULL DEFAULT 0,  -- the client's version has this line
    price_shown INTEGER NOT NULL DEFAULT 0,  -- and its price
    agreed_by   TEXT,                      -- never for a project, which has a status of its own (project_status)
    agreed_at   TEXT,
    set_by      TEXT NOT NULL,
    set_at      TEXT NOT NULL,
    PRIMARY KEY (tenant_id, source, ref)
);
