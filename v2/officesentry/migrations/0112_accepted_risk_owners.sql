-- Who looks after an accepted risk, and how an acceptance ended (findings.py, "Past acceptances"). A critical or high
-- risk now needs an owner and a review date to be accepted. Those accepted before this have no owner: they stay
-- accepted, and the pages say what they still need.
-- The owner is an account on the team, never shown to a client. Deleting the account leaves the risk without one.
ALTER TABLE findings ADD COLUMN accepted_owner INTEGER REFERENCES users(id) ON DELETE SET NULL;
-- The owner's name then, who withdrew it, and whether it ended because the problem was fixed and came back.
ALTER TABLE finding_acceptances ADD COLUMN owner TEXT;
ALTER TABLE finding_acceptances ADD COLUMN ended_by TEXT;
ALTER TABLE finding_acceptances ADD COLUMN returned INTEGER NOT NULL DEFAULT 0;
