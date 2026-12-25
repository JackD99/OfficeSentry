-- Telling a fault of Microsoft's from one client's (shared_faults.py). faults: what stopped the run, or part of it, as
-- JSON: Microsoft's answer and which call it was to, or where our code stopped. '[]' is none, NULL not known (a run
-- from before this existed, or whose worker stopped). app_version: the Office Sentry that ran it.
ALTER TABLE runs ADD COLUMN faults TEXT;
ALTER TABLE runs ADD COLUMN app_version TEXT;
CREATE INDEX idx_runs_faults ON runs(finished_at, collector, tenant_id) WHERE faults IS NOT NULL AND faults <> '[]';
