-- What somebody decided about a check with critical or high problems that a client's copy of one month leaves out
-- (month_end.decide). A month isn't approved until each one has a row here that covers it.
--
-- included 1: it's in this month's copy though nobody picked its report for the client. 0: left out, with the reason,
-- which only the team sees. severity and about (the findings' object ids, JSON) are what was decided on: a worse one, or
-- another one, is asked about again.
CREATE TABLE report_decisions (
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    period      TEXT NOT NULL,
    rule_key    TEXT NOT NULL,
    included    INTEGER NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    severity    TEXT NOT NULL,
    about       TEXT NOT NULL,
    decided_by  TEXT,
    decided_at  TEXT NOT NULL,
    PRIMARY KEY (tenant_id, period, rule_key)
);
