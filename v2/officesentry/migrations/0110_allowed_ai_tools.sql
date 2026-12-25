-- The AI tools an engineer has marked as allowed for a client (ai_tools.py), so the reports only point out the others.
-- reached is what the tool could reach that day, as a JSON list of words ("Email", "Files"): one that reaches more since
-- is pointed out again. Nothing is written to a tenant.
CREATE TABLE allowed_ai_tools (
    tenant_id  INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    tool       TEXT NOT NULL,
    reached    TEXT NOT NULL DEFAULT '[]',
    allowed_by TEXT NOT NULL,
    allowed_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, tool)
);
