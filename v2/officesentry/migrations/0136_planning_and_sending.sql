-- Who stopped a scheduled email or an alert, and when, for the list that offers to start it again. A client's report
-- plan email can be stopped for that client alone: saving the plan leaves it stopped.
ALTER TABLE email_schedules ADD COLUMN stopped_by TEXT;
ALTER TABLE email_schedules ADD COLUMN stopped_at TEXT;
ALTER TABLE email_alerts ADD COLUMN stopped_by TEXT;
ALTER TABLE email_alerts ADD COLUMN stopped_at TEXT;

-- What an approver asked a colleague before approving a client's month, and the answer. For the team only: no report,
-- client portal, API answer or email has it.
CREATE TABLE review_questions (
    id           INTEGER PRIMARY KEY,
    tenant_id    INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    period       TEXT NOT NULL,
    question     TEXT NOT NULL,
    asked_by     TEXT NOT NULL,
    asked_of     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL,
    answer       TEXT NOT NULL DEFAULT '',
    answered_by  TEXT,
    answered_at  TEXT
);
CREATE INDEX idx_review_questions_month ON review_questions (tenant_id, period);
CREATE INDEX idx_review_questions_open ON review_questions (asked_of) WHERE answered_at IS NULL;
