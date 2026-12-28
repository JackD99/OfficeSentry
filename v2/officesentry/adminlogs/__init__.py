"""Who changed what outside the directory: Intune's own log (``devices.py``), Windows 365's (the same shape, read by the
same code), the accounts Entra creates in a client's other systems (``provisioning.py``), and the admin changes in the
audit log add-on's feed that ``auditlog/operations.py`` doesn't keep (``addon_records.py``).

Each is kept only for a client who has been told (``extra_data.py``), in a store of its own in the activity history
(``events.ADMIN_STORES``), so nothing that reads the other stores can come across it: not somebody's timeline, not
the record of a leaver, not the totals.

These logs say what a setting was and what it became, and a setting can be a Wi-Fi key, a script or somebody's home
address. So a record becomes an ``entries.Entry`` before anything is written, a log line included, and only that is
kept: who, when, what it was done to, and the *names* of what changed. A value is kept only where its setting is on a
list here. Whatever isn't on one, now or in a year, is a name and no value.
"""
