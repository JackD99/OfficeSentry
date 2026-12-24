"""Exchange settings, not a count of recorded events."""

from __future__ import annotations

from datetime import datetime

from ..collectors.exchange import SYSTEM_MAILBOX_TYPES
from ..snapshot import TenantSnapshot
from ..text import plural
from .data_reports import DataReport, Highlight, Rows, Section
from .data_reports import _type as mailbox_type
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
    system = sum(b.get("RecipientTypeDetails") in SYSTEM_MAILBOX_TYPES for b in boxes)
    boxes = [b for b in boxes if b.get("RecipientTypeDetails") not in SYSTEM_MAILBOX_TYPES]
    settings = snap.objects("mailboxes", "mail_settings") or [{}]
    disabled = settings[0].get("AuditDisabled")
    default = _state(not disabled if isinstance(disabled, bool) else None)
    org = Section(
        "Organisation",
        ["Setting", "State"],
        about=(),
        intro="The organisation check only tests whether Exchange turns auditing on by default.",
    )
    org.add(["Mailbox auditing by default", default], "medium" if default == "Off" else None)

    table = Section(
        "Mailbox settings",
        ["Mailbox", "Address", "Type", "Organisation default", "Mailbox flag"],
        intro="The mailbox flag is AuditEnabled as returned by Exchange. An Off flag can coexist with an On "
        "organisation default, which overrides it. These settings do not prove which actions were logged."
        + (
            f" {plural(system, 'mailbox')} Exchange keeps for itself, such as the Discovery Search Mailbox, "
            f"{'is' if system == 1 else 'are'} left out."
            if system
            else ""
        ),
        empty="No mailboxes returned.",
        optional_across=("Type",),
        about=("Address",),
    )
    for box in sorted(boxes, key=lambda b: (b.get("AuditEnabled") is not False, str(b.get("DisplayName")).casefold())):
        address = box.get("PrimarySmtpAddress") or box.get("UserPrincipalName")
        table.add(
            [
                box.get("DisplayName") or address or box["_id"],
                address,
                mailbox_type(box.get("RecipientTypeDetails")),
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
