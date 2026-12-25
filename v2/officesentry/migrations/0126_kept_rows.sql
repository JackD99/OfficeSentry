-- Every row of each report, kept ready by the worker for the pages that list them for every client
-- (reports/kept_rows.py). kept_reports says what a client's report was built from, and what it holds besides rows;
-- kept_tables has the rows of each of its tables, as compressed JSON.
-- Both go with the client they're about, and a backup being restored empties them.
CREATE TABLE kept_reports (
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    report      TEXT NOT NULL,
    fixed       TEXT NOT NULL,  -- what has to be the same for the rows to be shown at all: the code and the settings
    fingerprint TEXT NOT NULL,  -- and what they're the latest of: the last collection, the day
    head        BLOB NOT NULL,  -- compressed JSON, as the rows are
    built_at    TEXT NOT NULL,
    PRIMARY KEY (tenant_id, report)
);

CREATE TABLE kept_tables (
    tenant_id INTEGER NOT NULL,
    report    TEXT NOT NULL,
    place     INTEGER NOT NULL,  -- which of the report's tables, from 0
    data      BLOB NOT NULL,
    PRIMARY KEY (tenant_id, report, place),
    FOREIGN KEY (tenant_id, report) REFERENCES kept_reports(tenant_id, report) ON DELETE CASCADE
);
