-- One report somebody is about to email once (one_off.py): made when they ask to see it, sent from the page that shows
-- it, and gone once it's sent or a day old. Its files are the ones they looked at, so those are what goes.
-- query: the filters, sort and columns, as in the report's address. on_day: the past day it shows, or NULL for now.
-- contacts: JSON list of contact ids. about: JSON of what the page and the email say of it (one_off.About).
-- sending_at: somebody pressed Send, so a second press doesn't send it twice. error: why the last try didn't go.
CREATE TABLE report_drafts (
    id          INTEGER PRIMARY KEY,
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    report_key  TEXT NOT NULL,
    query       TEXT NOT NULL DEFAULT '',
    on_day      TEXT,
    format      TEXT NOT NULL,
    contacts    TEXT NOT NULL DEFAULT '[]',
    subject     TEXT NOT NULL,
    message     TEXT NOT NULL DEFAULT '',
    about       TEXT NOT NULL DEFAULT '{}',
    sending_at  TEXT,
    error       TEXT,
    created_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX idx_report_drafts_tenant ON report_drafts(tenant_id);

CREATE TABLE report_draft_files (
    draft_id     INTEGER NOT NULL REFERENCES report_drafts(id) ON DELETE CASCADE,
    n            INTEGER NOT NULL,
    filename     TEXT NOT NULL,
    content_type TEXT NOT NULL,
    data         BLOB NOT NULL,
    PRIMARY KEY (draft_id, n)
);
