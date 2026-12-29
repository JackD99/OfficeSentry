"""SharePoint storage and cleanup: what fills the tenant's storage and what to clear first.

Reads the snapshot written by ``collectors/sharepoint_storage.py``. Written so
an MSP can hand it to a client whose SharePoint is full: where the space goes,
which sites, folders and files hold it, and how to free it.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import unquote

from ..collectors.sharepoint_lookup import DENIED_TEXT, is_system_site
from ..collectors.sharepoint_storage import NEARLY_FULL, STALE_DAYS
from ..snapshot import TenantSnapshot
from ..storage import sites_unsized, tenant_storage
from ..text import nouns, plural, verb
from ..values import as_text
from .data_reports import Chart, DataReport, Link, PageLink, Rows, Section, Tile, _date, metric_trend
from .registry import report
from .set_aside import NoLicence
from .sharepoint import (
    GROWTH_DAYS,
    NOT_KNOWN,
    _growth,
    forecast,
    known,
    known_total,
    older_versions,
    size,
    storage_chart,
    storage_points,
)
from .views import slug

SHOW_FOLDERS = 50
SHOW_FILES = 100
MOST_VERSIONS = "Files with the most version history"
SHOW_RECYCLED = 100
WORTH_TRIMMING = 10 * 1024**3  # older versions taking less than this aren't worth anyone's time

HOW = {
    "current": "Archive or delete files nobody needs. See Largest files and Largest files untouched.",
    "versions": "Set a version limit (SharePoint admin centre, Settings, Version history limits) and trim old "
    "versions.",
    "unsplit": "SharePoint hasn't said how much of these files is older versions.",
    "recycle": "Empty the recycle bin and second-stage recycle bin of the largest sites. Otherwise items stay 93 days.",
    "hold": "Kept by a Microsoft Purview retention policy or hold. Review the policies that cover these sites.",
    "other": "Lists, pages, site assets, and figures SharePoint hasn't updated yet.",
}


SPACE = Rows("Where the space goes")
NO_VERSIONS = "Libraries that keep few older versions"
# Microsoft advises against fewer, and only its APIs can set it:
# learn.microsoft.com/sharepoint/document-library-version-history-limits
FEW_VERSIONS = 100
# Libraries SharePoint makes for itself in a site, by the last part of their address: nobody's work is in them.
OWN_LIBRARIES = {"siteassets", "sitepages", "style library", "formservertemplates"}


def _percent(part: float, whole: float) -> str:
    if not whole:
        return ""
    pct = 100 * part / whole
    return "Under 1%" if 0 < pct < 1 else f"{pct:.0f}%"


def _file_cell(r: dict):
    text = r.get("path") or r.get("name") or "?"
    return Link(text, r["webUrl"]) if r.get("webUrl") else text


def _site_cell(r: dict):
    name = r.get("site") or r.get("siteUrl") or "?"
    return Link(name, r["siteUrl"]) if r.get("siteUrl") and not r.get("personal") else name


def _location(r: dict):
    """Site and library, linking to the site."""
    text = (
        f"{r.get('site') or r.get('siteUrl') or '?'} / {r.get('library')}"
        if r.get("library")
        else (r.get("site") or "?")
    )
    return Link(text, r["siteUrl"]) if r.get("siteUrl") and not r.get("personal") else text


def _top(snap: TenantSnapshot, kind: str, key: str, limit: int) -> list[dict]:
    """The largest by ``key``, leaving out those with nothing to count (a file with no older versions)."""
    rows = [
        r
        for r in snap.objects("sharepoint_storage", kind) or []
        if (r.get(key) or 0) > 0 and not is_system_site(r.get("siteUrl"))
    ]
    return sorted(rows, key=lambda r: (-r[key], str(r.get("path") or r.get("name"))))[:limit]


def _version(r: dict) -> str:
    return str(r["version"]) if r.get("version") else ""


def _months_left(free: int, growth: float | None) -> str:
    if growth is None:
        return f"Growth shows after {GROWTH_DAYS} days of history"
    if growth <= 0:
        return f"Not growing over the last {GROWTH_DAYS} days"
    months = free / growth * GROWTH_DAYS / 30.4
    if months < 1:
        return "Full within a month at the current rate"
    if months > 36:
        return f"{size(growth)} a month; years of room left"
    return f"Full in about {months:.0f} months at {size(growth)} a month"


@report(
    "sharepoint-storage",
    "SharePoint storage",
    "What fills the tenant's SharePoint storage and what to clean up: "
    "sites, folders, large and old files, version history and recycle bins.",
    ("sharepoint_storage", "tenant_profile", "sharepoint_usage", "site_permissions"),
    group="files",
    order=20,
    keywords="spo quota full space versions recycle bin large old files cleanup version history off "
    "versioning library settings",
)
def storage(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = (snap.objects("sharepoint_storage", "storage_status") or [None])[0]
    if status is None:
        report.unavailable = (
            'SharePoint storage hasn\'t been scanned yet. Refresh "SharePoint storage" on the client page.'
        )
        return
    if not status.get("available"):
        report.unavailable = (
            NoLicence("This tenant has no SharePoint licence.")
            if status.get("reason") == "no_sharepoint"
            else DENIED_TEXT
            if status.get("reason") == "denied"
            else "Office Sentry can't read this tenant's files yet. It needs the Sites.Read.All "
            "permission: open the client page, send the consent link to the client's Global "
            "Admin again and ask them to accept."
        )
        return
    # Microsoft's own sites (search, content types) aren't listed, though what they use is in the total.
    every_site = snap.objects("sharepoint_storage", "site_storage") or []
    sites = [s for s in every_site if not (s.get("system") or is_system_site(s.get("url")))]
    libs = [
        x
        for x in snap.objects("sharepoint_storage", "library_storage") or []
        if not x.get("personal") and not is_system_site(x.get("siteUrl"))
    ]
    used, quota = tenant_storage(snap)
    unsized = sites_unsized(snap)  # sites left out of it: SharePoint didn't say what they use
    whole = used is not None and not unsized
    least = "" if whole else "At least "
    points = storage_points(snap, "sharepoint")
    growth = _growth(points, now)

    hold = sum(x.get("total") or 0 for x in libs if x.get("preservationHold"))
    current = sum(x.get("current") or 0 for x in libs if not x.get("preservationHold"))
    versions = sum(x.get("versions") or 0 for x in libs if not x.get("preservationHold"))
    unsplit = sum(x.get("unsplit") or 0 for x in libs if not x.get("preservationHold"))
    recycle = sum(s.get("recycleBin") or 0 for s in sites)
    in_bins, bins_known = known_total([{"recycleBin": s.get("recycleBin")} for s in sites], "recycleBin", size)
    stale_bytes = sum(x.get("staleBytes") or 0 for x in libs)
    stale_files = sum(x.get("staleFiles") or 0 for x in libs)
    years = STALE_DAYS // 365

    if used is None:
        report.tiles.append(Tile("SharePoint storage used", NOT_KNOWN, "SharePoint didn't say", rows=SPACE))
        used = 0
    elif quota:
        pct = 100 * used / quota.total
        report.tiles.append(
            Tile(
                "Storage limit used",
                least + (_percent(used, quota.total) or "0%"),
                f"{least}{size(used)} of {size(quota.total)} (estimated)",
                "bad" if pct >= 95 else ("warn" if pct >= 85 else "ok" if whole else None),
                SPACE,
            )
        )
        if used > quota.total:
            over = (least or "About ") + size(used - quota.total)
            free = Tile(
                "Free space",
                "None",
                f"{over} over; Microsoft can make sites read-only until there's room",
                "bad",
                SPACE,
            )
        else:
            left = quota.total - used
            free = Tile(
                "Free space",
                size(left) if whole else f"At most {size(left)}",
                _months_left(left, growth) if whole else f"Not known for {plural(unsized, 'site')}",
                rows=SPACE,
            )
        report.tiles.append(free)
    else:
        report.tiles.append(
            Tile(
                "SharePoint storage used",
                least + size(used),
                "No SharePoint licence found to size the quota",
                rows=SPACE,
            )
        )
    report.tiles += [
        Tile(
            "Older versions",
            size(versions),
            f"{_percent(versions, used) or '0%'} of storage" if whole else "Share of storage not known",
            "warn" if whole and used and versions / used >= 0.25 and versions >= WORTH_TRIMMING else None,
            Rows("Files with the most version history"),
        ),
        Tile(
            "Recycle bins",
            in_bins,
            "Freed when emptied",
            "warn" if whole and used and recycle / used >= 0.1 else None,
            Rows("Largest items in recycle bins"),
            metric_trend(snap, "sharepoint.storage.recycle_bin_bytes", now, size),
        ),
        Tile(
            f"Untouched for {years} years",
            size(stale_bytes),
            f"{stale_files:,} {nouns(stale_files, 'file')}",
            rows=Rows(f"Largest files untouched for {years} years"),
            trend=metric_trend(snap, "sharepoint.storage.stale_bytes", now, size),
        ),
    ]
    if used and quota and whole and all(s.get("recycleBin") is not None for s in sites):
        report.facts["storage"] = {
            "used": used, "limit": quota.total, "files": current + unsplit, "versions": versions, "bins": recycle,
            "holds": hold, "other": max(used - current - versions - unsplit - recycle - hold, 0), "old": stale_bytes,
            "unsplit": unsplit,
        }  # fmt: skip
    # Storage over time and where it's heading, against the tenant's limit: the question a client with full
    # SharePoint asks first ("when do we run out?").
    report.chart = storage_chart(
        points, "SharePoint storage over time and forecast", now, quota.total if quota else None
    )
    report.chart_title = (
        f"Storage over time, and where it's heading at the last {GROWTH_DAYS} days' rate"
        if forecast(points, now, quota.total if quota else None)
        else "Storage over time"
    )
    if not status.get("complete"):
        report.notes.append(
            "Some sites or libraries were too large to read in full, so their figures are partial. "
            "The last SharePoint storage run on the client page says which."
        )

    gaps = [
        f"{name} for {plural(n, 'site')}"
        for name, n in (
            ("the storage used", sum(s.get("used") is None for s in every_site)),
            ("the recycle bin's size", sum(s.get("recycleBin") is None for s in sites)),
        )
        if n
    ]
    if gaps:
        report.notes.append(
            f"SharePoint didn't give {' or '.join(gaps)}. Those are not known, so totals may be too low."
        )

    parts = Section(
        "Where the space goes",
        ["Part", "Size", "Share of storage", "How to free it"],
        drifts=("Size", "Share of storage"),
        intro="Everything stored in SharePoint sites, by what it is."
        + (f" The tenant has about {size(quota.total)} ({quota.explained})." if quota else ""),
        empty="No SharePoint storage in use.",
        about=(),
    )
    parts.chart = Chart("Part", ("Size",), ranked=False, title="By part")
    other = max(used - current - versions - unsplit - recycle - hold, 0)
    for label, value, key in sorted(
        [
            ("Current files", current, "current"),
            ("Older versions of files", versions, "versions"),
            ("Files with an unknown share of older versions", unsplit, "unsplit"),
            ("Recycle bins", recycle, "recycle"),
            ("Preservation Hold libraries", hold, "hold"),
            ("Lists, pages and other", other if whole else 0, "other"),  # what's left of a total, which has to be known
        ],
        key=lambda p: -p[1],
    ):
        if value:
            part = label
            if key == "versions" and _top(snap, "version_file", "versions", 1):
                part = PageLink(label, f"/tenants/{snap.tenant['id']}/data/{report.key}#t-{slug(MOST_VERSIONS)}")
            parts.add([part, size(value), _percent(value, used) if whole else NOT_KNOWN, HOW[key]])

    by_site = Section(
        "Sites by storage",
        [
            "Site",
            "Storage used",
            "Current files",
            "Older versions",
            "Recycle bin",
            f"Untouched {years}+ years",
            "Site limit",
            "Last change",
        ],
        drifts=("Storage used", "Current files", "Older versions", "Recycle bin", f"Untouched {years}+ years"),
        intro="Largest first. Storage used includes versions, the recycle bin and everything else on the site."
        + (
            f" {plural(len(every_site) - len(sites), 'site')} Microsoft keeps for itself, such as search, "
            f"{verb(len(every_site) - len(sites), 'is', 'are')} left out."
            if len(every_site) > len(sites)
            else ""
        ),
        empty="No sites.",
    )
    by_site.chart = Chart(
        "Site",
        ("Current files", "Older versions", "Recycle bin"),
        # A site whose use isn't known would be drawn as using nothing: its bar is what's known to be in it instead.
        total="Storage used" if all(s.get("used") is not None for s in sites) else "",
        title="Largest sites",
    )
    for s in sorted(sites, key=lambda s: -(s.get("used") or 0)):
        room = f" ({_percent(s['used'], s['limit'])} used)" if s.get("used") is not None and s.get("limit") else ""
        limit = s.get("limit")
        state = s.get("state")
        by_site.add(
            [
                _site_cell(s),
                known(s.get("used"), size),
                size(s.get("current") or 0),
                size(s.get("versions") or 0),
                known(s.get("recycleBin"), size),
                size(s.get("staleBytes") or 0),
                f"{size(limit)}{room}" if limit else "Tenant storage",
                _date(s.get("lastModified")) or "None",
            ],
            {"exceeded": "critical", "critical": "high", "nearing": "medium"}.get(state) if limit else None,
        )

    folders = Section(
        "Largest folders",
        ["Folder", "Location", "Size", "Files", "Share of library"],
        intro="Size includes every version of every file inside. Folders inside a listed folder can appear too.",
        empty="No folders.",
        compare=False,
    )
    lib_size = {(x.get("siteUrl"), x.get("library")): x.get("total") or 0 for x in libs}
    for r in _top(snap, "large_folder", "total", SHOW_FOLDERS):
        folders.add(
            [
                _file_cell(r),
                _location(r),
                size(r.get("total")),
                f"{r.get('files') or 0:,}",
                _percent(r.get("total") or 0, lib_size.get((r.get("siteUrl"), r.get("library")))),
            ]
        )

    largest = Section(
        "Largest files",
        ["File", "Location", "Size", "Older versions", "Version", "Last change", "Changed by"],
        intro="Size includes older versions. Not known: SharePoint hasn't said how much of the file is older versions.",
        empty="No files.",
        compare=False,
    )
    for r in _top(snap, "large_file", "total", SHOW_FILES):
        largest.add(
            [
                _file_cell(r),
                _location(r),
                size(r.get("total")),
                older_versions(r),
                _version(r),
                _date(r.get("lastModified")),
                r.get("modifiedBy"),
            ]
        )

    history = Section(
        MOST_VERSIONS,
        ["File", "Location", "Older versions", "Current size", "Version", "Last change"],
        intro="Files saved many times, often by AutoSave or sync. A version limit on their library stops this growing."
        f" Only the {SHOW_FILES} with the most are listed, so they can add up to less than all older versions.",
        empty="No file keeps older versions.",
        compare=False,
    )
    for r in _top(snap, "version_file", "versions", SHOW_FILES):
        history.add(
            [
                _file_cell(r),
                _location(r),
                size(r.get("versions")),
                size(r.get("current")),
                _version(r),
                _date(r.get("lastModified")),
            ]
        )

    old = Section(
        f"Largest files untouched for {years} years",
        ["File", "Location", "Size", "Last change", "Changed by"],
        intro="Candidates to archive or delete. Check with the site owner first.",
        empty=f"No file has gone {years} years without a change.",
        compare=False,
    )
    for r in _top(snap, "stale_file", "total", SHOW_FILES):
        old.add([_file_cell(r), _location(r), size(r.get("total")), _date(r.get("lastModified")), r.get("modifiedBy")])

    libraries = Section(
        "Libraries",
        ["Library", "Size", "Current files", "Older versions", "Files", "Highest version", "Last change"],
        drifts=("Size", "Current files", "Older versions", "Files", "Highest version"),
        intro="Every document library, largest first. Preservation Hold libraries hold copies kept "
        "by retention policies.",
        empty="No libraries.",
    )
    for x in sorted(libs, key=lambda x: -(x.get("total") or 0)):
        name = f"{x.get('site')} / {x.get('library')}"
        libraries.add(
            [
                Link(name, x["webUrl"]) if x.get("webUrl") else name,
                size(x.get("total") or 0),
                size(x.get("current") or 0),
                size(x.get("versions") or 0),
                f"{x.get('files') or 0:,}",
                x.get("maxVersion") or "",
                _date(x.get("lastModified")) or "None",
            ],
            "medium" if x.get("preservationHold") and x.get("total") else None,
        )

    bins = Section(
        "Largest items in recycle bins",
        ["Item", "Site", "Size", "Deleted", "Deleted from"],
        intro="From the sites with the fullest recycle bins. These leave on their own 93 days after "
        "deletion, or straight away when the bin is emptied.",
        empty=f"Microsoft counts {size(recycle)} in the sites' recycle bins but didn't list what's in them. It may be "
        "in a second-stage recycle bin, which a site administrator can open and empty."
        if recycle
        else "Recycle bins are empty."
        if bins_known
        else "SharePoint didn't say what's in every site's recycle bin, so this isn't known.",
        compare=False,
    )
    for r in _top(snap, "recycle_item", "size", SHOW_RECYCLED):
        bins.add([r.get("name"), _site_cell(r), size(r.get("size")), _date(r.get("deleted")), r.get("from")])

    drives = snap.objects("sharepoint_storage", "onedrive_storage") or []
    untold = sum(d.get("used") is None or not d.get("limit") for d in drives)
    full = Section(
        "OneDrives nearly full",
        ["Person", "Used", "Quota", "Share used", "Recycle bin", "Older versions"],
        drifts=("Used", "Share used", "Recycle bin", "Older versions"),
        intro=f"OneDrives over {NEARLY_FULL:.0%} of their own quota. OneDrive storage doesn't count "
        "towards the tenant's SharePoint storage."
        + (f" How full {plural(untold, 'OneDrive')} {verb(untold, 'is', 'are')} isn't known." if untold else ""),
        empty=f"No OneDrive is more than {NEARLY_FULL:.0%} full."
        if not untold
        else f"None found, but how full {plural(untold, 'OneDrive')} {verb(untold, 'is', 'are')} isn't known.",
    )
    for d in sorted(
        drives,
        key=lambda d: -((d.get("used") or 0) / (d.get("limit") or 1)),
    ):
        share = (d.get("used") or 0) / d["limit"] if d.get("limit") else 0
        if share >= NEARLY_FULL:
            full.add(
                [
                    d.get("owner"),
                    size(d.get("used") or 0),
                    size(d["limit"]),
                    _percent(d.get("used") or 0, d["limit"]),
                    known(d.get("recycleBin"), size),
                    size(d.get("versions") or 0) if d.get("scanned") else "Not read",
                ],
                "high" if share >= 0.95 else "medium",
            )

    sections = [parts, by_site, folders, largest, history, old, libraries, bins, full]
    personal = _top(snap, "onedrive_file", "total", SHOW_FILES)
    if personal:
        mine = Section(
            "Largest files in nearly full OneDrives",
            ["File", "Person", "Size", "Older versions", "Last change"],
            intro="What the owner can move or delete to free their OneDrive.",
            compare=False,
        )
        for r in personal:
            mine.add(
                [
                    _file_cell(r),
                    (r.get("site") or "").removeprefix("OneDrive of "),
                    size(r.get("total")),
                    older_versions(r),
                    _date(r.get("lastModified")),
                ]
            )
        sections.append(mine)
    sections.append(_few_versions(snap))
    report.sections = sections
    report.footnote = (
        f"Read {status.get('files') or 0:,} files in {status.get('libraries') or 0} libraries on "
        f"{status.get('sites') or 0} sites. Sizes come from SharePoint's own storage figures, which "
        "it updates a few times a day, so they can differ slightly from the admin centre."
        + (
            " The tenant's storage is estimated from its licences; the SharePoint admin centre shows the exact figure."
            if quota
            else ""
        )
    )


def _few_versions(snap: TenantSnapshot) -> Section:
    """Libraries where a file that's overwritten or encrypted can't be put back from its version history."""
    section = Section(
        NO_VERSIONS,
        ["Library", "Site", "Older versions kept"],
        intro="When somebody overwrites a file here, or ransomware encrypts it, there may be no earlier version to go "
        "back to. Turn on version history in the library's settings.",
        empty="Every library keeps older versions of its files.",
        needs=("site_permissions",),
        about=("Library", "Site"),
    )
    status = (snap.objects("site_permissions", "permissions_status") or [{}])[0]
    sites = snap.objects("site_permissions", "site") or []
    # Whether version history is on, for every library SharePoint said it for.
    told = {s["_id"]: [x.get("versioning") is not None for x in s.get("libraries") or []] for s in sites}
    if not any(s.get("libraries") == [] or any(told[s["_id"]]) for s in sites):
        section.unread = tuple(section.columns)
        section.empty = (
            "Not checked: this needs the client to approve the SharePoint permission."
            if status.get("reason") == "consent"
            else "Not checked: the settings of the client's libraries haven't been read yet."
        )
        return section
    unread = (status.get("unreadable") or 0) + sum(s.get("libraries") is None or not all(told[s["_id"]]) for s in sites)
    for s in sorted(sites, key=lambda s: as_text(s.get("name")).lower()):
        for x in s.get("libraries") or []:
            address = as_text(x.get("url"))
            if unquote(address).rsplit("/", 1)[-1].lower() in OWN_LIBRARIES:
                continue
            limit = x.get("majorLimit")
            if x.get("versioning") is False:
                kept, flag = "None", "medium"
            elif x.get("versioning") is True and isinstance(limit, int) and 0 < limit < FEW_VERSIONS:
                kept, flag = f"Up to {limit}", "low"
            else:
                continue
            section.add(
                [
                    Link(as_text(x.get("title")), address) if address else as_text(x.get("title")),
                    Link(as_text(s.get("name")), as_text(s.get("url"))),
                    kept,
                ],
                flag,
            )
    section.worst_first()
    if unread or not status.get("complete", True):
        section.intro += " Some sites couldn't be read, so there may be more."
        if not section.rows:
            section.empty = "None found, but some sites couldn't be read."
    return section
