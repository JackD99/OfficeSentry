-- The MSP's own answers to what forms ask and Microsoft 365 can't show (reports/standard_answers.py): written once,
-- and used only for the clients somebody chose. They're read as a form is built and never copied into a client's saved
-- answers (evidence_answer_overrides), which always win.
CREATE TABLE standard_answers (
    question_key TEXT PRIMARY KEY,             -- evidence_answers.QUESTIONS key
    answer       TEXT NOT NULL CHECK (answer IN ('Yes', 'Partly', 'No')),
    note         TEXT NOT NULL,                -- the text to paste
    new_clients  INTEGER NOT NULL DEFAULT 0,   -- 1: somebody chose to use it for clients added later too
    written_by   TEXT NOT NULL,                -- username: who last changed the answer or its text
    written_at   TEXT NOT NULL,
    confirmed_by TEXT,                         -- who last said it's still right, since it was written
    confirmed_at TEXT
);

-- What somebody chose for each client. A client with no row was added after the last choice: new_clients decides.
CREATE TABLE standard_answer_clients (
    question_key TEXT NOT NULL REFERENCES standard_answers(question_key) ON DELETE CASCADE,
    tenant_id    INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    used         INTEGER NOT NULL CHECK (used IN (0, 1)),
    PRIMARY KEY (question_key, tenant_id)
) WITHOUT ROWID;
CREATE INDEX idx_standard_answer_clients_tenant ON standard_answer_clients(tenant_id);

-- Who last said a client's own saved answer is still right, once it's over a year old.
ALTER TABLE evidence_answer_overrides ADD COLUMN confirmed_by TEXT;
ALTER TABLE evidence_answer_overrides ADD COLUMN confirmed_at TEXT;
