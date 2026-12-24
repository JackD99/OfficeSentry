"""How serious a finding is, in our own words. What Microsoft calls its alerts' severities is in ``defender.py``."""

from __future__ import annotations

SEVERITIES = ("critical", "high", "medium", "low", "info")  # worst first
SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}
PROBLEMS = SEVERITIES[:-1]  # those that call for something to be put right: "info" is only worth knowing
