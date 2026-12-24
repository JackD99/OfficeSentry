-- Our own standard for each service level (standards.py): the checks an MSP promises to keep passing for a client
-- group. Only the promise is kept here. Whether a client meets it is worked out from its checks each time, and an
-- agreed exception is the finding's own accepted risk.
CREATE TABLE standards (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- clients read it in their monthly review
    in_reviews INTEGER NOT NULL DEFAULT 0,           -- 1: its clients' monthly reviews say how they stand against it
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_by TEXT,
    updated_at TEXT NOT NULL
);

-- rule_key is a check's key (checks.RULES). One a later release no longer has is passed over.
CREATE TABLE standard_checks (
    standard_id INTEGER NOT NULL REFERENCES standards(id) ON DELETE CASCADE,
    rule_key    TEXT NOT NULL,
    PRIMARY KEY (standard_id, rule_key)
) WITHOUT ROWID;

-- A group has one standard at most. A client in several groups is held to each group's.
CREATE TABLE standard_groups (
    group_id    INTEGER PRIMARY KEY REFERENCES tenant_groups(id) ON DELETE CASCADE,
    standard_id INTEGER NOT NULL REFERENCES standards(id) ON DELETE CASCADE
);
