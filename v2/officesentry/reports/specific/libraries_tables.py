"""Rows for the entries about what's in the client's libraries, and the settings behind sites and OneDrives: files
counted by kind, age and size, how many older versions are kept, and how long a leaver's OneDrive stays.
``libraries_joined.py`` has the entries.

The files are counted as the storage scan passes them (``file_kinds.py``), so nothing here has a file's name. A library
the scan hasn't been through since then isn't there to count, and the page says so.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from urllib.parse import unquote

from ... import file_kinds
from ...collectors.sharepoint_lookup import is_system_site
from ...collectors.sharepoint_storage import TALLY
from ...devices import parse_ts
from ...snapshot import TenantSnapshot
from ...text import plural
from ...values import as_text
from ..data_reports import DataReport, Link, Section, _date
from ..registry import source
from ..sharepoint import NOT_KNOWN, known, size, url_key
from ..sharepoint_storage import OWN_LIBRARIES
from .files_tables import FILES, IDENTITY, People, status_of, tail, yes_no

MB = 1024**2
AGE_BANDS = ("Under 1 year", "1 to 3 years", "3 to 5 years", "5 to 7 years", "Over 7 years", "No date given")
SIZE_BANDS = (
    "Empty", "Under 1 MB", "1 to 10 MB", "10 to 100 MB", "100 MB to 1 GB", "1 GB or more", "No size given",
)  # fmt: skip
NOT_HELD = "Files only kept by a retention hold aren't counted, and neither are OneDrives."
WITH_OLD = "Sizes include older versions."


# -- Counted files ---------------------------------------------------------------------------------


def _counted(snap: TenantSnapshot, report: DataReport) -> list[dict] | None:
    """Every library's files as they were counted, or None with ``report.unavailable`` set."""
    status = status_of(snap, report, "sharepoint_storage", "storage_status", "SharePoint storage")
    if status is None:
        return None

    def theirs(kind: str) -> list[dict]:
        return [
            r
            for r in snap.objects("sharepoint_storage", kind) or []
            if not (r.get("preservationHold") or r.get("personal") or is_system_site(r.get("siteUrl")))
        ]

    rows, libraries = theirs(TALLY), {r["_id"] for r in theirs("library_storage")}
    if missing := len(libraries - {r["_id"] for r in rows}):
        if not rows:
            report.unavailable = "Files haven't been counted by kind and age yet. The next collection counts them."
            return None
        report.notes.append(f"The files in {plural(missing, 'library', 'libraries')} haven't been counted yet.")
    if not status.get("complete") or not all(r.get("complete") for r in rows):
        report.notes.append("Some sites or libraries couldn't be read in full, so their figures are too low.")
    return rows


def _share(part: int, whole: int) -> str:
    if not whole:
        return ""
    share = 100 * part / whole
    return "Under 1%" if 0 < share < 1 else f"{share:.0f}%"


def _site(r: dict):
    name = r.get("site") or r.get("siteUrl") or "?"
    return Link(name, r["siteUrl"]) if r.get("siteUrl") else name


def _library(r: dict):
    name = r.get("library") or "?"
    return Link(name, r["webUrl"]) if r.get("webUrl") else name


def _add(total: list[int], more) -> None:
    total[0] += more[0]
    total[1] += more[1]


