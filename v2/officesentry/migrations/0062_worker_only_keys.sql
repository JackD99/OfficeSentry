-- The app connections' certificate keys are sealed to a key only the worker has (tenant_keys.py), which a release
-- from before this can't open. No table changes. The version does, so that upgrading saves a pre-upgrade copy with
-- the keys as they were, and an older release refuses this database and names that copy, rather than failing to
-- sign in to every client.
DELETE FROM settings WHERE key IN ('tenant_keys.public', 'tenant_keys.since');
