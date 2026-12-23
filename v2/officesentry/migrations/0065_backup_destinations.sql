-- Where copies of the backups go besides this server (cloud_backups.py). Only settings: which copies are there,
-- and whether they arrived, is in the worker's own record, which the portal can't write.
CREATE TABLE backup_destinations (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,             -- a key of cloud_backups.PROVIDERS
    endpoint TEXT NOT NULL,             -- https://s3.eu-central-003.backblazeb2.com
    region TEXT NOT NULL,
    bucket TEXT NOT NULL,
    folder TEXT NOT NULL,               -- this install's own folder in the bucket
    key_id TEXT NOT NULL,
    secret_enc TEXT NOT NULL,           -- sealed to the worker (tenant_keys.py), so the portal can't read it back
    recovery_public TEXT NOT NULL,      -- age1...: copies are encrypted to it; its other half is never on the server
    old_key_leaked INTEGER NOT NULL DEFAULT 0,  -- somebody else may have the one before
    change TEXT NOT NULL,               -- a new random value each time the storage or the recovery key is set
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL
);
