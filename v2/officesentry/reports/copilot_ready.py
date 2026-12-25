"""Ready for Copilot: what people could suddenly find if Microsoft 365 Copilot were switched on.

Copilot answers from whatever the person asking can already open, so this lists what everyone can open: sites, and
files and folders shared with everyone. It reads what Site access, Shared files, Groups and Data protection rules
collected; nothing here calls Microsoft, and no file's contents are ever read ("Check first" goes by names alone).

A file shared by a link is only found by someone who has opened that link, while one given to everyone directly, or
in a site open to everyone, is found straight away (Microsoft's "Shareable links" page, read 23 December 2026).
"""

from __future__ import annotations

import re
from datetime import datetime

from .. import data_protection as dp
from .. import usage
from ..collectors.sharepoint_lookup import is_system_site
from ..item_access import expired, grants, shared_items
from ..snapshot import TenantSnapshot
from ..text import counted, plural, verb
from ..usage_sites import finder
from .copilot import _holders
from .data_protection import labels_in_use
from .data_reports import Chart, DataReport, Rows, Section, Tile, _date, metric_trend
from .registry import report
from .set_aside import NoLicence
from .sharepoint import _item_cell, _location, site_type
from .site_access import _names, _owners, _site_cell

FIRST = "Before you switch it on"
SITES = "Sites anyone here can open"
FILES = "Files shared with everyone"
OWNERLESS = "Sites nobody looks after"

NOW, LINK = "Straight away", "Once they open the link"
NOT_KNOWN = "Not known"
NO_PERMISSION = "it needs the Sites.Read.All permission: send the consent link again from the client page"

# Words in a name that suggest it's worth checking before anything else. Whole words, any case.
WORTH_CHECKING = {
    "Pay": "payroll salary salaries wages bonus bonuses remuneration payslip payslips p45 p60",
    "Staff records": "hr personnel disciplinary grievance grievances redundancy redundancies dismissal appraisal "
    "appraisals sickness recruitment",
    "Money": "finance finances accounts bank banking invoices tax vat budget budgets forecast",
    "Legal": "legal contract contracts solicitor solicitors nda litigation tribunal settlement",
    "The board": "board directors shareholders acquisition merger",
    "Passwords": "password passwords credentials secrets",
    "Personal details": "passport passports medical health safeguarding dbs gdpr",
    "Marked private": "confidential private restricted sensitive",
}
_WORDS = {word: about for about, words in WORTH_CHECKING.items() for word in words.split()}


def check_first(*names) -> list[str]:
    """What a name suggests is inside ("Pay", "Legal"), from the words in it."""
    found = [_WORDS.get(w) for n in names if isinstance(n, str) for w in re.findall(r"[a-z0-9]+", n.lower())]
    return list(dict.fromkeys(f for f in found if f))


def _status(snap: TenantSnapshot, collector: str, kind: str) -> tuple[str, str]:
    """Whether a collection has anything to read ("read", "waiting" or "failed"), and what to do when it hasn't."""
    found = (snap.objects(collector, kind) or [None])[0]
    title = "Site access" if collector == "site_access" else "Shared files"
    if not isinstance(found, dict):
        return "failed", f'refresh "{title}" on the client page'
    if found.get("available"):
        return "read", ""
    reason = found.get("reason")
    if reason == "no_sharepoint":
        return "none", "this tenant has no SharePoint licence"
    if reason == "denied":
        return "failed", f"Microsoft refused access; see the {title} collection's log"
    return "waiting", NO_PERMISSION


def _why(row: dict, public: set[str]) -> list[str]:
    """Why everyone here can open a site."""
    group = row.get("group") if isinstance(row.get("group"), dict) else {}
    out = []
    if row.get("everyone"):
        out.append("Shared with everyone, guests too" if row["everyone"] == "all" else "Shared with everyone")
    if group.get("id") in public:
        out.append("Public team" if group.get("isTeam") else "Public group")
    return out


def _everyone_grant(grant: dict) -> bool:
    """A file given to everyone directly. Files scanned before 2.10.0 only have the name, in English."""
    if grant.get("how") != "Direct":
        return False
    return bool(grant.get("everyone")) or grant.get("who") in ("Everyone", "Everyone except external users")


def _shared(item: dict) -> list[str]:
    """How a file or folder is shared with everyone, the way Copilot finds straight away first."""
    grants = [g for g in item.get("grants") or [] if isinstance(g, dict)]
    out = ["Given to everyone"] if any(_everyone_grant(g) for g in grants) else []
    if item.get("orgLinks"):
        out.append("Link for the whole organisation")
    if item.get("exposure") == "anyone":
        out.append("Link for anyone")
    return out


