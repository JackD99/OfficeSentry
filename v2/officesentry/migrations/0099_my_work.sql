-- One list of my work (my_work.py, web/my_work.py): when a job someone was handed should be done by, on any line that can
-- be handed on, and what's in hand on Coming up. Kept in Office Sentry's own database, never written to a client's tenant,
-- and never shown to a client.
-- The day to do it by (YYYY-MM-DD). It goes when the finding is handed back, or closes and comes back.
ALTER TABLE findings ADD COLUMN do_by TEXT;
-- What was handed to someone, whatever its age. Deleting an account clears handed_to and leaves handed_at, which is how a
-- job whose holder has gone is still found.
CREATE INDEX idx_findings_handed ON findings(tenant_id) WHERE handed_at IS NOT NULL;

-- A Coming up item now has a row of its own (due:<kind>:<id>), whatever line of Today it's on. Rows from before, for a
-- line (due:<kind> or due:<kind>:<title>), are still read (item_states.py).
ALTER TABLE item_state ADD COLUMN do_by TEXT;
-- Somebody is dealing with it: who said so, and when.
ALTER TABLE item_state ADD COLUMN in_hand_by TEXT;
ALTER TABLE item_state ADD COLUMN in_hand_at TEXT;
-- The item's own date when that was said (YYYY-MM-DD), to tell a subscription's next renewal from the one that was dealt with.
ALTER TABLE item_state ADD COLUMN item_due TEXT;
