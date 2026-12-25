-- Microsoft's changes as a plan (change_plan.py, web/change_plan.py): where each client is with each change Microsoft has
-- dated, and the team's own wording of the note about it. Kept in Office Sentry's own database, never written to a
-- client's tenant. Who has it is in item_state, with everything else that's handed on.
CREATE TABLE change_status (
    tenant_id INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    change_key TEXT NOT NULL,  -- deadlines.Deadline.ref
    status TEXT NOT NULL CHECK (status IN ('planned', 'finished')),
    set_by TEXT NOT NULL,
    set_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, change_key)
);

-- Only where it was changed: a change without a row has the wording Office Sentry comes with.
CREATE TABLE change_notes (
    change_key TEXT PRIMARY KEY,
    body TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