def _sites(snap: TenantSnapshot) -> list[dict]:
    """The client's sites, each with Microsoft's usage figures for it as ``used`` ({} when it has none yet)."""
    usage = finder(snap)
    out = []
    for r in snap.objects("site_access", "site") or []:
        if isinstance(r, dict) and not is_system_site(r.get("url"), r.get("template")):
            used = usage(r.get("_id"), r.get("url")) or {}
            out.append({**r, "used": used, "template": r.get("template") or used.get("template")})
    return out


def _kind(row: dict) -> str:
    return site_type({"template": row.get("template")}) if row.get("template") else "Unknown"


def _open_sites(snap: TenantSnapshot, rows: list[dict], public: set[str], read: bool) -> Section:
    table = Section(
        SITES,
        ["Site", "Type", "Why", "Check first", "Owners", "Last activity"],
        intro="Copilot can use everything in these sites to answer anyone here, straight away. Check first goes by "
        "the site's name alone.",
        empty="No site is open to everyone." if read else "Couldn't be read; see the notes above.",
    )
    found = [(r, why, check_first(r.get("name"))) for r in rows if (why := _why(r, public))]
    for r, why, check in sorted(found, key=lambda f: (not f[2], str(f[0].get("name") or "").lower())):
        table.add(
            [
                _site_cell(r),
                _kind(r),
                why,
                check,
                _owners(r) or ("None" if r.get("ownerCount") == 0 else NOT_KNOWN),
                (_date(r["used"].get("lastActivityDate")) or "None recorded") if r["used"] else NOT_KNOWN,
            ],
            "high" if check else "medium",
        )
    return table


def _files(items: list[dict], read: bool) -> Section:
    table = Section(
        FILES,
        ["File or folder", "Location", "How it's shared", "Copilot finds it", "Check first", "Last modified"],
        intro="Something given to everyone directly is found straight away. Something shared by a link is only found "
        "for the people who have opened that link. A shared folder is listed once, and covers everything in it.",
        empty="No file or folder is shared with everyone." if read else "Couldn't be read; see the notes above.",
        filter_columns=("Copilot finds it",),
        chart=Chart("How it's shared", title="How files are shared with everyone", ranked=False),
        about=("File or folder", "Location"),
    )
    rows = []
    for i in items:
        if how := _shared(i):
            direct = how[0] == "Given to everyone"
            check = check_first(i.get("path") or i.get("name"), i.get("site"), i.get("library"))
            rows.append((not (direct and check), not check, not direct, _location(i), i.get("path") or "", i, how))
    for no_direct_check, no_check, not_direct, where, _, i, how in sorted(rows, key=lambda r: r[:5]):
        flag = "high" if not no_direct_check else "medium" if not (no_check and not_direct) else "low"
        table.add(
            [
                _item_cell(i),
                where,
                how,
                LINK if not_direct else NOW,
                check_first(i.get("path") or i.get("name"), i.get("site"), i.get("library")),
                _date(i.get("lastModified")),
            ],
            flag,
        )
    return table


def _nobody(rows: list[dict], public: set[str], read: bool) -> Section:
    table = Section(
        OWNERLESS,
        ["Site", "Type", "Open to everyone", "Admins", "Check first"],
        intro="With no owner, nobody can say whether what's in a site should be found. Give each one an owner, then "
        "ask them to look through it.",
        empty="Couldn't be read; see the notes above."
        if not read
        else "Every site whose owners are known has one."
        if any(r.get("ownerCount") is None for r in rows)
        else "Every site has an owner.",
    )
    for r in sorted(rows, key=lambda r: (not _why(r, public), str(r.get("name") or "").lower())):
        if r.get("ownerCount") == 0:
            is_open = bool(_why(r, public))
            shown = True if is_open else NOT_KNOWN if r.get("everyoneKnown") is False else False
            table.add(
                [_site_cell(r), _kind(r), shown, _names(r.get("admins") or []) or "None", check_first(r.get("name"))],
                "high" if is_open else "medium",
            )
    return table


def _have_copilot(snap: TenantSnapshot) -> list | None:
    """Everyone with a Copilot licence, as the Microsoft 365 Copilot report counts them; None when it isn't known."""
    licences = snap.objects("tenant_profile", "subscribed_sku")
    if licences is None or snap.objects("users", "user") is None:
        return None
    status = usage.status(snap) or {}
    rows = usage.people(snap) if status.get("available") else {}
    return _holders(snap, rows, usage.copilot_skus(licences), bool(status.get("concealed")))


