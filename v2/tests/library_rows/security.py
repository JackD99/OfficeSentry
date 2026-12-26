"""Secure Score, alerts, data protection, domains, service health, settings and Azure. test_specific_security.py runs
every filter over rows it should find and rows it shouldn't."""

from tests.test_specific_security import FILTERED, MOVED

TESTED = {*FILTERED, *MOVED}
