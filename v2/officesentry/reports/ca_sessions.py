"""Conditional Access session settings, independent of grant coverage."""

from __future__ import annotations

from datetime import datetime

from ..coverage import needs_p2, policy_name
from ..snapshot import TenantSnapshot
from .data_reports import DataReport, Highlight, Rows, Section
from .registry import report
from .set_aside import NoLicence

STATES = {"enabled": "On", "enabledForReportingButNotEnforced": "Report-only", "disabled": "Off"}
NEVER = "On, but never applies (needs Entra ID P2)"


def _control(settings, key, field=None, labels=None):
    control = settings.get(key)
    if control is None:
        return "Not set"
    if not isinstance(control, dict):
        return "Unknown"
    if control.get("isEnabled") is False:
        return "Off"
    if control.get("isEnabled") is not True:
        return "Unknown"
    if key == "signInFrequency":
        if control.get("frequencyInterval") == "everyTime":
            text = "Every time"
        else:
            n, unit = control.get("value"), control.get("type")
            if not isinstance(n, int) or n <= 0 or unit not in ("hours", "days"):
                return "On (interval unknown)"
            text = f"Every {n} {unit[:-1] if n == 1 else unit}"
        return text + (" (MFA)" if control.get("authenticationType") == "secondaryAuthentication" else "")
    if field:
        return labels.get(str(control.get(field)), "On (mode unknown)")
    return "On"


@report(
    "ca-sessions",
    "Conditional Access session controls",
    "How often people must sign in and what happens to their sessions in each policy.",
    ("conditional_access",),
    group="identity",
    order=41,
    keywords="ca sessions sign-in frequency persistent browser defender for cloud apps cloud app security mcas "
    "resilience defaults restrictions",
    part_of="conditional-access",
    heading="Session controls",
    tables=("Session controls", "Policies without session controls"),
)
def sessions(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    policies = snap.objects("conditional_access", "ca_policy")
    if snap.capabilities.get("entra_p1") is False:
        report.unavailable = NoLicence("Conditional Access requires Entra ID P1.")
        return
    if policies is None or (not policies and snap.metric("ca.policies_total") != 0):
        report.unavailable = "Conditional Access policies haven't been read."
        return
    if snap.runs["conditional_access"]["truncated"]:
        report.notes.append("The collection was truncated. Some policies may be missing.")
    table = Section(
        "Session controls",
        [
            "Policy",
            "State",
            "Sign-in frequency",
            "Persistent browser",
            "App-enforced restrictions",
            "Defender for Cloud Apps",
            "Resilience defaults",
        ],
        intro="The policies that change how long people stay signed in or what a session allows. Only those marked On "
        "enforce it. Resilience defaults let existing sessions continue during an outage. Not set means no explicit "
        "choice.",
        empty="No Conditional Access policy controls sessions."
        if policies
        else "This client has no Conditional Access policies.",
    )
    others = Section(
        "Policies without session controls",
        ["Policy", "State"],
        intro="These decide who can sign in and how, and leave the session as it is.",
        folded=True,  # the same policies are listed in full at the top of the page this is on
    )
    for policy in sorted(policies or [], key=lambda p: str(policy_name(p)).casefold()):
        controls = policy.get("sessionControls") or {}
        if not isinstance(controls, dict):
            controls = {}
        disabled = controls.get("disableResilienceDefaults")
        name, state = policy_name(policy), STATES.get(str(policy.get("state")), "Unknown")
        if state == "On" and needs_p2(policy) and snap.capabilities.get("entra_p2") is False:
            state = NEVER
        settings = [
            _control(controls, "signInFrequency"),
            _control(controls, "persistentBrowser", "mode", {"always": "Always", "never": "Never"}),
            _control(controls, "applicationEnforcedRestrictions"),
            _control(
                controls,
                "cloudAppSecurity",
                "cloudAppSecurityType",
                {
                    "monitorOnly": "Monitor only",
                    "blockDownloads": "Block downloads",
                    "mcasConfigured": "Custom policy",
                },
            ),
        ]
        if disabled is True or any(s not in ("Not set", "Off") for s in settings):
            resilience = "Off" if disabled is True else "On" if disabled is False else "Not set"
            table.add([name, state, *settings, resilience])
        else:
            others.add([name, state])
    report.sections = [table, *([others] if others.rows else [])]
    total = len(table.rows) + len(others.rows)
    report.highlights = [
        Highlight(
            "Policies that control sessions", len(table.rows), f"of {total}" if total else "", rows=Rows(table.title)
        ),
        *[
            Highlight(state, sum(row[1] == state for row in table.rows), rows=Rows(table.title, {"State": state}))
            for state in ("On", NEVER, "Report-only", "Off")
            if state != NEVER or any(row[1] == NEVER for row in table.rows)
            if table.rows  # with none, "On: 0" would read as no policy being on
        ],
    ]