def _found(n: int, noun: str, read: bool, unknown: int = 0) -> str:
    if not read:
        return NOT_KNOWN
    text = counted(n, noun) if n else "None"
    return f"{text}, not known for {unknown:,}" if unknown else text


def _first(snap: TenantSnapshot, counts: dict, holders: list | None) -> Section:
    table = Section(
        FIRST,
        ["What to check", "Where it stands", "What to do"],
        intro="Copilot gives nobody new access. It finds what they could already open but would never have come "
        "across, so tidy these first.",
        compare=False,  # each line is a count of a table below, which What changed already compares
    )
    sites_read, files_read, unknown = counts["sites_read"], counts["files_read"], counts["unknown"]

    def add(what: str, stands: str, todo: str, flag: str | None, unread: str = "See the notes above") -> None:
        known = not stands.startswith(NOT_KNOWN)
        table.add([what, stands, (todo if flag else "Nothing") if known else unread], flag)

    n = counts["open"]
    add(
        SITES,
        _found(n, "site", sites_read, unknown),
        "Keep the ones meant for everyone, such as an intranet, and close the rest"
        if n
        else "Check the ones not known",
        ("high" if counts["open_first"] else "medium") if n else "low" if sites_read and unknown else None,
    )
    n = counts["direct"]
    add(
        "Files given to everyone directly",
        _found(n, "file or folder", files_read) if n != 1 else "1 file or folder",
        "Share them with the people who need them instead",
        "high" if n else None,
    )
    n = counts["links"]
    add(
        "Files everyone can open with a link",
        _found(n, "file or folder", files_read) if n != 1 else "1 file or folder",
        "Remove links nobody needs, and make new links for named people by default",
        "medium" if n else None,
    )
    n = counts["ownerless"]
    add(
        OWNERLESS,
        _found(n, "site", sites_read, counts["owner_unknown"]),
        "Give each one an owner" if n else "Check the ones not known",
        "medium" if n else "low" if sites_read and counts["owner_unknown"] else None,
    )
    found = dp.status(snap)
    if dp.was_read(found, "labels", "label_policies"):
        usable = labels_in_use(snap)
        locks = sum(r.get("encrypts") is True for r in usable)
        encrypting = f"{locks or 'none'} that {verb(locks, 'encrypts', 'encrypt')}"
        stands = f"{plural(len(usable), 'label')} people can use, {encrypting}"
        add(
            "Sensitivity labels",
            stands if usable else "None people can use",
            "Offer a label that encrypts, so Copilot leaves those files alone unless someone has the right to copy"
            if usable
            else "Set some up, so people can mark what's confidential",
            None if locks else "medium",
        )
    else:
        add("Sensitivity labels", NOT_KNOWN, "", None, "See the Data protection report")
    level, policies = dp.covered(snap, dp.COPILOT)
    add(
        "Data loss rules for Copilot",
        f"{level}: {', '.join(policies)}" if policies else "No rule covers it" if level == dp.NONE else level,
        "Add a rule that keeps labelled files out of Copilot's answers (needs E5 or the Purview add-on)",
        None if level in (dp.STOPS, dp.NOT_KNOWN) else "low",
        "See the Data protection report",
    )
    if holders is None:
        table.add(["Copilot licences", NOT_KNOWN, "Refresh Users, and Tenant profile and licences, on the client page"])
    else:
        # A count only. Who they are is in the Microsoft 365 Copilot report, which not everyone who opens this one may.
        table.add(
            ["Copilot licences", f"{len(holders):,} already given out", "See who in the Microsoft 365 Copilot report"]
            if holders
            else ["Copilot licences", "None given out yet", "Start with a few people who know what to look for"]
        )
    return table


