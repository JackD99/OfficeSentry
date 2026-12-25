"""Checks on Microsoft Purview's data loss rules."""

from __future__ import annotations

from datetime import datetime

from .. import clouds
from .. import data_protection as dp
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .base import Finding, _absent, _nothing, _too_old, _unavailable, rule


@rule(
    "dlp_test_mode",
    "No data loss policy is left in test mode",
    "Data loss policies are only being tested, so they stop nothing",
    "Data protection",
    "Look at what each policy would have stopped (Microsoft Purview portal > Data loss prevention > Activity "
    "explorer), then turn it on, or delete it if nobody needs it. If you're still trying it out, snooze this until "
    "you'll decide.",
    revised="2.14",
    lapses=True,
)
def dlp_test_mode(snap: TenantSnapshot, now: datetime):
    if why := clouds.missing(clouds.of(snap.tenant), dp.COLLECTOR):
        return _absent(why)
    found = dp.status(snap)
    if found is None:
        return _unavailable("Data protection rules haven't been collected yet")
    if not dp.was_read(found, "dlp_policies"):
        return _unavailable(
            "Waiting for the permission or role that lets Office Sentry read data loss policies"
            if found.get("state") in (dp.WAITING, dp.DENIED)
            else "Data loss policies couldn't be read"
        )
    if old := _too_old(snap, now, dp.COLLECTOR):
        return _unavailable(old)
    policies = dp.rows(snap, "dlp_policy")
    if not policies:
        return _nothing("This client has no data loss policies")
    findings = [
        Finding(
            "medium",
            p["name"],
            "Testing only: Microsoft records what it would have done and stops nothing",
            str(p.get("guid") or p.get("key") or p["name"]),
        )
        for p in policies
        if p.get("state") == dp.TESTING
    ]
    whole = plural(len(policies), "data loss policy", "data loss policies")
    if findings:
        n = len(findings)
        return (
            "fail",
            f"{n} of {whole} {verb(n, 'is', 'are')} only being tested, so {verb(n, 'it', 'they')} "
            f"{verb(n, 'stops', 'stop')} nothing",
            findings,
        )
    on = sum(p.get("state") == dp.ON for p in policies)
    if not on:
        return _nothing(f"None of the client's {whole} is on or being tested")
    return ("pass", f"{on} of {whole} {verb(on, 'is', 'are')} on, and none is in test mode", [])
