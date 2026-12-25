-- The grade a client had when a month's reports were approved or sent (grades.keep_sent), from the client's copy, so
-- the twelve months on its Grade page keep what was said then. Every other month is worked out again from the findings
-- open at its end, with the parts and rules in force today.
--
-- ran and total are the graded checks that could run then, out of how many. A month issued again keeps the latest.
CREATE TABLE sent_grades (
    tenant_id  INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    period     TEXT NOT NULL,   -- "2026-12", the month the reports were for
    letter     TEXT NOT NULL,
    ran        INTEGER NOT NULL,
    total      INTEGER NOT NULL,
    sent_at    TEXT NOT NULL,
    PRIMARY KEY (tenant_id, period)
);
