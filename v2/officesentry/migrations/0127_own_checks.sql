-- Our own checks (own_checks.py): a report's table and a filter that should leave no rows, made by the MSP. Kept in
-- Office Sentry's own database and never written to a client's tenant.
-- AUTOINCREMENT: a deleted check's number names it in standards, hand-offs and links, so it's never given to another.
CREATE TABLE own_checks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- how things should be
    problem     TEXT NOT NULL,                        -- what's wrong when they aren't
    severity    TEXT NOT NULL CHECK (severity IN ('critical', 'high', 'medium', 'low')),
    advice      TEXT NOT NULL,                        -- what to do
    report_key  TEXT NOT NULL,
    table_slug  TEXT NOT NULL,
    table_title TEXT NOT NULL,
    query       TEXT NOT NULL,                        -- the filter, as a report page has it (reports/views.py)
    columns     TEXT NOT NULL DEFAULT '{}',           -- the columns it reads, {slug: name}, as they were called then
    everyone    INTEGER NOT NULL DEFAULT 0,           -- 1: every client. 0: those in own_check_groups
    alerts      INTEGER NOT NULL DEFAULT 1,
    shared      INTEGER NOT NULL DEFAULT 0,           -- 1: clients see it too, where their portal shows the report
    version     INTEGER NOT NULL DEFAULT 1,           -- goes up when what it looks for changes
    created_by  TEXT,
    created_at  TEXT NOT NULL,
    updated_by  TEXT,
    updated_at  TEXT NOT NULL
);

CREATE TABLE own_check_groups (
    check_id INTEGER NOT NULL REFERENCES own_checks(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES tenant_groups(id) ON DELETE CASCADE,
    PRIMARY KEY (check_id, group_id)
) WITHOUT ROWID;
CREATE INDEX own_check_groups_group ON own_check_groups (group_id);

-- How the last look at each client went.
CREATE TABLE own_check_results (
    check_id  INTEGER NOT NULL REFERENCES own_checks(id) ON DELETE CASCADE,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    version   INTEGER NOT NULL,               -- of the check: a result of an earlier one says nothing about it now
    status    TEXT NOT NULL CHECK (status IN ('pass', 'fail', 'unavailable')),
    reason    TEXT NOT NULL DEFAULT '',       -- why it couldn't run, or what it couldn't tell
    judged_at TEXT NOT NULL,
    read_at   TEXT,                           -- when the oldest of what it read was read
    judged_as TEXT,                           -- the version and the columns naming its rows, at the last look that worked
    PRIMARY KEY (check_id, tenant_id)
) WITHOUT ROWID;
CREATE INDEX own_check_results_tenant ON own_check_results (tenant_id);

-- Apart from findings on purpose: nothing that counts, grades or sends those can take one of these for one.
CREATE TABLE own_findings (
    id             INTEGER PRIMARY KEY,
    check_id       INTEGER NOT NULL REFERENCES own_checks(id) ON DELETE CASCADE,
    tenant_id      INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    version        INTEGER NOT NULL,          -- of the check that found it last: an earlier one's isn't shown
    item           TEXT NOT NULL,             -- what the row is about: [[id, name], ...] for each column naming it (JSON).
                                              -- Not unique: two people can have one name
    subject        TEXT NOT NULL,
    detail         TEXT NOT NULL DEFAULT '',
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    opened_at      TEXT,                      -- when it came or came back; NULL: there at the first look, so not news
    resolved_at    TEXT,
    accepted_by    TEXT,
    accepted_at    TEXT,
    accepted_note  TEXT,
    accepted_until TEXT,
    accepted_owner INTEGER REFERENCES users(id) ON DELETE SET NULL,
    post_due       INTEGER NOT NULL DEFAULT 0, -- Teams, Slack or a webhook is still to be told
    mail_due       INTEGER NOT NULL DEFAULT 0  -- and the people with alert emails
);
CREATE INDEX own_findings_check ON own_findings (check_id, tenant_id);
CREATE INDEX own_findings_tenant ON own_findings (tenant_id, resolved_at);
