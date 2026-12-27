"""Rows for the file and sharing entries that no detail report has: sites, storage, OneDrives and shared files put
together with the people they belong to. ``files_joined.py`` has the entries, ``teams_tables.py`` the rows about teams
and phones.

Whether somebody can still sign in comes from Users, their department and manager from Departments and managers, and
the rest from the same readings, by the same rules, as the reports about sites and shared files.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta

from ... import capabilities, outsiders
from ...collectors.sharepoint_lookup import DENIED_TEXT, is_system_site
from ...devices import parse_day
from ...item_access import expired, grants, shared_items
from ...licences import last_sign_in, never_signed_in
from ...snapshot import TenantSnapshot
from ...text import plural
from ...usage_sites import finder, usage_sites
from ..data_reports import DataReport, Link, Section, _date
from ..registry import source
from ..set_aside import NoLicence
from ..sharepoint import (
    NOT_KNOWN,
    _item_cell,
    _location,
    _usage,
    known,
    known_total,
    owner_label,
    scan_coverage,
    sharing_word,
    site_cell,
    site_names,
    site_type,
    size,
    url_key,
)

FILES, IDENTITY = "reports.files", "reports.identity"
WORKING, BLOCKED, DELETED, GUEST = "Can sign in", "Blocked", "Deleted", "From outside"
NO_ACCOUNT = "No account here"
NOT_SET = "Not set"
LISTED = 20  # names in one cell before "and N more"
UNMANAGED = {"None": "Full access", "AllowLimitedAccess": "Browser only", "BlockAccess": "Blocked"}


# -- What the tables share -------------------------------------------------------------------------


class People:
    """The client's accounts by address, and what's said about each."""

    def __init__(self, snap: TenantSnapshot):
        users = snap.objects("users", "user")
        details = snap.objects("user_details", "person")
        self.users, self.read = users or [], users is not None
        self.details = {d["_id"]: d for d in details or []}
        self.unread = () if details is not None else ("Department", "Manager")
        self.by_id = {u["_id"]: u for u in self.users}
        self.by_address: dict[str, dict] = {}
        for key in ("mail", "userPrincipalName"):  # the sign-in name last: it wins where two accounts share an address
            self.by_address |= {u[key].lower(): u for u in self.users if isinstance(u.get(key), str) and u[key]}
        self.domains = {
            u["userPrincipalName"].rpartition("@")[2].lower()
            for u in self.users
            if isinstance(u.get("userPrincipalName"), str) and not outsiders.from_outside(u)
        }

    def find(self, address) -> dict | None:
        return self.by_address.get(address.lower()) if isinstance(address, str) else None

    def status(self, address) -> str:
        """Whether whoever has this address can still sign in here."""
        user = self.find(address)
        if user is not None:
            return self.account(user)
        if not self.read or not isinstance(address, str) or "@" not in address:
            return NOT_KNOWN
        return DELETED if address.rpartition("@")[2].lower() in self.domains else NO_ACCOUNT

    @staticmethod
    def account(user: dict) -> str:
        if user.get("accountEnabled") is False:
            return BLOCKED
        return GUEST if outsiders.from_outside(user) else WORKING

    def department(self, user: dict | None) -> str:
        if user is None or self.unread:
            return NOT_KNOWN if self.unread else ""
        found = self.details.get(user["_id"], {}).get("department")
        return found.strip() if isinstance(found, str) else ""

    def manager(self, user: dict | None) -> str:
        if user is None or self.unread:
            return NOT_KNOWN if self.unread else ""
        found = self.details.get(user["_id"], {}).get("manager")
        if not isinstance(found, dict):
            return ""
        account = self.by_id.get(found.get("id")) or {}
        return account.get("userPrincipalName") or found.get("upn") or found.get("name") or ""


def signed_in(user: dict) -> str:
    if not user.get("signInActivityAvailable"):
        return "Not checked"
    last = last_sign_in(user)
    return last.date().isoformat() if last else never_signed_in(user)


def status_of(snap: TenantSnapshot, report: DataReport, collector: str, kind: str, title: str) -> dict | None:
    """A SharePoint collector's own account of its last run, or None with ``report.unavailable`` set."""
    status = (snap.objects(collector, kind) or [None])[0]
    if status is None:
        report.unavailable = f'{title} hasn\'t been collected yet. Refresh "{title}" on the client page.'
    elif not status.get("available"):
        reason = status.get("reason")
        report.unavailable = (
            NoLicence("This tenant has no SharePoint licence.")
            if reason == "no_sharepoint"
            else DENIED_TEXT
            if reason == "denied"
            else "Office Sentry can't read this tenant's sites and files yet. It needs the Sites.Read.All permission: "
            "send the client's Global Admin the consent link on the client page again."
        )
    return None if report.unavailable else status


