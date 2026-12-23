"""Exchange settings, not a count of recorded events."""

from __future__ import annotations

from datetime import datetime

from ..snapshot import TenantSnapshot
from .data_reports import DataReport, Highlight, Rows, Section
from .registry import report


def _state(value):
    return "On" if value is True else "Off" if value is False else "Unknown"


@report(
    "mailbox-auditing",
    "Mailbox auditing",
    "Compare the organisation default with the auditing flag returned for each mailbox.",
    ("mailboxes",),
    group="email",
    order=15,
    keywords="exo exchange online audit enabled disabled",
)
def auditing(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    boxes = snap.objects("mailboxes", "mailbox")
    if boxes is None:
        report.unavailable = "Mailboxes haven't been collected yet."
        return
    settings = snap.objects("mailboxes", "mail_settings") or [{}]
    disabled = settings[0].get("AuditDisabled")
    default = _state(not disabled if isinstance(disabled, bool) else None)
    org = Section(
        "Organisation",
        ["Setting", "State"],
        intro="The organisation check only tests whether Exchange turns auditing on by default.",
    )
    org.add(["Mailbox auditing by default", default], "medium" if default == "Off" else None)

    table = Section(
        "Mailbox settings",
        ["Mailbox", "Address", "Type", "Organisation default", "Mailbox flag"],
        intro="The mailbox flag is AuditEnabled as returned by Exchange. An Off flag can coexist with an On "
        "organisation default, which overrides it. These settings do not prove which actions were logged.",
        empty="No mailboxes returned.",
        optional_across=("Type",),
    )
    for box in sorted(boxes, key=lambda b: (b.get("AuditEnabled") is not False, str(b.get("DisplayName")).casefold())):
        address = box.get("PrimarySmtpAddress") or box.get("UserPrincipalName")
        table.add(
            [
                box.get("DisplayName") or address or box["_id"],
                address,
                box.get("RecipientTypeDetails"),
                default,
                _state(box.get("AuditEnabled")),
            ]
        )
    report.sections.extend([org, table])
    why = {
        "On": "Applies to every mailbox, even one whose own flag is off",
        "Off": "Only mailboxes whose own flag is on are audited",
    }
    report.highlights = [
        Highlight(
            "On by default",
            default,
            why.get(default, "Exchange didn't say"),
            {"On": "ok", "Off": "warn"}.get(default),
            Rows(org.title),
        ),
        Highlight("Mailboxes", len(table.rows), rows=Rows(table.title, {})),
        *[
            Highlight(
                f"Flag {state.lower()}",
                sum(row[-1] == state for row in table.rows),
                rows=Rows(table.title, {"Mailbox flag": state}),
            )
            for state in ("Off", "Unknown")
        ],
    ]
