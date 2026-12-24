-- Seats to bill (seats.py, seat_records.py): how many people, computers and shared mailboxes each client has, beside
-- the number agreed with them.
--
-- What was agreed, and its price a seat a month, from a month on. The one in force in a month is the latest from it or
-- before, so a change next year leaves this year's months as they were. agreed NULL: nothing is agreed from then.
-- price_minor is in hundredths of the currency (pence), so amounts add up exactly; NULL when none was entered.
CREATE TABLE seat_agreements (
    id          INTEGER PRIMARY KEY,
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    line        TEXT NOT NULL,          -- people, computers or mailboxes (seats.LINES)
    from_month  TEXT NOT NULL,          -- YYYY-MM
    agreed      INTEGER,
    price_minor INTEGER,
    set_by      TEXT NOT NULL,
    set_at      TEXT NOT NULL,
    UNIQUE (tenant_id, line, from_month)
);

-- One account, computer or mailbox the MSP decided about by hand, whatever the rules say.
CREATE TABLE seat_choices (
    id          INTEGER PRIMARY KEY,
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    line        TEXT NOT NULL,
    object_id   TEXT NOT NULL,
    name        TEXT NOT NULL,          -- as it was then, for one that has since gone
    counts      INTEGER NOT NULL,       -- 1: always count it; 0: never
    note        TEXT NOT NULL DEFAULT '',
    set_by      TEXT NOT NULL,
    set_at      TEXT NOT NULL,
    UNIQUE (tenant_id, line, object_id)
);

-- A month's count as it was billed. A row is never changed, except that its names go once their time is up
-- (retention.seat_months): counting a month again adds another version, and the earlier one stays.
CREATE TABLE seat_months (
    id          INTEGER PRIMARY KEY,
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    month       TEXT NOT NULL,          -- YYYY-MM
    version     INTEGER NOT NULL,       -- 1, then one more each time the month is recorded again
    reason      TEXT NOT NULL DEFAULT '',  -- why it was recorded again
    currency    TEXT NOT NULL,
    figures     TEXT NOT NULL,          -- JSON, by line: count, as_of, problem, agreed, price_minor
    rules       TEXT NOT NULL,          -- JSON: the rules it was counted by, in words
    items       BLOB,                   -- compressed JSON: who and what was counted or left out, and why; NULL once gone
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE (tenant_id, month, version)
);
CREATE INDEX idx_seat_months_month ON seat_months(month, tenant_id);

-- What was agreed and what it costs is the MSP's own business, so seeing it is a capability of its own, and so is
-- changing it. Only the built-in roles that look after an account get them, and only while they're as they were made: a
-- role an MSP changed keeps what the MSP chose. Administrators hold everything already.
UPDATE roles SET capabilities = json_insert(capabilities, '$[#]', 'billing.view')
    WHERE key IN ('team_leader', 'account_manager')
      AND updated_at IS NULL
      AND json_valid(capabilities)
      AND NOT EXISTS (SELECT 1 FROM json_each(roles.capabilities) WHERE value = 'billing.view');
UPDATE roles SET capabilities = json_insert(capabilities, '$[#]', 'billing.manage')
    WHERE key IN ('team_leader', 'account_manager')
      AND updated_at IS NULL
      AND json_valid(capabilities)
      AND NOT EXISTS (SELECT 1 FROM json_each(roles.capabilities) WHERE value = 'billing.manage');
