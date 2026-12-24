-- Distributor's bills (bill_file.py, bills.py): what each distributor charged the MSP in a month, to compare with the
-- licences each client has.
--
-- A bill somebody uploaded. While state is 'draft' the file's text is in raw (compressed), so its columns can be put
-- right without uploading it again. Once it's kept, raw is emptied and its lines are in bill_lines.
CREATE TABLE bills (
    id          INTEGER PRIMARY KEY,
    distributor TEXT NOT NULL COLLATE NOCASE,
    month       TEXT NOT NULL,             -- YYYY-MM: the month it's compared with
    state       TEXT NOT NULL CHECK (state IN ('draft', 'kept')),
    currency    TEXT NOT NULL DEFAULT '',  -- of the lines that don't name their own; '' when the file names none
    layout      TEXT NOT NULL DEFAULT '{}',-- JSON: the headings, and which column is which
    file_hash   TEXT NOT NULL,             -- SHA-256 of the file as it was uploaded
    lines_hash  TEXT,                      -- of what was read from it, whatever order it was in
    raw         BLOB,
    unread      INTEGER NOT NULL DEFAULT 0,-- rows with an amount or a number nobody could read
    removed     INTEGER NOT NULL DEFAULT 0,-- lines that went with a deleted client
    uploaded_by TEXT NOT NULL,
    uploaded_at TEXT NOT NULL
);
CREATE INDEX idx_bills_month ON bills(month);
CREATE UNIQUE INDEX idx_bills_once ON bills(distributor, month, lines_hash) WHERE state = 'kept';

-- What was read of each line, and nothing else that was in the file. amount is in ten-thousandths of the currency,
-- before tax, so amounts add up exactly.
CREATE TABLE bill_lines (
    id           INTEGER PRIMARY KEY,
    bill_id      INTEGER NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    row          INTEGER NOT NULL,          -- in the file, counting its first row as 1
    customer     TEXT NOT NULL,             -- as the distributor writes it
    customer_key TEXT NOT NULL,
    directory_id TEXT NOT NULL DEFAULT '',  -- the client's Microsoft tenant ID, when the file has it
    domain       TEXT NOT NULL DEFAULT '',
    product      TEXT NOT NULL,
    product_key  TEXT NOT NULL,
    code         TEXT NOT NULL DEFAULT '',
    maker        TEXT NOT NULL DEFAULT '',
    quantity     REAL NOT NULL,             -- below zero for licences taken off
    amount       INTEGER,
    currency     TEXT NOT NULL DEFAULT '',
    starts       TEXT NOT NULL DEFAULT '',  -- YYYY-MM-DD
    ends         TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL,             -- full, change or money (bill_file.py)
    charge       TEXT NOT NULL DEFAULT '',  -- the kind of charge, as the distributor writes it
    term         TEXT NOT NULL DEFAULT '',
    subscription TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_bill_lines_bill ON bill_lines(bill_id);

-- What somebody said a name on one distributor's bills means, so it's asked once.
CREATE TABLE bill_names (
    id          INTEGER PRIMARY KEY,
    distributor TEXT NOT NULL COLLATE NOCASE,
    kind        TEXT NOT NULL CHECK (kind IN ('client', 'product')),
    key         TEXT NOT NULL,
    name        TEXT NOT NULL,
    tenant_id   INTEGER REFERENCES tenants(id) ON DELETE CASCADE,
    part        TEXT,                       -- a licence's part number
    left_out    INTEGER NOT NULL DEFAULT 0, -- 1: not a client here, or not a Microsoft 365 licence
    set_by      TEXT NOT NULL,
    set_at      TEXT NOT NULL,
    UNIQUE (distributor, kind, key)
);
CREATE INDEX idx_bill_names_tenant ON bill_names(tenant_id);

-- Licences a client buys somewhere whose bill isn't uploaded: from Microsoft itself, say.
CREATE TABLE bill_elsewhere (
    id        INTEGER PRIMARY KEY,
    tenant_id INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    licence   TEXT NOT NULL,                -- its name; '' for every licence the client has
    quantity  INTEGER,                      -- NULL: however many are missing from the bills
    note      TEXT NOT NULL DEFAULT '',
    set_by    TEXT NOT NULL,
    set_at    TEXT NOT NULL,
    UNIQUE (tenant_id, licence)
);
