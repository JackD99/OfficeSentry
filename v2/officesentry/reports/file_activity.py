"""Files and mailbox access: the audit log add-on's report (``auditlog/``), from the activity history's
``activity`` store rather than a snapshot.

Only there while the add-on is switched on, and for a client only once the add-on was asked for there
(``_shown``). It covers the last ``DAYS`` days: what needs a look first (from ``operations.attention`` and mass
deletes spotted here), then a table per kind of activity, who did most, and OneDrive sync counted per person and
day. Its headline figures carry the trends the collector stores as metrics.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from urllib.parse import unquote, urlsplit

from .. import clouds, devices, events
from ..auditlog import addon, operations
from ..snapshot import TenantSnapshot
from .data_reports import DataReport, Link, Rows, Section, Tile, metric_trend
from .mail_reports import OTHER_RIGHTS
from .registry import report

KEY = "files-and-mailboxes"
DAYS = 30
MASS_DELETE = operations.MASS_DELETE
HIGH = {
    operations.ADMIN_OPENED,
    operations.FORWARDING_SET,
    operations.RULE_FORWARDS_MAIL,
    operations.AUDIT_OFF,
    operations.AUDIT_BYPASS,
    operations.MAILBOX_AUDIT_OFF,
    operations.MAILBOX_EXPORT,
    operations.MALWARE,
}
TABLES = {  # operations.GROUPS key: (table title, columns, intro)
    "files": (
        "Files",
        ["When (UTC)", "What", "Who", "File", "Detail", "IP address"],
        "Files and folders deleted, restored, downloaded, moved and copied in SharePoint and OneDrive, newest first. "
        "Opening and editing files isn't listed.",
    ),
    "sharing": (
        "Sharing",
        ["When (UTC)", "What", "Who", "With", "Item", "Detail"],
        "Links created, used and removed, and people given or refused access to files and sites. SharePoint records "
        "some of these itself, under the person's name, when they set up a site or a list.",
    ),
    "mailbox": (
        "Mailboxes opened by someone else",
        ["When (UTC)", "What", "Who", "Mailbox", "Folders", "How"],
        "Mail read, changed or deleted by someone other than the mailbox's owner (an admin or a delegate), and mail "
        "sent as or on behalf of someone else. Owners reading their own mail aren't listed.",
    ),
    "rules": (
        "Inbox rules and forwarding",
        ["When (UTC)", "What", "Who", "Mailbox", "Rule", "What it does"],
        "Inbox rules created, changed or removed, mail forwarding set or removed, and mail flow rules.",
    ),
    "permissions": (
        "Mailbox and folder permissions",
        ["When (UTC)", "What", "Who", "Mailbox", "Given to", "Access"],
        "Mailbox, Send As and folder permissions granted or removed, and mailbox exports requested.",
    ),
    "audit": (
        "Audit settings",
        ["When (UTC)", "What", "Who", "Item", "Change"],
        "Changes to the audit log's own settings.",
    ),
}


SHAREPOINT_ITSELF = "SharePoint itself"  # which it records under an account called SHAREPOINT\system
RIGHTS = {"fullaccess": "Full access", "sendas": "Send As"} | {k.lower(): words for k, words in OTHER_RIGHTS.items()}


def _names(snap: TenantSnapshot) -> dict[str, str]:
    """Each account's and mailbox's address as Microsoft 365 spells it, by its IDs and its address in lower case.
    The audit log can give either, and spells an address with whichever capitals the person signed in with."""
    out = {"sharepoint\\system": SHAREPOINT_ITSELF}
    for m in snap.objects("mailboxes", "mailbox") or []:
        address = m.get("PrimarySmtpAddress") or m.get("UserPrincipalName")
        if isinstance(address, str) and address:
            for known in (m.get("Guid"), m.get("ExternalDirectoryObjectId"), m.get("UserPrincipalName"), address):
                if isinstance(known, str) and known:
                    out.setdefault(known.lower(), address)
    for u in snap.objects("users", "user") or []:
        if isinstance(upn := u.get("userPrincipalName"), str) and upn:
            out[upn.lower()] = upn
            out.setdefault(str(u.get("_id")).lower(), upn)
    return out


def _rights(text: str) -> str:
    """Mailbox rights in words: "FullAccess, SendAs" as "Full access, Send As"."""
    return ", ".join(RIGHTS.get(part.strip().lower(), part.strip()) for part in text.split(","))


def _shown(conn, tenant) -> bool:
    """While the add-on is on, for a client it was asked for (``addon.shown``)."""
    return addon.enabled(conn) if tenant is None else addon.shown(conn, tenant["id"])


def _when(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%d %H:%M")


@lru_cache(maxsize=256)
def _on_sharepoint(host: str, cloud: str) -> bool:
    return clouds.get(cloud).is_sharepoint(host.lower())


def _item(a: events.Activity, cloud: clouds.Cloud):
    """A file's address in the client's SharePoint as a link with its path for text. Anything else is shown
    whole: rules and other items are named by whoever made them, so one named like an address can't hide its
    real host behind a SharePoint-looking path."""
    if operations.group(a.operation) in ("files", "sharing"):
        parts = urlsplit(a.object)
        if _on_sharepoint(f"{parts.scheme}://{parts.netloc}", cloud.key):
            return Link(unquote(parts.path) or a.object, a.object)
    return a.object


def _mass_deletes(activities) -> list[tuple[int, str, int]]:
    """(start of the hour, who, files deleted) for each person and hour past ``MASS_DELETE``."""
    hours = operations.delete_hours(activities)
    return sorted(((h, who, n) for (h, who), n in hours.items() if n >= MASS_DELETE), reverse=True)


def _rows(a: events.Activity, cloud: clouds.Cloud) -> list:
    label = operations.label(a.operation)
    group = operations.group(a.operation)
    if group == "files":
        return [_when(a.ts), label, a.actor, _item(a, cloud), a.summary, a.ip]
    if group == "sharing":
        return [_when(a.ts), label, a.actor, a.owner, _item(a, cloud), a.summary]
    if group == "audit":
        return [_when(a.ts), label, a.actor, a.object, a.summary]
    item = "" if a.object.lower() == a.owner.lower() else a.object  # forwarding set on a mailbox names it twice
    return [_when(a.ts), label, a.actor, a.owner, item, a.summary]


@report(
    KEY,
    "Files and mailbox access",
    "Who deleted, downloaded and shared files, who opened someone else's mailbox, and inbox rules, forwarding "
    "and mailbox permissions set up, from the client's Microsoft 365 audit log.",
    ("audit_activity",),
    group="files",
    order=90,
    keywords="audit log unified purview deleted downloaded shared anyone link mailbox access forwarding inbox "
    "rule delegate full access send as mailitemsaccessed",
    shown=_shown,
    comes_from="the audit log add-on",
    compared=False,
)
def files_and_mailboxes(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    conn, tenant = snap.conn, snap.tenant
    cloud = clouds.of(tenant)
    row = addon.row_for(conn, tenant["id"])
    if not _shown(conn, tenant):  # wherever it's built from: a design's table, a rollup, a saved view
        report.unavailable = "The audit log add-on isn't on for this client."
        return
    feed = (snap.objects("audit_activity", "audit_feed") or [None])[0]
    if feed is None and not row["started_at"]:
        report.unavailable = "The audit log add-on isn't on for this client yet."  # clients read it too
        return
    if feed is None:
        report.unavailable = (
            "Office Sentry hasn't read this client's audit log yet. Microsoft can take up to 12 hours after the "
            "feed is started to make the first records available."
        )
        return
    if row["stopped_at"]:  # why is on the add-on's page: the reason names the team, and clients read this
        report.notice = "The audit log add-on is off for this client. " + (
            "What was collected before stays until retention removes it."
            if events.counts(conn, tenant["id"], ("activity",))["activity"]
            else "Nothing it collected is kept."
        )

    end = devices.parse_ts(snap.as_of) or now
    start = end - timedelta(days=DAYS)
    since = devices.parse_ts(feed.get("historyFrom"))
    covered = f"the last {DAYS} days"
    if since and since > start:
        covered = f"the audit log since {since:%d %b %Y}, when Office Sentry started reading it"
    names, spelled = _names(snap), {}

    def named(who: str) -> str:
        """One spelling for each person, whatever capitals the log used, and an address instead of an ID."""
        return names.get(who.lower()) or spelled.setdefault(who.lower(), who)

    activities = []
    for a in events.activity_between(conn, tenant["id"], start, end):
        actor, owner = named(a.actor), named(a.owner)
        if operations.group(a.operation) == "permissions":
            a = replace(a, actor=actor, owner=owner, object=named(a.object), summary=_rights(a.summary))
        elif actor != a.actor or owner != a.owner:  # a copy of each record would take as long as reading them
            a = replace(a, actor=actor, owner=owner)
        activities.append(a)
    for content_type, lo, hi in feed.get("lost") or []:
        report.notes.append(
            f"{content_type} records from {lo[:16].replace('T', ' ')} to {hi[:16].replace('T', ' ')} UTC couldn't be "
            "read: Microsoft only keeps them for 7 days, and Office Sentry didn't collect in that time."
        )

    attention = Section(
        "Needs attention",
        ["When (UTC)", "What", "Who", "Mailbox or person", "Item", "Why it matters"],
        compare=False,
        intro=f"Worth confirming with the client, from {covered}: mailboxes opened by an admin, forwarding, "
        "rules that forward, delete or hide mail, anyone links, auditing turned off, mailbox exports, malware and mass "
        "deletes.",
        empty="Nothing in the window needs a second look.",
    )
    for hour, who, n in _mass_deletes(activities):
        attention.add(
            [_when(hour), "Mass delete", who, "", f"{n:,} files in an hour", f"{n:,} files deleted within an hour."],
            "high",
        )
    for a in activities:
        if a.attention:
            attention.add(
                [_when(a.ts), operations.label(a.operation), a.actor, a.owner, _item(a, cloud), a.attention],
                "high" if a.attention in HIGH else "medium",
            )
    attention.rows, attention.flags = _by_severity(attention)

    tables = {
        group: Section(
            title,
            columns,
            compare=False,
            intro=f"{intro} In {covered}.",
            empty="None in the window.",
            optional=("IP address",) if "IP address" in columns else (),
        )
        for group, (title, columns, intro) in TABLES.items()
    }
    people: dict[str, Counter] = defaultdict(Counter)
    for a in activities:
        group = operations.group(a.operation)
        if group in tables:
            tables[group].add(_rows(a, cloud), "medium" if a.attention else None)
        if a.operation.lower() not in operations.DELETES:
            people[a.actor or "Unknown"][_column(a)] += 1
    for a in operations.deletes(activities):
        people[a.actor or "Unknown"]["Deleted"] += 1

    sync = Section(
        "OneDrive sync",
        ["Day", "Who", "What", "Files"],
        compare=False,
        intro="Files OneDrive's sync app downloaded or uploaded whole, counted per person and day. A sudden "
        "large download can mean someone took a copy of a library.",
        empty="No sync downloads or uploads in the window.",
    )
    for day, who, operation, n in reversed(
        events.activity_counts(conn, tenant["id"], start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    ):
        who = named(who)
        sync.add([day, who, operations.label(operation), n])
        people[who or "Unknown"]["Synced"] += n

    who = Section(
        "Who did most",
        ["Who", "Deleted", "Downloaded", "Synced", "Shared", "Mailboxes", "Rules and permissions", "Other"],
        compare=False,
        intro="Everyone who appears above, most active first. Shared counts links created and people given access; "
        "a change to who administers a site, or to a site or list's permissions, is under Rules and permissions.",
        empty="Nobody in the window.",
    )
    columns = who.columns[1:]
    for name, counts in sorted(people.items(), key=lambda kv: (-sum(kv[1].values()), kv[0].lower())):
        who.add([name, *(counts.get(c, 0) for c in columns)])

    figures = operations.figures(activities)
    rows = {
        "files_deleted": Rows("Files", {"What": sorted({operations.label(o) for o in operations.DELETES})}),
        "files_downloaded": Rows("Files", {"What": "File downloaded"}),
        "anyone_links": Rows("Sharing", {"What": "Anyone link created"}),
        "mailboxes_opened": Rows(
            "Mailboxes opened by someone else",
            {"What": sorted({o.label for o in operations.OPERATIONS.values() if operations.opens_mailbox(o.name)})},
        ),
        "rules_changed": Rows(
            "Inbox rules and forwarding", {"What": sorted({operations.label(o) for o in operations.RULE_CHANGES})}
        ),
        "forwarding_set": Rows("Needs attention", {"Why it matters": operations.FORWARDING_SET}),
    }
    tones = {"anyone_links": "warn", "forwarding_set": "bad", "mailboxes_opened": "warn"}
    report.tiles = [
        Tile(
            title,
            figures[key],
            foot=f"Last {DAYS} days",
            tone=tones.get(key) if figures[key] else None,
            rows=rows[key],
            trend=metric_trend(snap, f"audit_activity.{key}", now),
        )
        for key, title in operations.FIGURES.items()
    ]
    report.sections = [attention, *tables.values(), who, sync]
    report.footnote = (
        "From the client's Microsoft 365 audit log, read through the audit log add-on. Email subjects are never stored."
    )


def _column(a: events.Activity) -> str:
    name, group = a.operation.lower(), operations.group(a.operation)
    if name == "filedownloaded":
        return "Downloaded"
    if name in operations.SHARES:
        return "Shared"
    if name in operations.SITE_PERMISSIONS:
        return "Rules and permissions"
    if group == "mailbox":
        return "Mailboxes"
    if group in ("rules", "permissions", "audit"):
        return "Rules and permissions"
    return "Other"


def _by_severity(section: Section) -> tuple[list, list]:
    order = {"high": 0, "medium": 1, None: 2}
    pairs = sorted(zip(section.rows, section.flags, strict=True), key=lambda p: order.get(p[1], 2))
    return [p[0] for p in pairs], [p[1] for p in pairs]
