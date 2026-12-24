-- The accounts an engineer has confirmed are a client's emergency accounts (emergency.py): left out of the MFA rules
-- on purpose, so the client isn't asked to decide about them. Only Microsoft's id for the account is kept. Nobody
-- outside the team is told which account it is, and nothing is written to a tenant.
CREATE TABLE emergency_accounts (
    tenant_id    INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    object_id    TEXT NOT NULL,
    confirmed_by TEXT NOT NULL,
    confirmed_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, object_id)
);
