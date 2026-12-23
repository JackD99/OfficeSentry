-- Connections for AI assistants (api/connections.py, Settings → AI assistants). A token now says what it's for:
-- "api" as before (the read-only API, and the MCP server), "assistant" for one person's assistant (the MCP server
-- only, as its owner) or "team" for a connection the whole team shares (the MCP server only, as nobody: it reads the
-- report areas in ``areas`` on the clients in api_token_tenants, or with ``every_client`` on every client assistants
-- may read). A team connection's user_id is the administrator who holds its token, the only person who has seen it.
-- mcp_used_at is the last request to the MCP server, so the page lists every token an assistant uses.
ALTER TABLE api_tokens ADD COLUMN purpose TEXT NOT NULL DEFAULT 'api';
ALTER TABLE api_tokens ADD COLUMN areas TEXT;
ALTER TABLE api_tokens ADD COLUMN every_client INTEGER NOT NULL DEFAULT 0;
ALTER TABLE api_tokens ADD COLUMN mcp_used_at TEXT;

CREATE TABLE api_token_tenants (
    token_id   INTEGER NOT NULL REFERENCES api_tokens(id) ON DELETE CASCADE,
    tenant_id  INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    PRIMARY KEY (token_id, tenant_id)
) WITHOUT ROWID;
CREATE INDEX api_token_tenants_tenant ON api_token_tenants (tenant_id);
