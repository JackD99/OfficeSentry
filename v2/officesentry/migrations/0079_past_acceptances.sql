-- When a finding was accepted as a risk in the past (findings.py, "Past acceptances"). The finding's own row holds the
-- acceptance it has now; renewing or withdrawing it used to lose the one before, so a comparison with an earlier day,
-- the grade history and the open findings over time showed a risk accepted then as one that wasn't.

CREATE TABLE finding_acceptances (
    id             INTEGER PRIMARY KEY,
    finding_id     INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    tenant_id      INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    accepted_by    TEXT,
    accepted_at    TEXT NOT NULL,
    accepted_note  TEXT,               -- why; not known for one from the activity log
    accepted_until TEXT,               -- its review date, when it had one
    ended_at       TEXT NOT NULL,      -- when it was renewed or withdrawn
    renewed        INTEGER NOT NULL    -- 1: another acceptance took its place; 0: withdrawn
);
CREATE INDEX idx_finding_acceptances_finding ON finding_acceptances(finding_id);
CREATE INDEX idx_finding_acceptances_tenant ON finding_acceptances(tenant_id);

-- What the activity log still knows of the acceptances lost so far. It names the check and the account or item, not the
-- finding, so one that could be either of two findings is left out. It never recorded the review date.
WITH said AS (
    SELECT tenant_id, detail, action, ts, username,
           LEAD(ts) OVER (PARTITION BY tenant_id, detail ORDER BY id) AS next_ts,
           LEAD(action) OVER (PARTITION BY tenant_id, detail ORDER BY id) AS next_action
    FROM audit_log
    WHERE action IN ('finding_accepted', 'finding_unaccepted') AND tenant_id IS NOT NULL
), one AS (
    SELECT MIN(id) AS id, tenant_id, rule_key || ':' || subject AS detail
    FROM findings GROUP BY tenant_id, rule_key, subject HAVING COUNT(*) = 1
)
INSERT INTO finding_acceptances (finding_id, tenant_id, accepted_by, accepted_at, ended_at, renewed)
SELECT one.id, one.tenant_id, said.username, said.ts, said.next_ts, said.next_action = 'finding_accepted'
FROM said JOIN one ON one.tenant_id = said.tenant_id AND one.detail = said.detail
WHERE said.action = 'finding_accepted' AND said.next_ts IS NOT NULL;

-- From when they're all kept, so a page that looks further back can say one may be missing (findings.may_miss).
-- A new install has had them all from the start.
INSERT INTO settings (key, value)
SELECT 'acceptances_since', strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE EXISTS (SELECT 1 FROM findings);
