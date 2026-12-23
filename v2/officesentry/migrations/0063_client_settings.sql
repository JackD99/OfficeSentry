-- A client's own value for a setting that otherwise applies to every client (client_settings.py): how long its
-- history is kept, which alerts about it are sent, who its people contact for support. No row means the client
-- follows the setting for all clients, so nothing changes on upgrade. The client portal's choices
-- (client_portal) and a client's licence margin (tenants.price_margin) stay where they are.
--
-- value is stored as the settings table stores the same key; support_contact is JSON.
CREATE TABLE client_settings (
    tenant_id   INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    key         TEXT NOT NULL,
    value       TEXT NOT NULL,
    updated_by  TEXT,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (tenant_id, key)
) WITHOUT ROWID;
