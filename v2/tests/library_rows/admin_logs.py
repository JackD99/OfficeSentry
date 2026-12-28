"""Intune's, Windows 365's and the provisioning log, and the admin changes in the audit log add-on's feed. Their own
tests read each from records as Microsoft sends them."""

from tests.test_admin_logs import CASES as LOGS
from tests.test_admin_records import CASES as RECORDS

TESTED = {*LOGS, *RECORDS}
