-- The monthly review each client last had approved, as it was built then (reports/kept_review.py). A client whose
-- reviews wait for approval keeps seeing it until the next one is approved. One row for each client, replaced by each
-- approval. Nothing is written on upgrade: until a client's next approval, web/client_review.py says what it sees.
--
-- report is compressed JSON of everything the review found, also what was left out of the client's copy, which
-- report_reviews.approved_copy says and every page takes out again. It's never served as it is.
CREATE TABLE approved_reviews (
    tenant_id    INTEGER PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    period       TEXT NOT NULL,
    approved_at  TEXT NOT NULL,
    report       BLOB NOT NULL
);