@source(
    "file-kinds",
    "What's in the files",
    "How many files of each kind there are in SharePoint, how much room they take, and on which sites.",
    ("sharepoint_storage",),
    needs=(FILES,),
)
def file_kinds_found(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    rows = _counted(snap, report)
    if rows is None:
        return
    kinds: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    sites: dict[str, tuple[dict, dict[str, list[int]]]] = {}
    endings: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    places: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        held = sites.setdefault(url_key(r.get("siteUrl")), (r, defaultdict(lambda: [0, 0])))[1]
        for ending, counts in (r.get("kinds") or {}).items():
            kind = file_kinds.kind_of(ending)
            for total in (kinds[kind], held[kind], endings[ending]):
                _add(total, counts)
            places[ending].add(r["_id"])
    whole = sum(b for _, b in kinds.values())
    where: dict[str, Counter] = defaultdict(Counter)
    for r, held in sites.values():
        for kind, (_, taken) in held.items():
            where[kind][r.get("site") or r.get("siteUrl") or "?"] += taken
    table = Section(
        "Kinds of file",
        ["Kind", "Files", "Size", "Share of the space", "Sites", "Most of it on"],
        intro=f"Told by the end of each file's name, such as .docx. {WITH_OLD} {NOT_HELD}",
        empty="There are no files.",
        needs=("sharepoint_storage",),
        about=("Kind",),
        compare=False,
    )
    for kind, (n, taken) in sorted(kinds.items(), key=lambda kv: (-kv[1][1], kv[0])):
        on = sum(kind in held for _, held in sites.values())
        most = where[kind].most_common(1)[0][0] if taken else ""
        table.add([kind, n, size(taken), _share(taken, whole), on, most])
    by_site = Section(
        "Kinds of file on each site",
        ["Site", "Kind", "Files", "Size", "Share of the site"],
        intro=f"One line for each kind of file on each site. {WITH_OLD} {NOT_HELD}",
        empty="There are no files.",
        needs=("sharepoint_storage",),
        about=("Site", "Kind"),
        compare=False,
    )
    lines = [
        (r, kind, n, taken, sum(b for _, b in held.values()))
        for r, held in sites.values()
        for kind, (n, taken) in held.items()
    ]
    for r, kind, n, taken, all_of_it in sorted(lines, key=lambda x: (-x[3], str(x[0].get("site")).lower(), x[1])):
        by_site.add([_site(r), kind, n, size(taken), _share(taken, all_of_it)])
    by_ending = Section(
        "File endings",
        ["Ending", "Kind", "Files", "Size", "Libraries"],
        intro="The commonest in each library, and every one that's worth asking about. The rest are together as "
        "“Other endings”.",
        empty="There are no files.",
        needs=("sharepoint_storage",),
        about=("Ending",),
        compare=False,
    )
    called = {file_kinds.NONE: "None", file_kinds.OTHER: "Other endings"}
    for ending, (n, taken) in sorted(endings.items(), key=lambda kv: (-kv[1][0], kv[0])):
        by_ending.add(
            [called.get(ending, f".{ending}"), file_kinds.kind_of(ending), n, size(taken), len(places[ending])]
        )
    tail(report, table, by_site, by_ending)


@source(
    "file-ages",
    "How old and how large the files are",
    "Files in SharePoint by when they were last changed and by size, and libraries with empty files or long paths.",
    ("sharepoint_storage",),
    needs=(FILES,),
)
def file_ages(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    rows = _counted(snap, report)
    if rows is None:
        return

    def bands(title: str, column: str, key: str, names: tuple[str, ...], intro: str) -> Section:
        totals = [[0, 0] for _ in names]
        for r in rows:
            for total, counts in zip(totals, r.get(key) or [], strict=False):
                _add(total, counts)
        files, whole = (sum(t[i] for t in totals) for i in (0, 1))
        table = Section(
            title,
            [column, "Files", "Share of the files", "Size", "Share of the space"],
            intro=f"{intro} {WITH_OLD} {NOT_HELD}",
            empty="There are no files.",
            needs=("sharepoint_storage",),
            about=(column,),
            compare=False,
        )
        for name, (n, taken) in zip(names, totals, strict=True):
            if files and (n or not name.startswith("No ")):
                table.add([name, n, _share(n, files), size(taken), _share(taken, whole)])
        return table

    by_age = bands("Files by age", "Last changed", "ages", AGE_BANDS, "Age is since somebody last changed the file.")
    by_size = bands("Files by size", "Size of the file", "sizes", SIZE_BANDS, "A file at the edge is in the larger.")
    table = Section(
        "Age, size and paths in each library",
        [
            "Library",
            "Site",
            "Files",
            "Size",
            "Not changed for 3 years",
            "Share of the space",
            "Not changed for 7 years",
            "Files that old",
            "Empty files",
            "Paths over 400 letters",
            "Paths of 350 to 400",
        ],
        intro="SharePoint allows 400 letters for a file's folders and name together. Longer ones often stop it "
        f"syncing or opening. {WITH_OLD} {NOT_HELD}",
        empty="There are no libraries.",
        needs=("sharepoint_storage",),
        about=("Library", "Site"),
        compare=False,
    )
    for r in sorted(rows, key=lambda r: -(r.get("total") or 0)):
        ages, sizes, paths = r["ages"], r["sizes"], r["longPaths"]
        three = sum(b for _, b in ages[2:5])
        table.add(
            [
                _library(r),
                _site(r),
                r.get("files") or 0,
                size(r.get("total") or 0),
                size(three),
                _share(three, r.get("total") or 0),
                size(ages[4][1]),
                ages[4][0],
                sizes[0][0],
                paths[0],
                paths[1],
            ],
            "low" if paths[0] else None,
        )
    tail(report, by_age, by_size, table)


# -- Older versions --------------------------------------------------------------------------------


@source(
    "library-versions",
    "How many versions each library keeps",
    "Whether each library keeps older versions of its files, how many, and whether it uses drafts.",
    ("site_permissions",),
    needs=(FILES,),
)
def library_versions(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = (snap.objects("site_permissions", "permissions_status") or [None])[0]
    sites = [s for s in snap.objects("site_permissions", "site") or [] if not is_system_site(s.get("url"))]
    listed = [s for s in sites if isinstance(s.get("libraries"), list)]
    if status is None or not listed:
        report.unavailable = (
            "The settings of the client's libraries can't be read until the client approves the SharePoint permission."
            if (status or {}).get("reason") == "consent"
            else "The settings of the client's libraries haven't been read yet."
        )
        return
    if missing := (status.get("unreadable") or 0) + len(sites) - len(listed):
        report.notes.append(f"The libraries on {plural(missing, 'site')} couldn't be read.")
    table = Section(
        "How many versions each library keeps",
        ["Library", "Site", "Keeps older versions", "At most", "Drafts"],
        intro="Older versions are what you go back to when somebody overwrites a file, or ransomware encrypts it. Each "
        "one takes up storage. Drafts: a file can stay hidden from other people until somebody publishes it.",
        empty="There are no libraries.",
        needs=("site_permissions",),
        about=("Library", "Site"),
    )
    for s in sorted(listed, key=lambda s: as_text(s.get("name")).lower()):
        for x in sorted(s["libraries"], key=lambda x: as_text(x.get("title")).lower()):
            address = as_text(x.get("url"))
            if unquote(address).rstrip("/").rsplit("/", 1)[-1].lower() in OWN_LIBRARIES:
                continue
            on, limit = x.get("versioning"), x.get("majorLimit")
            if on is None:
                most = NOT_KNOWN
            elif not on:
                most = ""
            else:
                most = limit if isinstance(limit, int) and limit > 0 else "No limit given"
            title = as_text(x.get("title")) or "?"
            table.add(
                [
                    Link(title, address) if address else title,
                    Link(as_text(s.get("name")), s["url"]) if s.get("url") else as_text(s.get("name")),
                    yes_no(on),
                    most,
                    yes_no(x.get("minorVersions")),
                ],
                "medium" if on is False else None,
            )
    tail(report, table)


# -- Settings --------------------------------------------------------------------------------------


def _megabytes(value) -> str:
    return size(value * MB) if isinstance(value, int) and value > 0 else NOT_KNOWN


def _days(value) -> str:
    return plural(value, "day") if isinstance(value, int) else NOT_KNOWN


def _minutes(seconds) -> str:
    return plural(round(seconds / 60), "minute")


def _idle(value) -> str:
    if not isinstance(value, dict) or value.get("isEnabled") is None:
        return NOT_KNOWN
    out = value.get("signOutAfterInSeconds")
    if not value["isEnabled"]:
        return "No"
    return f"Yes, after {_minutes(out)}" if isinstance(out, int) and out > 0 else "Yes"


def _names(value) -> str | list[str]:
    if value is None:
        return NOT_KNOWN
    return [f".{str(v).lstrip('.*')}" for v in value] or "None"


def _opposite(value) -> str:
    return yes_no(None if value is None else not value)


SITES, SYNC, DRIVES, NEWS = "Sites", "Syncing", "OneDrive", "Pages and alerts"
# Each setting the page shows: where it belongs, what it asks, Microsoft's name for it, how to say it, what it means.
SETTINGS = (
    (SITES, "People can create sites", "isSiteCreationEnabled", yes_no, "From SharePoint's start page."),
    (SITES, "“Create site” is shown", "isSiteCreationUIEnabled", yes_no, "Hiding it doesn't stop them."),
    (SITES, "Older sign-ins are allowed", "isLegacyAuthProtocolsEnabled", yes_no, "They can't ask for MFA."),
    (SITES, "Signs people out when idle", "idleSessionSignOut", _idle, "In a browser, on computers you don't manage."),
    (SITES, "Storage is shared out for you", "isSitesStorageLimitAutomatic", yes_no, "If not, you set each site's."),
    (SITES, "Limit for a new site", "siteCreationDefaultStorageLimitInMB", _megabytes, "Used when you set limits."),
    (SITES, "Loop files are allowed", "isLoopEnabled", yes_no, "Loop pages and components kept in SharePoint."),
    (SITES, "Time zone of new sites", "tenantDefaultTimezone", lambda v: v or NOT_KNOWN, "Sites you have keep theirs."),
    (SYNC, "Only computers on your domain can sync", "isUnmanagedSyncAppForTenantRestricted", yes_no,
     "If not, files can be synced to any computer somebody signs in on."),
    (SYNC, "Domains whose computers can sync", "allowedDomainGuidsForSyncApp",
     lambda v: NOT_KNOWN if v is None else len(v), "Only counts when the setting above is on."),
    (SYNC, "Kinds of file that aren't synced", "excludedFileExtensionsForSyncApp", _names, "Kept on the computer."),
    (SYNC, "Macs can sync", "isMacSyncAppEnabled", yes_no, "With the OneDrive app for Mac."),
    (SYNC, "The Sync button is shown in OneDrive", "isSyncButtonHiddenOnPersonalSite", _opposite,
     "Hiding it doesn't stop the OneDrive app."),
    (DRIVES, "A deleted person's OneDrive is kept for", "deletedUserPersonalSiteRetentionPeriodInDays", _days,
     "From the day their account is deleted. Microsoft's usual is 30."),
    (DRIVES, "Space for each person", "personalSiteDefaultStorageLimitInMB", _megabytes, "Unless they have their own."),
    (NEWS, "People can create pages", "isSitePagesCreationEnabled", yes_no, "News and other pages on a site."),
    (NEWS, "Comments on pages are allowed", "isCommentingOnSitePagesEnabled", yes_no, "Each page can turn them off."),
    (NEWS, "SharePoint can alert phones", "isSharePointMobileNotificationEnabled", yes_no, "In the mobile app."),
    (NEWS, "OneDrive can alert people", "isFileActivityNotificationEnabled", yes_no, "When a file is shared."),
    (NEWS, "The old newsfeed is on", "isSharePointNewsfeedEnabled", yes_no, "Few people still use it."),
)  # fmt: skip


@source(
    "file-settings",
    "SharePoint and OneDrive settings",
    "How SharePoint, OneDrive and syncing are set for the whole client.",
    ("tenant_policies",),
    needs=(FILES,),
)
def file_settings(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    found = (snap.objects("tenant_policies", "sharepoint_settings") or [None])[0]
    if found is None:
        report.unavailable = "The client's SharePoint settings couldn't be read, or haven't been collected yet."
        return
    if not any(key in found for *_, key, _, _ in SETTINGS if key != "siteCreationDefaultStorageLimitInMB"):
        report.unavailable = "These settings haven't been collected yet. The next collection reads them."
        return
    table = Section(
        "SharePoint and OneDrive settings",
        ["Setting", "Now", "What it means", "Area"],
        intro="Who files can be shared with is in Guests and sharing.",
        needs=("tenant_policies",),
        about=(),
    )
    for area, setting, key, say, means in SETTINGS:
        table.add([setting, say(found.get(key)), means, area])
    tail(report, table)


# -- Leavers' OneDrives ----------------------------------------------------------------------------

_PREFIX = re.compile(r"^[0-9a-f]{32}(?=.+@)", re.IGNORECASE)


def _was_called(user: dict) -> set[str]:
    """The addresses a deleted account had. Entra puts the account's ID in front of its sign-in name."""
    found = {_PREFIX.sub("", as_text(user.get(k))).lower() for k in ("userPrincipalName", "mail")}
    return found - {""}


@source(
    "onedrive-kept",
    "How long each leaver's OneDrive is kept",
    "The OneDrive of everybody whose account was deleted, and the day it's due to go.",
    ("deleted_items", "tenant_policies", "sharepoint_usage", "users", "user_details"),
    needs=(FILES, IDENTITY),
)
def onedrive_kept(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = (snap.objects("deleted_items", "deleted_status") or [{}])[0]
    usage = (snap.objects("sharepoint_usage", "usage_status") or [{}])[0]
    if status.get("users") is not True or not usage.get("available"):
        report.unavailable = (
            "Deleted accounts couldn't be read, or haven't been collected yet."
            if status.get("users") is not True
            else "Who has a OneDrive couldn't be read, or hasn't been collected yet."
        )
        return
    if usage.get("concealed"):
        report.unavailable = "Not known: Microsoft hides people's names in this client's usage reports."
        return
    settings = (snap.objects("tenant_policies", "sharepoint_settings") or [{}])[0]
    days = settings.get("deletedUserPersonalSiteRetentionPeriodInDays")
    drives = {
        as_text(r.get("ownerPrincipalName")).lower(): r for r in snap.objects("sharepoint_usage", "onedrive") or []
    }
    people = People(snap)
    table = Section(
        "Leavers' OneDrives and when they go",
        ["Person", "Account deleted", "Files", "Storage used", "Last used", "Due to go", "Days left"],
        intro=(f"This client keeps a deleted person's OneDrive for {plural(days, 'day')}. " if days else "")
        + "Microsoft lists an account for 30 days after it's deleted, so earlier leavers aren't here. A retention "
        "policy or a legal hold can keep a OneDrive for longer. After it goes, an admin can get it back for 93 days.",
        empty="Nobody whose account was deleted in the last 30 days had a OneDrive.",
        needs=("deleted_items", "sharepoint_usage"),
        about=("Person",),
        compare=False,
    )
    found = []
    for u in snap.objects("deleted_items", "deleted_user") or []:
        names = _was_called(u)
        drive = next((drives[n] for n in sorted(names) if n in drives and not people.find(n)), None)
        if drive is None:
            continue
        gone = parse_ts(u.get("deletedDateTime"))
        due = gone + timedelta(days=days) if gone and isinstance(days, int) else None
        found.append((due, drive, u))
    for due, drive, u in sorted(found, key=lambda f: (f[0] is None, f[0] or now)):
        left = max((due.date() - now.date()).days, 0) if due else None
        table.add(
            [
                drive["ownerPrincipalName"],
                _date(u.get("deletedDateTime")) or NOT_KNOWN,
                known(drive.get("files")),
                known(drive.get("storageUsed"), size),
                _date(drive.get("lastActivityDate")) or "None recorded",
                due.date().isoformat() if due else NOT_KNOWN,
                known(left),
            ],
            "medium" if left is not None and left <= 7 else None,
        )
    tail(report, table)
