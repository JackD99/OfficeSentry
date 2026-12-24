-- When each client had its first report, which is set out as a starting point, and its second, which says what has
-- improved since (first_reports.py). A client with no row hasn't had one yet.
-- first_period, second_period: the period that report was for ("2027-01", "2027-W02"). It stays the first, or the
-- second, when it's sent again. first_period is NULL for a client that had reports before this was kept: it never
-- gets a starting point.
-- source: 'before' the update that added this, 'sent' by Office Sentry, sent by 'hand' and marked so, or somebody
-- 'said' the client had reports before.
-- facts: what the first one said, as JSON: the checks that needed attention, the figures and what to do first.
CREATE TABLE first_reports (
    tenant_id     INTEGER PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    source        TEXT NOT NULL CHECK (source IN ('before', 'sent', 'hand', 'said')),
    first_at      TEXT,
    first_period  TEXT,
    second_at     TEXT,
    second_period TEXT,
    facts         TEXT NOT NULL DEFAULT '{}'
);

-- Clients that have had a report: emailed, issued, downloaded to send by hand, or read by the client's own people
-- in the portal. One added before the activity log begins may have had one that nothing remembers, so it counts too.
INSERT INTO first_reports (tenant_id, source)
SELECT t.id, 'before' FROM tenants t
WHERE EXISTS (SELECT 1 FROM email_deliveries d WHERE d.tenant_id = t.id AND d.kind = 'report'
              AND (d.status = 'sent' OR d.error LIKE 'Not confirmed:%'))
   OR EXISTS (SELECT 1 FROM issued_reports i WHERE i.tenant_id = t.id)
   OR EXISTS (SELECT 1 FROM email_schedules s WHERE s.tenant_id = t.id AND s.last_sent_at IS NOT NULL)
   OR EXISTS (SELECT 1 FROM audit_log a WHERE a.tenant_id = t.id AND a.action = 'report_downloaded')
   OR EXISTS (SELECT 1 FROM user_tenants ut JOIN users u ON u.id = ut.user_id
              WHERE ut.tenant_id = t.id AND u.role = 'client' AND u.last_login_at IS NOT NULL)
   OR NOT EXISTS (SELECT 1 FROM audit_log a WHERE a.ts <= t.created_at);
