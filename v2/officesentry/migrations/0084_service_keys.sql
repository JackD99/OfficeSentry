-- The keys for services the MSP connects Office Sentry to, which it sends client details to (outside_services.py): a
-- PSA, a documentation tool. value_enc is sealed to the worker, bound to its service, name and address, or under the
-- portal's key where the worker has none of its own. A key for another address takes the place of every one before.
CREATE TABLE service_keys (
    id INTEGER PRIMARY KEY,
    service TEXT NOT NULL,             -- outside_services.SERVICES
    name TEXT NOT NULL,                -- which of the service's keys, "api_key"
    address TEXT NOT NULL,             -- https://host, where it's for
    value_enc TEXT NOT NULL,
    change TEXT NOT NULL,              -- another each time it's saved: how the worker notices, to tell administrators
    changed_at TEXT NOT NULL,
    UNIQUE (service, name)
);
