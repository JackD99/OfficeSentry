"""Microsoft deadlines: what Microsoft is switching off, when, and who and what at this client it affects.

Draws ``deadlines.check``: the changes that affect the client, each person, app and group behind them, the ones that
couldn't be checked and why, and the ones that don't affect it. Reads stored data only; nothing here calls Microsoft.
"""

from __future__ import annotations

from datetime import datetime

from .. import deadlines as d
from ..snapshot import TenantSnapshot
from ..text import day, plural, verb
from .data_reports import DataReport, Link, Rows, Section, Tile
from .registry import report

TABLE = "Changes that affect this client"
WHO = "Who and what is affected"
STORAGE = "Whose OneDrive is too full"
NOT_CHECKED = "Couldn't be checked"
NOTHING = "Nothing to do"

COLLECTORS = (
    "users",
    "mfa_registration",
    "admin_roles",
    "conditional_access",
    "group_nesting",
    "admin_units",
    "mailboxes",
    "legacy_signins",
    "app_consents",
    "directory_sync",
    "devices",
    "tenant_profile",
    "sharepoint_usage",
)
ONEDRIVE = "onedrive"  # the report with how much each person stores
STATES = {d.AFFECTED: "Affected", d.CHECK: "Check it"}


@report(
    "microsoft-deadlines",
    "Microsoft deadlines",
    "What Microsoft is switching off and when, with the people, apps, groups and computers at this client that each "
    "date affects, what stops, and what to do first.",
    COLLECTORS,
    group="tenant",
    order=12,
    keywords="retirement retiring deprecated deprecation end of support ending dates smtp auth basic authentication "
    "ews exchange web services sms text voice codes security questions custom controls memberof entra connect "
    "windows 11 sharepoint plan onedrive plan storage limit read-only mfa",
    uses=("quarterly",),
    draws_on=(ONEDRIVE,),  # who has too much stored, and how much
    unsent=(ONEDRIVE,),  # an email only says how many
    alone=True,
)
def microsoft_deadlines(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not any(snap.has(c) for c in COLLECTORS):
        out.unavailable = "Nothing has been collected for this client yet. Refresh its data on the client page."
        return
    results = d.check(snap, now)
    today = now.date()
    # What changed leaves the report out when a different set could be checked, or a client whose sign-in log came
    # back would show everything it held as new.
    out.parts = {
        r.deadline.key: "failed" if r.state == d.UNKNOWN else "read"
        for r in results
        if not r.deadline.key.startswith("azure:")  # these come and go with what the client uses
    }
    if (read := d.azure_read(snap)) is not None:
        out.parts["azure"] = "read" if read else "failed"
    if read is False:
        out.notes.append(
            "Azure Advisor couldn't be read in every subscription, so an Azure service being retired may be missing."
        )

    affects = Section(
        TABLE,
        [
            "What's ending",
            "Date",
            "Days left",
            "Here",
            "How much",
            "What stops",
            "What to do first",
            "Microsoft's page",
        ],
        intro="Soonest first. A date that has passed stays here until nothing depends on what ended. Check it means "
        "the change applies here, but the last step is one Office Sentry can't see.",
        empty="None of the changes Office Sentry could check affects this client.",
        flag_name="Priority",
    )
    who = Section(
        WHO,
        ["Name", "What's ending", "Kind", "Why it's listed", "Date"],
        intro="Everyone and everything behind the changes above. Filter by what's ending to work through one change.",
        empty="Nothing here is affected by the changes Office Sentry could check.",
        filter_columns=("What's ending", "Kind"),
        about=("Name", "What's ending"),
    )
    # In a table of its own, for who can open OneDrive storage. That report says what changed.
    storage = Section(
        STORAGE,
        ["Person", "What's ending", "Why they're listed", "Date"],
        intro="Everyone whose OneDrive is over the limit it goes back to, or close to it.",
        compare=False,
        private=True,
        about=("Person",),
    )
    unread = Section(
        NOT_CHECKED,
        ["What's ending", "Date", "Why it couldn't be checked", "What stops", "Microsoft's page"],
        intro="These may affect the client. Office Sentry doesn't have what it needs to say.",
        empty="Every change could be checked.",
    )
    nothing = Section(
        NOTHING,
        ["What's ending", "Date", "What we found", "Microsoft's page"],
        intro="Checked, and this client isn't affected.",
        empty="No change was ruled out.",
    )
    for r in results:
        item, match = r.deadline, r.match
        days = (item.when - today).days
        link = Link("Read it", item.source)
        if r.state == d.UNKNOWN:
            unread.add([item.title, item.date_text, match.summary, item.stops, link])
        elif r.state == d.CLEAR:
            nothing.add([item.title, item.date_text, match.summary, link])
        else:
            left = days if days >= 0 else "Passed"
            flag = d.severity(r.state, days)
            affects.add(
                [item.title, item.date_text, left, STATES[r.state], match.summary, item.stops, item.action, link], flag
            )
            if item.key == d.ONEDRIVE_LIMITS:  # anyone who opens this report sees how many
                who.intro += " People whose OneDrive is too full are listed apart."
                who.empty = "Only the OneDrives above are affected by the changes Office Sentry could check."
                for row in match.rows if out.may_use(ONEDRIVE) else ():
                    storage.add([row.name, item.title, row.why, item.date_text])
                continue
            for row in match.rows:
                who.add([row.name, item.title, row.kind, row.why, item.date_text])
    out.sections = [affects, who, *([storage] if storage.rows else []), unread, nothing]

    hit = [r for r in results if r.state == d.AFFECTED]
    ahead = [r for r in results if r.state in STATES and r.deadline.when >= today]
    urgent = "high" in affects.flags
    past = sum(r.deadline.when < today for r in hit)
    out.tiles = [
        Tile(
            "Affect this client",
            len(hit),
            f"{past} already past {verb(past, 'its', 'their')} date"
            if past
            else ("Something here depends on them" if hit else "Of the changes that could be checked")
            + (f", and {len(unread.rows)} couldn't be checked" if unread.rows else ""),
            ("bad" if urgent else "warn") if hit else "ok",
            Rows(TABLE, {"Here": STATES[d.AFFECTED]}),
        ),
        Tile(
            "Next date",
            ahead[0].deadline.date_text if ahead else "None",
            ahead[0].deadline.title if ahead else "Nothing dated affects this client",
            None,
            Rows(TABLE, {"What's ending": ahead[0].deadline.title}) if ahead else None,
        ),
        Tile(
            "To check",
            len(affects.rows) - len(hit),
            "Apply here, but need a person to look",
            "warn" if len(affects.rows) > len(hit) else None,
            Rows(TABLE, {"Here": STATES[d.CHECK]}),
        ),
        Tile(
            NOT_CHECKED,
            len(unread.rows),
            "The table says why" if unread.rows else "Everything could be checked",
            "warn" if unread.rows else None,
            Rows(NOT_CHECKED),
        ),
        Tile(NOTHING, len(nothing.rows), "Checked and not affected", None, Rows(NOTHING)),
    ]
    if unread.rows:
        out.gaps = f"{plural(len(unread.rows), 'change')} couldn't be checked"
    checked = min(r.deadline.checked for r in results)
    out.footnote = (
        f"Every date is from Microsoft's own page, last checked on {day(checked.isoformat())}"
        + (", or from Azure Advisor" if read is not None else "")
        + ". Microsoft does move "
        "dates, so open its page before planning work. When it gives only a month, days are counted to the first of "
        "it. Office Sentry can't tell an app that sends with a password over SMTP AUTH from one that uses modern "
        "sign-in, so both are listed."
    )