def access_sites(snap: TenantSnapshot, report: DataReport) -> list[dict] | None:
    """Every site with who owns and can open it (Site access), or None with ``report.unavailable`` set."""
    status = status_of(snap, report, "site_access", "access_status", "Site access")
    if status is None:
        return None
    if n := status.get("unreadable"):
        report.notes.append(f"The list of people on {plural(n, 'site')} couldn't be read.")
    if not status.get("complete", True):
        report.notes.append("Some sites couldn't be read, so there may be more.")
    return [r for r in snap.objects("site_access", "site") or [] if not is_system_site(r.get("url"), r.get("template"))]


def shared(snap: TenantSnapshot, now: datetime, report: DataReport) -> list[dict] | None:
    """Every shared file and folder as it's shared now, or None with ``report.unavailable`` set."""
    status = status_of(snap, report, "shared_files", "scan_status", "Shared files")
    if status is None:
        return None
    covered = scan_coverage(snap, status)
    if not covered.whole:
        report.notes.append(f"There may be more shared files: {covered.missed}. Some couldn't be read.")
    return shared_items(snap, now) or []


def outside(item: dict) -> bool:
    return item.get("exposure") in ("anyone", "external")


def outside_edit(item: dict, now: datetime) -> bool:
    return any(g.get("outside") and g.get("can") == "Edit" and not expired(g, now) for g in grants(item))


def names(found: list[str]) -> list[str] | str:
    """As many names as a cell has room for."""
    found = sorted(found, key=str.lower)
    return found[:LISTED] + ([f"and {len(found) - LISTED} more"] if len(found) > LISTED else []) if found else "None"


def named(row: dict):
    name = row.get("name") or row.get("url") or "?"
    return Link(name, row["url"]) if row.get("url") else name


def yes_no(value: bool | None) -> str:
    return NOT_KNOWN if value is None else "Yes" if value else "No"


def tail(report: DataReport, *tables: Section, people: People | None = None) -> None:
    """The report's tables, saying which columns the departments that weren't read leave unknown."""
    for t in tables:
        if people is not None:
            t.unread = tuple(c for c in people.unread if c in t.columns)
    report.sections = list(tables)


# -- Sites -----------------------------------------------------------------------------------------


