-- Scheduled emails check who may still get them, and saved views can go out only when a list has something new.

-- When the account with this address was deleted: an address with no account looks like a shared mailbox, so this is what
-- keeps a leaver's address from getting everything again (mail_access.py).
ALTER TABLE contacts ADD COLUMN account_gone_at TEXT;
UPDATE contacts SET account_gone_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.username = contacts.email COLLATE NOCASE
                  OR u.entra_upn = contacts.email COLLATE NOCASE)
  AND EXISTS (SELECT 1 FROM audit_log a WHERE a.action = 'user_deleted' AND a.detail = contacts.email COLLATE NOCASE
              AND a.ts >= contacts.created_at);

-- What somebody decided about an address that would otherwise be left out. reason 'gone': its account is disabled or
-- deleted, whichever email it is. reason 'access': its account can't open what this email sends (neither id: the alerts
-- about changes that go to the whole team). 'keep' goes on sending; 'leave' only takes it off the list to look at.
CREATE TABLE contact_choices (
    id          INTEGER PRIMARY KEY,
    contact_id  INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    reason      TEXT NOT NULL CHECK (reason IN ('gone', 'access')),
    schedule_id INTEGER REFERENCES email_schedules(id) ON DELETE CASCADE,
    alert_id    INTEGER REFERENCES email_alerts(id) ON DELETE CASCADE,
    choice      TEXT NOT NULL CHECK (choice IN ('keep', 'leave')),
    decided_by  TEXT NOT NULL,
    decided_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_contact_choices ON contact_choices(contact_id, reason, IFNULL(schedule_id, 0),
                                                           IFNULL(alert_id, 0));
CREATE INDEX idx_contact_choices_schedule ON contact_choices(schedule_id);
CREATE INDEX idx_contact_choices_alert ON contact_choices(alert_id);

-- Who an email wasn't sent to, and why, in words.
ALTER TABLE email_deliveries ADD COLUMN left_out TEXT NOT NULL DEFAULT '';

-- The name of the client group an email covered, once that group is deleted: it stays paused until somebody chooses again.
ALTER TABLE email_schedules ADD COLUMN group_deleted TEXT;

-- Saved views only when there's something new (new_rows.py). every_weekday: Monday to Friday, whatever frequency says
-- (its CHECK can't be widened without rebuilding a table others point at).
ALTER TABLE email_schedules ADD COLUMN only_new INTEGER NOT NULL DEFAULT 0;
ALTER TABLE email_schedules ADD COLUMN every_weekday INTEGER NOT NULL DEFAULT 0;

-- One saved view of one email, for one client: its last good check, and how the latest one went.
CREATE TABLE view_checks (
    id            INTEGER PRIMARY KEY,
    view_id       INTEGER NOT NULL REFERENCES email_schedule_views(id) ON DELETE CASCADE,
    tenant_id     INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    filter        TEXT NOT NULL DEFAULT '',    -- the report and the view's filter the starting point is for
    key_mark      TEXT NOT NULL DEFAULT '',    -- says which key made the codes, so losing it starts again
    version       TEXT NOT NULL DEFAULT '',    -- Office Sentry's own, then: an update can add a table
    checked_at    TEXT,                        -- the last good check; NULL: no starting point yet
    sources       TEXT NOT NULL DEFAULT '{}',  -- JSON: what was read for it, when, and what was missing
    to_say        TEXT NOT NULL DEFAULT '',    -- a new starting point the next email mentions
    tried_at      TEXT NOT NULL,               -- the latest check, good or not
    problem       TEXT NOT NULL DEFAULT '',    -- why the latest one couldn't be done; '' when it was
    problem_since TEXT,                        -- when the first of the checks in a row that couldn't be done was
    told_at       TEXT                         -- when the team was told about it
);
CREATE UNIQUE INDEX idx_view_checks ON view_checks(view_id, tenant_id);
CREATE INDEX idx_view_checks_tenant ON view_checks(tenant_id);

-- The rows a list had at its last good check: a keyed code for each, never what the row says.
CREATE TABLE view_check_rows (
    check_id INTEGER NOT NULL REFERENCES view_checks(id) ON DELETE CASCADE,
    tbl      TEXT NOT NULL,             -- the table, by its slug
    named_by TEXT NOT NULL,             -- JSON: the columns that name its rows
    codes    BLOB NOT NULL,
    PRIMARY KEY (check_id, tbl)
) WITHOUT ROWID;
