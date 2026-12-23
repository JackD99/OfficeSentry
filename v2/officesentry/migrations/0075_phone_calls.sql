-- Phone calls (2.10) has a capability of its own, "reports.calls", because it shows how much each person at a client
-- rings. Only the built-in roles that explain a bill get it, and only while they're as they were made: a role an MSP
-- changed keeps what the MSP chose. Administrators hold everything already.
UPDATE roles SET capabilities = json_insert(capabilities, '$[#]', 'reports.calls')
    WHERE key IN ('team_leader', 'account_manager')
      AND updated_at IS NULL
      AND json_valid(capabilities)
      AND NOT EXISTS (SELECT 1 FROM json_each(roles.capabilities) WHERE value = 'reports.calls');

-- Two more said "every report", which is no longer so.
UPDATE roles SET description = 'Every report on their clients except phone calls; refreshes data, accepts risks, sets up emails and reviews month-end.'
    WHERE key = 'second_line'
      AND description = 'Every report on their clients; refreshes data, accepts risks, sets up emails and reviews month-end.';
UPDATE roles SET description = 'Read-only: every report on their clients except phone calls, and downloads. Nothing to change.'
    WHERE key = 'auditor'
      AND description = 'Read-only: every report and download on their clients, nothing to change.';
