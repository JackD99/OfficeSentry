-- The backup products an MSP has told Office Sentry about (client_backups.py), beside those it recognises itself
-- (known_apps.py). An app's ID is the same at every client, so one row counts everywhere. A product that registers its
-- own app at each client has a row for each, under one name.
CREATE TABLE backup_products (
    app_id   TEXT PRIMARY KEY,  -- lower case
    name     TEXT NOT NULL,
    added_by TEXT NOT NULL,
    added_at TEXT NOT NULL
);