@source(
    "site-owner-people",
    "Who owns each site",
    "Each owner of each SharePoint site, with their department and whether they can still sign in.",
    ("site_access", "sharepoint_usage", "users", "user_details"),
    needs=(FILES, IDENTITY),
)
def site_owner_people(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    sites = access_sites(snap, report)
    if sites is None:
        return
    people, usage = People(snap), finder(snap)
    each = Section(
        "Owners of each site",
        [
            "Site",
            "Owner",
            "Account",
            "Department",
            "Manager",
            "Owners who can sign in",
            "External sharing",
            "Last used",
        ],
        intro="One line for each owner of each site. A site nobody owns isn't here: Site access lists those.",
        empty="No site has an owner.",
        needs=("site_access", "users"),
        about=("Site", "Owner"),
    )
    sole = Section(
        "People who own sites",
        ["Person", "Account", "Department", "Manager", "Sites", "Only owner of", "Which sites have only them"],
        intro="Sites where nobody else who can sign in is an owner. If this person leaves, those sites have nobody.",
        empty="No site has an owner.",
        needs=("site_access", "users"),
        about=("Person",),
    )
    owned: dict[str, list[tuple[str, bool]]] = defaultdict(list)
    uncounted = 0
    for s in sorted(sites, key=lambda s: (s.get("name") or "").lower()):
        count, used = s.get("ownerCount"), usage(s.get("_id"), s.get("url"))
        uncounted += count is None
        sharing = {"externalSharing": used.get("externalSharing")} if s.get("externalSharing") is None else s
        for o in s.get("owners") or []:
            who = o.get("upn") or o.get("name")
            if not who:
                continue
            user, account = people.find(who), people.status(who)
            each.add(
                [
                    named(s),
                    who,
                    account,
                    people.department(user),
                    people.manager(user),
                    known(count),
                    sharing_word(sharing),
                    (_date(used.get("lastActivityDate")) or "None recorded") if used else NOT_KNOWN,
                ],
                "high" if account in (BLOCKED, DELETED) and count == 0 else "low" if account != WORKING else None,
            )
            owned[who].append((s.get("name") or s.get("url") or "?", count == 1 and account in (WORKING, GUEST)))
    for who, held in sorted(owned.items(), key=lambda kv: (-sum(only for _, only in kv[1]), kv[0].lower())):
        user, alone = people.find(who), [name for name, only in held if only]
        sole.add(
            [
                who,
                people.status(who),
                people.department(user),
                people.manager(user),
                len(held),
                len(alone),
                names(alone),
            ],
            "low" if alone else None,
        )
    if uncounted:
        report.notes.append(
            f"Who owns {plural(uncounted, 'site')} can't be told in full: a group there hides who is in it, or the "
            "SharePoint permission isn't approved yet."
        )
    tail(report, each, sole, people=people)


@source(
    "site-admin-people",
    "Administrators of each site",
    "Each administrator of each SharePoint site, with whether they can still sign in.",
    ("site_access", "users", "user_details"),
    needs=(FILES, IDENTITY),
)
def site_admin_people(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    sites = access_sites(snap, report)
    if sites is None:
        return
    people = People(snap)
    table = Section(
        "Administrators of each site",
        ["Site", "Administrator", "Kind", "Account", "Department"],
        intro="Site administrators can open and change everything on a site, whatever its groups say. SharePoint "
        "doesn't always mark every one, so there may be more.",
        empty="SharePoint didn't list an administrator for any site, which doesn't mean there are none.",
        needs=("site_access", "users"),
        about=("Site", "Administrator"),
    )
    for s in sorted(sites, key=lambda s: (s.get("name") or "").lower()):
        for a in s.get("admins") or []:
            who = a.get("upn") or a.get("email") or a.get("name")
            if who:
                user, account = people.find(who), people.status(who)
                flag = "medium" if account in (BLOCKED, DELETED, GUEST, NO_ACCOUNT) else None
                table.add([named(s), who, "Person", account, people.department(user)], flag)
        for group in s.get("adminGroups") or []:
            table.add([named(s), group, "Group or role", "", ""])
    tail(report, table, people=people)


@source(
    "site-protection",
    "How each site is protected",
    "Each SharePoint site's sensitivity label, what it allows on devices you don't manage, and outside sharing.",
    ("sharepoint_usage", "shared_files", "site_access", "sharepoint_storage", "site_permissions"),
    needs=(FILES,),
)
def site_protection(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    if _usage(snap, report) is None:
        return
    called = site_names(snap)
    table = Section(
        "How each site is protected",
        ["Site", "Type", "Sensitivity label", "On devices you don't manage", "External sharing", "Last used"],
        intro="Full access: people can download and sync the site's files on any computer. A Conditional Access policy "
        "can still be stricter than the site.",
        empty="No sites.",
        needs=("sharepoint_usage",),
        about=("Site",),
    )
    for r in sorted(usage_sites(snap) or [], key=lambda r: url_key(r.get("url"))):
        if r.get("deleted") or site_type(r) == "System":
            continue
        rule = r.get("unmanagedDevicePolicy")
        table.add(
            [
                site_cell(r, called),
                site_type(r),
                "Set" if r.get("sensitivityLabel") else "None",
                UNMANAGED.get(rule, rule) if rule else NOT_KNOWN,
                sharing_word(r),
                _date(r.get("lastActivityDate")) or "None recorded",
            ]
        )
    tail(report, table)


# -- Storage ---------------------------------------------------------------------------------------


def _stored(snap: TenantSnapshot, report: DataReport) -> list[dict] | None:
    status = status_of(snap, report, "sharepoint_storage", "storage_status", "SharePoint storage")
    if status is None:
        return None
    if not status.get("complete"):
        report.notes.append("Some sites or libraries couldn't be read in full, so their figures are too low.")
    rows = snap.objects("sharepoint_storage", "site_storage") or []
    return [r for r in rows if not (r.get("system") or is_system_site(r.get("url")))]


def _part(n: int | None, whole: int | None) -> str:
    return NOT_KNOWN if n is None or whole is None else f"{100 * n / whole:.0f}%" if whole else ""


@source(
    "site-space",
    "Space you could get back",
    "What old versions and recycle bins take on each SharePoint site, and what each kind of site uses.",
    ("sharepoint_storage", "sharepoint_usage"),
    needs=(FILES,),
)
def site_space(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    rows = _stored(snap, report)
    if rows is None:
        return
    usage = finder(snap)
    table = Section(
        "Space you could get back",
        [
            "Site",
            "Old versions and recycle bin",
            "Old versions",
            "Recycle bin",
            "Storage used",
            "Share of the site",
            "Files untouched for 2 years",
        ],
        intro="Old versions and the recycle bin can go without losing a file as it is now. Untouched files are counted "
        "on their own, because some of their size is old versions too.",
        empty="No sites.",
        needs=("sharepoint_storage",),
        about=("Site",),
        compare=False,
    )

    def freed(r: dict) -> int | None:
        return None if r.get("recycleBin") is None else r["recycleBin"] + (r.get("versions") or 0)

    for r in sorted(rows, key=lambda r: -(freed(r) or 0)):
        table.add(
            [
                Link(r.get("site") or r["url"], r["url"]) if r.get("url") else r.get("site") or "?",
                known(freed(r), size),
                size(r.get("versions") or 0),
                known(r.get("recycleBin"), size),
                known(r.get("used"), size),
                _part(freed(r), r.get("used")),
                size(r.get("staleBytes") or 0),
            ]
        )
    kinds: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        kinds[site_type(usage(r.get("_id"), r.get("url")))].append({"used": r.get("used"), "files": r.get("files")})
    by_kind = Section(
        "Storage by kind of site",
        ["Kind of site", "Sites", "Storage used", "Files"],
        intro="Team sites belong to a group or team. Communication sites are for news and pages. Unknown: Microsoft's "
        "usage report doesn't have the site yet.",
        empty="No sites.",
        needs=("sharepoint_storage",),
        about=("Kind of site",),
        compare=False,
    )
    for kind, held in sorted(kinds.items(), key=lambda kv: -sum(r["used"] or 0 for r in kv[1])):
        by_kind.add([kind, len(held), known_total(held, "used", size)[0], known_total(held, "files")[0]])
    tail(report, table, by_kind)


# -- OneDrive --------------------------------------------------------------------------------------


def _onedrive_licences(snap: TenantSnapshot) -> set[str] | None:
    """The licences that come with a OneDrive, by ID. None when licences weren't read."""
    skus = snap.objects("tenant_profile", "subscribed_sku")
    if skus is None:
        return None
    return {s["skuId"] for s in skus if s.get("skuId") and "sharepoint" in capabilities.plans_of(s)}


@source(
    "onedrive-people",
    "Everybody's OneDrive",
    "Each person's OneDrive with their department, manager and licence, and who has none.",
    ("sharepoint_usage", "users", "user_details", "tenant_profile", "shared_files"),
    needs=(FILES, IDENTITY),
)
def onedrive_people(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = _usage(snap, report)
    if status is None:
        return
    people, licences, hidden = People(snap), _onedrive_licences(snap), bool(status.get("concealed"))
    drives = [r for r in snap.objects("sharepoint_usage", "onedrive") or [] if not r.get("deleted")]
    scan = (snap.objects("shared_files", "scan_status") or [{}])[0]
    sent: Counter | None = None
    if scan.get("available"):
        items = shared_items(snap, now) or []
        sent = Counter(str(i.get("owner") or "").lower() for i in items if i.get("personal") and outside(i))
        if not scan_coverage(snap, scan).whole:
            report.notes.append("Some OneDrives couldn't be read, so more may be shared from them.")
    sizes = Counter(r["storageAllocated"] for r in drives if r.get("storageAllocated"))
    usual = sizes.most_common(1)[0][0] if sizes else None
    table = Section(
        "Everybody's OneDrive",
        [
            "Person",
            "Account",
            "Department",
            "Manager",
            "OneDrive",
            "Licence for it",
            "Storage used",
            "Limit",
            "Limit differs",
            "Last used",
            "Items shared outside",
        ],
        intro="Everyone with a OneDrive, or a licence that comes with one. A OneDrive is made the first time somebody "
        "opens it." + (f" Most here have {size(usual)}." if usual else ""),
        empty="Nobody has a OneDrive, or a licence for one.",
        needs=("sharepoint_usage", "users", "tenant_profile"),
        about=("Person",),
        compare=False,
    )

    def licensed(user: dict | None) -> bool | None:
        if user is None or licences is None or not isinstance(user.get("skuIds"), list):
            return None if user is not None or not people.read else False
        return bool(licences & set(user["skuIds"]))

    by_owner = {}
    if hidden:
        drives = []  # a code in place of each owner's name: nobody's can be told
    for r in drives:
        user = people.find(r.get("ownerPrincipalName"))
        by_owner[user["_id"] if user else r["_id"]] = (user, r)
    for u in people.users:
        if u["_id"] not in by_owner and not outsiders.from_outside(u) and licensed(u):
            by_owner[u["_id"]] = (u, None)
    teams: dict[str, list[dict]] = defaultdict(list)
    recent = (snap.read_at("sharepoint_usage", now) - timedelta(days=30)).date()
    for user, r in sorted(by_owner.values(), key=lambda p: -((p[1] or {}).get("storageUsed") or 0)):
        address = (user or {}).get("userPrincipalName") or (owner_label(r) if r else "?")
        account = people.account(user) if user else people.status(r.get("ownerPrincipalName"))
        keys = {str(a).lower() for a in (address, (user or {}).get("mail"), (r or {}).get("ownerPrincipalName")) if a}
        out = None if sent is None else sum(sent[k] for k in keys)
        limit = (r or {}).get("storageAllocated")
        table.add(
            [
                address,
                account,
                people.department(user),
                people.manager(user),
                NOT_KNOWN if hidden else yes_no(r is not None),
                yes_no(licensed(user)),
                known(r.get("storageUsed"), size) if r else "",
                known(limit, size) if r else "",
                ("Yes" if limit != usual else "No") if limit and usual else NOT_KNOWN if r else "",
                (_date(r.get("lastActivityDate")) or "None recorded") if r else "",
                known(out) if r else "",
            ],
            "medium" if out and account in (BLOCKED, DELETED) else None,
        )
        if user is not None and account == WORKING and licensed(user):
            last = parse_day((r or {}).get("lastActivityDate"))
            teams[people.department(user) or NOT_SET].append(
                {
                    "has": r is not None,
                    "recent": bool(last and last >= recent),
                    "used": r.get("storageUsed") if r else 0,
                }
            )
    by_team = Section(
        "OneDrive by department",
        ["Department", "People", "Have a OneDrive", "Used it in 30 days", "Share who used it", "Storage used"],
        intro="People who can sign in and whose licence comes with a OneDrive.",
        empty="Nobody who can sign in has a licence for OneDrive."
        if licences is not None and people.read
        else "Not known: licences or accounts haven't been collected yet.",
        needs=("sharepoint_usage", "users", "tenant_profile"),
        about=("Department",),
        compare=False,
    )
    for team, held in sorted(teams.items(), key=lambda kv: (-len(kv[1]), kv[0].lower())):
        have, use = sum(p["has"] for p in held), sum(p["recent"] for p in held)
        by_team.add(
            [
                team,
                len(held),
                NOT_KNOWN if hidden else have,
                NOT_KNOWN if hidden else use,
                NOT_KNOWN if hidden else f"{100 * use / len(held):.0f}%",
                NOT_KNOWN if hidden else known_total(held, "used", size)[0],
            ]
        )
    tail(report, table, by_team, people=people)


# -- Who shares, and where -------------------------------------------------------------------------


@source(
    "sharing-people",
    "What each person has shared",
    "How much each person has shared, inside and outside, and whether they can still sign in.",
    ("shared_files", "users", "user_details"),
    needs=(FILES, IDENTITY),
)
def sharing_people(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    items = shared(snap, now, report)
    if items is None:
        return
    people = People(snap)
    by: dict[str, list[dict]] = defaultdict(list)
    for i in items:
        who = i.get("sharedBy") or (i.get("owner") if i.get("personal") else None)
        by[who.lower() if isinstance(who, str) and who else ""].append(i)
    columns = ["Shared outside", "With anyone links", "People outside can edit", "Everything shared"]

    def counts(held: list[dict]) -> list[int]:
        return [
            sum(map(outside, held)),
            sum(i.get("exposure") == "anyone" for i in held),
            sum(outside_edit(i, now) for i in held),
            len(held),
        ]

    table = Section(
        "What each person has shared",
        ["Person", "Account", "Department", "Manager", *columns, "Last shared"],
        intro="Files and folders, by who shared them. One in a OneDrive with nobody's name on it counts as its owner's."
        + (" Not known: Microsoft didn't say who shared it." if "" in by else ""),
        empty="Nothing is shared.",
        needs=("shared_files", "users"),
        about=("Person",),
        compare=False,
    )
    teams: dict[str, tuple[set[str], list[dict]]] = {}
    for who, held in sorted(by.items(), key=lambda kv: (-sum(map(outside, kv[1])), kv[0])):
        user, account = people.find(who), people.status(who)
        n = counts(held)
        last = max((i["sharedAt"] for i in held if i.get("sharedAt")), default=None)
        table.add(
            [
                who or NOT_KNOWN,
                account,
                people.department(user),
                people.manager(user),
                *n,
                _date(last) or NOT_KNOWN,
            ],
            "medium" if n[0] and account in (BLOCKED, DELETED) else None,
        )
        team = teams.setdefault(NOT_KNOWN if user is None else people.department(user) or NOT_SET, (set(), []))
        if n[0]:
            team[0].add(who)
        team[1].extend(held)
    by_team = Section(
        "Sharing by department",
        ["Department", "People who share outside", *columns],
        intro="By the department of whoever shared it. Not known: their account is gone, or Microsoft didn't say who "
        "it was.",
        empty="Nothing is shared.",
        needs=("shared_files", "users", "user_details"),
        about=("Department",),
        compare=False,
    )
    for team, (sharers, held) in sorted(teams.items(), key=lambda kv: (-sum(map(outside, kv[1][1])), kv[0].lower())):
        by_team.add([team, len(sharers), *counts(held)])
    tail(report, table, by_team, people=people)


@source(
    "blocked-file-access",
    "Files shared with blocked accounts",
    "Shared files that people whose sign-in is blocked could open again if it came back.",
    ("shared_files", "users"),
    needs=(FILES, IDENTITY),
)
def blocked_file_access(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    items = shared(snap, now, report)
    if items is None:
        return
    people = People(snap)
    table = Section(
        "Files shared with blocked accounts",
        ["Person", "File or folder", "Location", "Can", "How", "Shared by"],
        intro="They can't open these while the account is blocked. They could again the day it's unblocked.",
        empty="No file is shared with a blocked account by name.",
        needs=("shared_files", "users"),
        about=("Person", "File or folder", "Location"),
        compare=False,
    )
    for i in items:
        seen = set()
        for g in grants(i):
            if g.get("kind") not in ("person", "guest") or expired(g, now) or people.status(g["who"]) != BLOCKED:
                continue
            if (key := (g["who"].lower(), g.get("how"), g.get("can"))) not in seen:
                seen.add(key)
                by = i.get("sharedBy") or ""
                table.add([g["who"], _item_cell(i), _location(i), g.get("can") or "", g.get("how") or "", by], "low")
    tail(report, table)


@source(
    "sharing-places",
    "Where sharing happens",
    "How much is shared from each library, and which sites allow outside sharing without using it.",
    ("shared_files", "sharepoint_usage", "site_access", "sharepoint_storage"),
    needs=(FILES,),
)
def sharing_places(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    items = shared(snap, now, report)
    if items is None:
        return
    items = [i for i in items if not i.get("personal")]
    libraries: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for i in items:
        libraries[url_key(i.get("siteUrl")), i.get("library") or "?"].append(i)
    table = Section(
        "Sharing by library",
        ["Library", "Site", "Shared outside", "With anyone links", "People outside", "People outside can edit"],
        intro="Files and folders shared from each site's libraries. OneDrives aren't here.",
        empty="No file on a site is shared.",
        needs=("shared_files",),
        about=("Library", "Site"),
        compare=False,
    )
    for (_, library), held in sorted(
        libraries.items(), key=lambda kv: (-sum(map(outside, kv[1])), kv[1][0].get("site") or "", kv[0][1])
    ):
        site = held[0].get("site") or held[0].get("siteUrl") or "?"
        table.add(
            [
                library,
                Link(site, held[0]["siteUrl"]) if held[0].get("siteUrl") else site,
                sum(map(outside, held)),
                sum(i.get("exposure") == "anyone" for i in held),
                len({p.lower() for i in held for p in i.get("externalPeople") or []}),
                sum(outside_edit(i, now) for i in held),
            ]
        )
    tail(report, table, _allowed(snap, items))


def _allowed(snap: TenantSnapshot, items: list[dict]) -> Section:
    """The sites that let people share outside, and whether anybody does."""
    table = Section(
        "Sites that allow outside sharing",
        ["Site", "In use", "Anyone links", "Guest links", "Guests", "Items shared outside", "Last used"],
        intro="In use: somebody outside has a link, a file or a place on the site now.",
        empty="No site allows outside sharing.",
        needs=("sharepoint_usage", "site_access"),
        about=("Site",),
        compare=False,
    )
    called = site_names(snap)
    sent = Counter(url_key(i.get("siteUrl")) for i in items if outside(i))
    guests = {url_key(s.get("url")): s.get("guestCount") for s in snap.objects("site_access", "site") or []}
    for r in sorted(usage_sites(snap) or [], key=lambda r: url_key(r.get("url"))):
        if r.get("deleted") or site_type(r) == "System" or not r.get("externalSharing"):
            continue
        key = url_key(r.get("url"))
        counts = [r.get("anyoneLinks"), r.get("guestLinks"), guests.get(key), sent[key] if key else None]
        used = True if any(counts) else None if None in counts else False
        table.add([site_cell(r, called), yes_no(used), *map(known, counts), _date(r.get("lastActivityDate")) or "None"])
    return table


@source(
    "sharing-domains",
    "Domains named in the sharing settings",
    "The domains files may or may not be shared with, and what is shared with each now.",
    ("tenant_policies", "shared_files"),
    needs=(FILES, IDENTITY),
)
def sharing_domains(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    settings = (snap.objects("tenant_policies", "sharepoint_settings") or [None])[0]
    if settings is None:
        report.unavailable = "The client's sharing settings couldn't be read, or haven't been collected yet."
        return
    items = shared(snap, now, report)
    if items is None:
        return
    mode = settings.get("sharingDomainRestrictionMode")
    held: dict[str, tuple[set[str], set[str]]] = defaultdict(lambda: (set(), set()))
    for i in items:
        for who in i.get("externalPeople") or []:
            domain = who.rpartition("@")[2].lower() if "@" in who else ""
            if domain:
                held[domain][0].add(i["_id"])
                held[domain][1].add(who.lower())
    allowed, blocked = (
        {str(d).lower().strip() for d in settings.get(key) or [] if d}
        for key in ("sharingAllowedDomainList", "sharingBlockedDomainList")
    )
    rules = {}
    if mode == "allowList":
        rules = {d: "Not on your allowed list" for d in held} | dict.fromkeys(allowed, "Allowed")
    elif mode == "blockList":
        rules = dict.fromkeys(blocked, "Blocked")
    table = Section(
        "Domains in the sharing settings",
        ["Domain", "Rule", "Items shared with it", "People"],
        intro="A rule stops new sharing. What was shared before it can stay open. People who were only sent a link "
        "show under the address it went to.",
        empty="The sharing settings don't allow or block any domain by name."
        if mode in ("none", None)
        else "The sharing settings have a list of domains, and it's empty.",
        needs=("tenant_policies", "shared_files"),
        about=("Domain", "Rule"),
        compare=False,
    )
    for domain, rule in sorted(rules.items(), key=lambda kv: (-len(held.get(kv[0], ((), ()))[0]), kv[0])):
        files, who = held.get(domain, ((), ()))
        table.add([domain, rule, len(files), len(who)], "medium" if files and rule != "Allowed" else None)
    tail(report, table)