@report(
    "copilot-ready",
    "Ready for Copilot",
    "If you switch Copilot on, what people could suddenly find: sites and files open to everyone, sites nobody looks "
    "after, and what keeps sensitive files out of its answers.",
    (
        "site_access",
        "shared_files",
        "groups",
        "sharepoint_usage",
        dp.COLLECTOR,
        "users",
        "tenant_profile",
        "m365_usage",
    ),
    group="files",
    order=45,
    keywords="copilot readiness oversharing overshared ai adoption permissions sensitive everyone public teams "
    "sensitivity labels dlp rollout prepare",
    uses=("sharing",),
)
def copilot_ready(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    site_state, site_todo = _status(snap, "site_access", "access_status")
    file_state, file_todo = _status(snap, "shared_files", "scan_status")
    sites_read, files_read = site_state == "read", file_state == "read"
    if not sites_read and not files_read:
        if site_state == file_state == "none":
            out.unavailable = NoLicence(
                "This tenant has no SharePoint licence, so there are no files for Copilot to find."
            )
        else:
            out.unavailable = f"Office Sentry hasn't read this client's sites and files yet: {site_todo or file_todo}."
        return
    if not sites_read:
        out.notes.append(f"Which sites are open to everyone isn't known: {site_todo}.")
    if not files_read:
        out.notes.append(f"Which files are shared with everyone isn't known: {file_todo}.")

    sites = _sites(snap) if sites_read else []
    groups = snap.objects("groups", "group")
    public = {
        g["_id"]
        for g in groups or []
        if isinstance(g, dict) and g.get("_id") and g.get("visibility") == "Public" and g.get("kind") == "microsoft365"
    }
    if groups is None and sites_read:
        out.notes.append("Which teams are public isn't known until Groups has been collected.")
    items = [
        {**i, "grants": [g for g in grants(i) if not expired(g, now)]}  # Copilot finds nothing through what has ended
        for i in (shared_items(snap, now) or [] if files_read else [])
    ]
    holders = _have_copilot(snap)

    open_table = _open_sites(snap, sites, public, sites_read)
    files_table = _files(items, files_read)
    nobody = _nobody(sites, public, sites_read)
    direct = sum(row[3] == NOW for row in files_table.rows)
    counts = {
        "sites_read": sites_read,
        "files_read": files_read,
        "open": len(open_table.rows),
        "open_first": open_table.flags.count("high"),
        "unknown": sum(r.get("everyoneKnown") is False and not _why(r, public) for r in sites),
        "direct": direct,
        "links": len(files_table.rows) - direct,
        "ownerless": len(nobody.rows),
        "owner_unknown": sum(r.get("ownerCount") is None for r in sites),
    }
    out.sections = [
        _first(snap, counts, holders),
        open_table,
        files_table,
        nobody,
    ]
    out.tiles = _tiles(snap, now, counts, holders)
    protection = dp.status(snap) or {}
    out.parts = {
        "sites": site_state,
        "files": file_state,
        "protection": protection["state"] if isinstance(protection.get("state"), str) else "failed",
    }
    if not dp.was_read(protection, "dlp_policies", "dlp_rules", "labels", "label_policies"):
        out.notes.append(
            "Labels and data loss rules aren't known yet. See the Data protection report for what it's waiting for."
        )
    out.footnote = (
        "Copilot only answers from what the person asking can already open. Office Sentry never reads what's inside "
        "a file: Check first is a guess from names, so a plain name can still hide something private."
    )


def _tiles(snap: TenantSnapshot, now: datetime, counts: dict, holders: list | None) -> list[Tile]:
    sites_read, files_read, unknown = counts["sites_read"], counts["files_read"], counts["unknown"]
    n, files = counts["open"], counts["direct"] + counts["links"]
    return [
        Tile(
            SITES,
            n if sites_read else NOT_KNOWN,
            (f"Not known for {plural(unknown, 'more site')}" if unknown else "Shared with everyone, or a public team")
            if sites_read
            else "Site access couldn't be read",
            ("bad" if counts["open_first"] else "warn" if n else None if unknown else "ok") if sites_read else None,
            Rows(SITES),
        ),
        Tile(
            FILES,
            files if files_read else NOT_KNOWN,
            f"{counts['direct']:,} found straight away, the rest by link" if files_read else "Files couldn't be read",
            ("bad" if counts["direct"] else "warn" if files else "ok") if files_read else None,
            Rows(FILES),
        ),
        Tile(
            "Sites with no owner",
            counts["ownerless"] if sites_read else NOT_KNOWN,
            "Nobody enabled owns them" if sites_read else "Site access couldn't be read",
            ("bad" if counts["ownerless"] else "ok") if sites_read else None,
            Rows(OWNERLESS),
            metric_trend(snap, "sites.ownerless", now) if sites_read else None,
        ),
        Tile(
            "People with Copilot",
            len(holders) if holders is not None else NOT_KNOWN,
            "People who already have Copilot" if holders is not None else "Accounts haven't been collected",
        ),
    ]
