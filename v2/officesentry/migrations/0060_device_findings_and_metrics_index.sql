-- The check that Conditional Access requires a managed device (ca_device_required) reported every enabled
-- account, guests and break-glass ones included. It now reports one finding when no policy requires a device,
-- so the next collection would mark the old ones fixed, and the month's review would claim fixes nobody made.
-- They go instead. A finding someone accepted, noted, handed over or snoozed stays and resolves as usual.
DELETE FROM findings
WHERE rule_key = 'ca_device_required'
  AND resolved_at IS NULL
  AND accepted_at IS NULL
  AND note IS NULL
  AND handed_to IS NULL
  AND snoozed_until IS NULL;

-- Deleting a run clears metrics.run_id. Without an index each one read the whole table, so deleting a client,
-- or pausing one with a collection queued, could hold the database for minutes or longer on a large install.
CREATE INDEX idx_metrics_run ON metrics(run_id);
