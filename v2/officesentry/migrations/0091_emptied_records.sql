-- Records in Hudu or IT Glue that were emptied, and whose they were (documentation/): only IDs. An emptied record
-- doesn't say, as it may be in another client's company, and the tool keeps its earlier versions. So only the same
-- client gets it back, when it's matched to that company again.
CREATE TABLE documentation_emptied (
    record_id  TEXT PRIMARY KEY,
    tenant_id  INTEGER NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    company_id TEXT NOT NULL
);
CREATE INDEX idx_documentation_emptied_tenant ON documentation_emptied(tenant_id);
