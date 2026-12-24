-- Hudu and IT Glue (documentation/): one record per client in the MSP's own documentation tool. Off until an admin
-- connects one, and then for each client until somebody switches it on. The connection is in settings
-- ("documentation.*"), with its key encrypted.

-- The companies (Hudu) or organisations (IT Glue) read at the last check, to match clients to.
CREATE TABLE documentation_companies (
    company_id TEXT PRIMARY KEY,
    name       TEXT NOT NULL
);

-- A client's match, and its record there.
--
-- on_at/by: somebody switched it on; NULL while it's only matched. record_id, record_url: the record Office Sentry
-- made in company_id; NULL until there is one. digest: what the record says, without its date, so an unchanged one
-- isn't written every night. seen: a fingerprint of the whole record as it read back after the last write, so an edit
-- by anyone else shows. creating_at: a record is being made and its ID isn't known yet, so a try cut short is found
-- again instead of making a second one. sent_at: the last write. checked_at: the last look, whether or not it wrote.
-- sending: the words of the last write, kept from just before it, so one that was cut off can be told from somebody's
-- edit. there: a fingerprint of the record as it was when it stopped. Choosing to replace it covers that and nothing
-- newer (sending is 'replace:' and the fingerprint until the write). ignored: records left to people when somebody chose
-- to have a new one made, so none is taken for the client's again.
-- A client that's switched off keeps its record's columns, so switching it on again goes on with the same record.
--
-- problem: why it stopped or failed, in words. stopped: 'edited', 'gone', ... when a person has to decide; NULL when
-- it's tried again by itself, at retry_at. On a client that's off, problem says what to look at first.
CREATE TABLE documentation_clients (
    tenant_id    INTEGER PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    company_id   TEXT NOT NULL,
    company_name TEXT NOT NULL,
    matched_by   TEXT,
    matched_at   TEXT NOT NULL,
    on_at        TEXT,
    on_by        TEXT,
    record_id    TEXT,
    record_url   TEXT,
    digest       TEXT,
    seen         TEXT,
    sending      TEXT,
    there        TEXT,
    ignored      TEXT NOT NULL DEFAULT '',
    creating_at  TEXT,
    sent_at      TEXT,
    checked_at   TEXT,
    problem      TEXT,
    stopped      TEXT,
    attempts     INTEGER NOT NULL DEFAULT 0,
    retry_at     TEXT
);

-- Records nothing keeps up to date any more, waiting for their last write: 'mark' says when they stopped, 'empty'
-- takes the client's details out (it was in the wrong company, or somebody asked). A row outlives its client, so it
-- holds what's needed to do it and no tenant_id. It goes once it's done, or when somebody dismisses it.
CREATE TABLE documentation_leftovers (
    id           INTEGER PRIMARY KEY,
    record_id    TEXT UNIQUE,                 -- NULL: making it was cut off, so it's found by its reference, if it's there
    record_url   TEXT,
    record_name  TEXT NOT NULL,
    company_id   TEXT NOT NULL,
    company_name TEXT NOT NULL,
    reference    TEXT NOT NULL,
    seen         TEXT,
    sending      TEXT,
    what         TEXT NOT NULL CHECK (what IN ('mark', 'empty')),
    asked_by     TEXT,
    created_at   TEXT NOT NULL,
    problem      TEXT,
    attempts     INTEGER NOT NULL DEFAULT 0,
    retry_at     TEXT                         -- NULL once it has given up and waits for a person
);
