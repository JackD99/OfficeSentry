-- Tickets in ConnectWise PSA (connectwise.py) and HaloPSA (halopsa.py) from Office Sentry's alerts. The same tables as
-- Autotask's (0056_autotask.sql, which says what each column is), one set for each, since ticketing.py works them all.
-- The connection (its keys encrypted) and the ticket defaults are settings (connectwise.*, halopsa.*).

CREATE TABLE connectwise_companies (
    tenant_id INTEGER PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    company_id INTEGER NOT NULL,
    company_name TEXT NOT NULL,
    mapped_by TEXT,
    mapped_at TEXT NOT NULL,
    checked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE connectwise_company_list (
    company_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    company_type INTEGER
);

CREATE TABLE connectwise_tickets (
    id INTEGER PRIMARY KEY,
    tenant_id INTEGER REFERENCES tenants(id) ON DELETE CASCADE,
    event TEXT NOT NULL,
    alert_key TEXT,
    title TEXT NOT NULL,
    company_id INTEGER NOT NULL,
    payload TEXT NOT NULL,
    ticket_id INTEGER,
    ticket_number TEXT,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    retry_at TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT,
    resolved_at TEXT,
    details TEXT,
    old_account INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX connectwise_tickets_retry ON connectwise_tickets (retry_at) WHERE retry_at IS NOT NULL;
CREATE INDEX connectwise_tickets_tenant ON connectwise_tickets (tenant_id, id);
CREATE INDEX connectwise_tickets_key ON connectwise_tickets (alert_key) WHERE resolved_at IS NULL;

CREATE TABLE halopsa_companies (
    tenant_id INTEGER PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    company_id INTEGER NOT NULL,
    company_name TEXT NOT NULL,
    mapped_by TEXT,
    mapped_at TEXT NOT NULL,
    checked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE halopsa_company_list (
    company_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    company_type INTEGER
);

CREATE TABLE halopsa_tickets (
    id INTEGER PRIMARY KEY,
    tenant_id INTEGER REFERENCES tenants(id) ON DELETE CASCADE,
    event TEXT NOT NULL,
    alert_key TEXT,
    title TEXT NOT NULL,
    company_id INTEGER NOT NULL,
    payload TEXT NOT NULL,
    ticket_id INTEGER,
    ticket_number TEXT,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    retry_at TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT,
    resolved_at TEXT,
    details TEXT,
    old_account INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX halopsa_tickets_retry ON halopsa_tickets (retry_at) WHERE retry_at IS NOT NULL;
CREATE INDEX halopsa_tickets_tenant ON halopsa_tickets (tenant_id, id);
CREATE INDEX halopsa_tickets_key ON halopsa_tickets (alert_key) WHERE resolved_at IS NULL;

-- For all three. details is what still has to be added to a created ticket as a hidden note, NULL when there's nothing.
-- old_account is 1 for a ticket made before the desk was connected to another account: its ID says nothing there.
ALTER TABLE autotask_tickets ADD COLUMN details TEXT;
ALTER TABLE autotask_tickets ADD COLUMN old_account INTEGER NOT NULL DEFAULT 0;
-- checked is 1 once a person chose the company, or said that it's right though the client is called something else.
-- Before this, saving the page kept every guess on it, so what's there is asked about once.
ALTER TABLE autotask_companies ADD COLUMN checked INTEGER NOT NULL DEFAULT 0;
