"""The work apps people use on phones under an app protection policy (``collectors/phone_work_apps.py``), as the report
library reads them. Work apps only, which Intune knows of because a policy looks after them: never anything else on a
phone, and never what the phone is called."""

from __future__ import annotations

COLLECTOR = "phone_work_apps"
EXTRA = "phone_work_apps"  # what the client has to have been told (``extra_data``)
RECORDS, STATUS = "protected_app", "phone_work_apps_status"
READ, WAITING, UNAVAILABLE, FAILED = "read", "waiting", "unavailable", "failed"
OFF = "off"  # the client hasn't been told, so nothing was asked

FLAGGED = "rootedDevice"  # Microsoft's word for a phone with its own protection taken off
