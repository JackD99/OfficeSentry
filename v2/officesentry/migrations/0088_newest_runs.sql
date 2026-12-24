-- Finds a client's newest collection of each kind by its number, without reading a year of them (store.latest_runs_sql).
-- The number is the order they were made in, whatever the server's clock said at the time. "id > 0" is true of them all:
-- it's there so that only a query that says the same can use this index, and every other keeps the one that suits it.
CREATE INDEX idx_runs_number ON runs(tenant_id, collector) WHERE id > 0;
