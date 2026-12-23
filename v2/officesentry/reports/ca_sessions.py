"""Conditional Access session settings, independent of grant coverage."""

from __future__ import annotations

from datetime import datetime

from ..coverage import policy_name
from ..snapshot import TenantSnapshot
from .data_reports import DataReport, Highlight, Rows, Section
from .registry import report

STATES = {"enabled": "On", "enabledForReportingButNotEnforced": "Report-only", "disabled": "Off"}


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
    order=42,
    keywords="ca sessions sign-in frequency persistent browser cloud app security resilience defaults restrictions",
)
def sessions(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    policies = snap.objects("conditional_access", "ca_policy")
    if snap.capabilities.get("entra_p1") is False:
        report.unavailable = "Conditional Access requires Entra ID P1."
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
            "Cloud App Security",
            "Resilience defaults",
        ],
        intro="Only policies marked On enforce these settings. "
        "Resilience defaults let existing sessions continue during an outage. Not set means no explicit choice.",
        empty="No Conditional Access policies.",
    )
    for policy in sorted(policies or [], key=lambda p: str(policy_name(p)).casefold()):
        controls = policy.get("sessionControls") or {}
        if not isinstance(controls, dict):
            controls = {}
        disabled = controls.get("disableResilienceDefaults")
        table.add(
            [
                policy_name(policy),
                STATES.get(str(policy.get("state")), "Unknown"),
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
                "Off" if disabled is True else "On" if disabled is False else "Not set",
            ]
        )
    report.sections.append(table)
    report.highlights = [
        Highlight(table.title, len(table.rows)),
        *[
            Highlight(state, sum(row[1] == state for row in table.rows), rows=Rows(table.title, {"State": state}))
            for state in ("On", "Report-only", "Off")
        ],
    ]
