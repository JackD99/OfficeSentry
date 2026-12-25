"""What the demo clients answer for Microsoft's security baseline (``tests/baselinedata.py``): the better a client is
looked after, the more of it is on, and no two are quite the same."""

from __future__ import annotations

from collections.abc import Callable

from tests import baselinedata as bsd

PLATFORMS = ("windows", "ios", "mac", "android", "androidForWork")
CHANGES = ("role", "script", "app", "deviceWipe", "deviceDelete")


def answers(level: float, chance: Callable[[str], float]) -> dict:
    """The fixture constants for a client at ``level`` (0 to 100). ``chance`` is a number from 0 to 1 that's always the
    same for the client and a name."""

    def on(what: str, hard: int) -> bool:
        return level + (chance(what) - 0.5) * 30 >= hard

    everywhere = on("app passwords everywhere", 85)
    since = None if everywhere else "2026-06-01T00:00:00Z"
    if on("everyone told", 80):
        notices = [bsd.notice("n-all")]
        assignments = {"n-all": [bsd.given()]}
    elif on("some told", 58):
        notices = [bsd.notice(f"n-{p}", p) for p in PLATFORMS[:2]]
        assignments = {n["id"]: [bsd.given()] for n in notices}
    else:
        notices, assignments = [], {}
    needing = CHANGES if on("every change approved", 88) else CHANGES[1:3] if on("some approved", 70) else ()
    return {
        "DEFAULT_POLICY": bsd.default_policy(
            on=on("app passwords", 65), since=since, tenants="enabled" if on("tenants named", 80) else "disabled"
        ),
        "APP_POLICIES": [bsd.app_policy("ap-scan", "Scan to email")] if everywhere and chance("scan") > 0.5 else [],
        "APPROVALS": [bsd.approval(f"op-{kind}", kind) for kind in needing],
        "NOTICES": notices,
        "ASSIGNMENTS": assignments,
        "SECURE_BY_DEFAULT": on("devices without a policy", 62),
        "LEGACY_SHAREPOINT": not on("old sign-ins to SharePoint", 55),
    }
