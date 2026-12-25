-- One job, one owner (jobs.py): something on Coming up and the finding about the same thing are one job, so both rows say
-- the same. Kept in Office Sentry's own database, never written to a client's tenant and never shown to a client.
-- A finding can be in hand too, as what's coming up already can (0099): who said so, and when.
ALTER TABLE findings ADD COLUMN in_hand_by TEXT;
ALTER TABLE findings ADD COLUMN in_hand_at TEXT;
-- Who else had it, when the two rows named different people and became one job. Handing it on clears it.
ALTER TABLE findings ADD COLUMN also_handed INTEGER REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE item_state ADD COLUMN also_handed INTEGER REFERENCES users(id) ON DELETE SET NULL;
