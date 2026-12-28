-- Custom reports (reports/designs.py) keep their earlier versions, sit in folders, and wait in Removed for 30 days
-- before they go for good.
ALTER TABLE report_designs ADD COLUMN folder TEXT NOT NULL DEFAULT '';
ALTER TABLE report_designs ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;  -- goes up with each save, so two editors don't overwrite each other
ALTER TABLE report_designs ADD COLUMN updated_by TEXT;
ALTER TABLE report_designs ADD COLUMN removed_at TEXT;                      -- in Removed since; NULL: in use
ALTER TABLE report_designs ADD COLUMN removed_by TEXT;
ALTER TABLE report_designs ADD COLUMN once_showed TEXT NOT NULL DEFAULT '[]';  -- every detail report a save took out, for the files sent before

-- The report as each stretch of editing left it, the newest being how it is now (reports/design_versions.py).
CREATE TABLE report_design_versions (
    id          INTEGER PRIMARY KEY,
    design_id   INTEGER NOT NULL REFERENCES report_designs(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    settings    TEXT NOT NULL,
    blocks      TEXT NOT NULL,
    label       TEXT NOT NULL DEFAULT '',   -- the name somebody gave it: a named version is never replaced or cleared away
    saved_by    TEXT,
    started_at  TEXT NOT NULL,              -- when this stretch of editing began
    saved_at    TEXT NOT NULL               -- and its last save
);
CREATE INDEX report_design_versions_design ON report_design_versions (design_id, id);

-- What a report deleted for good once showed, for the files sent of it, which outlast it.
CREATE TABLE report_designs_gone (
    id     INTEGER PRIMARY KEY,  -- the report's own, which no other is given
    showed TEXT NOT NULL         -- its detail reports, as JSON
);
