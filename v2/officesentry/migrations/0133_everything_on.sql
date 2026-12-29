-- Everything a client's reports can show is collected for every client unless somebody switches it off.
-- A client that approved reading its audit log without being asked was left waiting for somebody here to switch it on.
UPDATE audit_feeds SET wanted_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), wanted_by = 'Office Sentry'
 WHERE consented_at IS NOT NULL AND wanted_at IS NULL AND started_at IS NULL AND stopped_at IS NULL;
