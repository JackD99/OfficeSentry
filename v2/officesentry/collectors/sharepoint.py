"""SharePoint and OneDrive.

Two collectors, so a missing permission only costs its own report:

* ``sharepoint_usage`` reads Microsoft's usage reports (Reports.Read.All):
  every site and OneDrive with storage, activity and how many anyone,
  company-wide and guest links it holds, plus 180 days of storage history.
* ``shared_files`` walks every document library and OneDrive (Sites.Read.All)
  and records each file or folder shared with anyone, the whole organisation
  or people outside it.

Everything here is GET only.
"""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime, timedelta

from ..devices import parse_ts
from ..graph import GraphError, PermissionMissing, unanswered
from ..item_access import OUTSIDE_PEOPLE, outside_people
from ..mailflow import is_external, tenant_domains
from ..snapshot import TenantSnapshot
from ..text import plural
from ..times import ISO
from ..values import to_int
from .base import Collector, RunContext, register
from .sharepoint_logins import classify_login
from .sharepoint_lookup import DRIVE_FIELDS, SITE_FIELDS, Lookups, plain, refused

# Microsoft's usage reports. v1.0 only returns CSV; beta returns JSON.
REPORT_PERIOD = "D30"
SITE_USAGE = f"/reports/getSharePointSiteUsageDetail(period='{REPORT_PERIOD}')"
ONEDRIVE_USAGE = f"/reports/getOneDriveUsageAccountDetail(period='{REPORT_PERIOD}')"
SITE_STORAGE = "/reports/getSharePointSiteUsageStorage(period='D180')"
ONEDRIVE_STORAGE = "/reports/getOneDriveUsageStorage(period='D180')"
JSON = {"$format": "application/json"}

ZERO_GUID = "00000000-0000-0000-0000-000000000000"
# When "Display concealed user, group, and site names" is on, Microsoft replaces
# names with a 32-character hex hash and blanks URLs and site IDs.
HASHED = re.compile(r"^[0-9A-F]{32}$")


def concealed(row: dict) -> bool:
    return not row.get("siteUrl") and bool(HASHED.match(row.get("ownerDisplayName") or ""))


def site_row(r: dict) -> dict:
    return {
        "url": r.get("siteUrl"),
        "siteId": None if r.get("siteId") in (None, "", ZERO_GUID) else r["siteId"],
        "owner": r.get("ownerDisplayName"),
        "ownerPrincipalName": r.get("ownerPrincipalName"),
        "template": r.get("rootWebTemplate"),
        "deleted": bool(r.get("isDeleted")),
        "lastActivityDate": r.get("lastActivityDate"),
        "files": to_int(r.get("fileCount")),
        "activeFiles": to_int(r.get("activeFileCount")),
        "pageViews": to_int(r.get("pageViewCount")),
        "storageUsed": to_int(r.get("storageUsedInBytes")),
        "storageAllocated": to_int(r.get("storageAllocatedInBytes")),
        "externalSharing": None if r.get("externalSharing") is None else bool(r["externalSharing"]),
        "anyoneLinks": to_int(r.get("anonymousLinkCount")),
        "companyLinks": to_int(r.get("companyLinkCount")),
        "guestLinks": to_int(r.get("secureLinkForGuestCount")),
        "memberLinks": to_int(r.get("secureLinkForMemberCount")),
        "sensitivityLabel": r.get("siteSensitivityLabelId") or None,
        "unmanagedDevicePolicy": r.get("unmanagedDevicePolicy"),
        "concealed": concealed(r),
        "reportDate": r.get("reportRefreshDate"),
    }


def onedrive_row(r: dict) -> dict:
    return {
        "url": r.get("siteUrl"),
        "owner": r.get("ownerDisplayName"),
        "ownerPrincipalName": (r.get("ownerPrincipalName") or "").lower() or None,
        "deleted": bool(r.get("isDeleted")),
        "lastActivityDate": r.get("lastActivityDate"),
        "files": to_int(r.get("fileCount")),
        "activeFiles": to_int(r.get("activeFileCount")),
        "storageUsed": to_int(r.get("storageUsedInBytes")),
        "storageAllocated": to_int(r.get("storageAllocatedInBytes")),
        "concealed": concealed(r),
        "reportDate": r.get("reportRefreshDate"),
    }


def _key(row: dict, fallback: str) -> str:
    """Stable object ID: the URL, else the site ID. Concealed rows have neither."""
    return (row.get("url") or row.get("siteId") or fallback).lower()


def _series(rows: list[dict]) -> list[list]:
    """Daily storage from Microsoft's D180 report, oldest first."""
    points = {
        r["reportDate"]: to_int(r.get("storageUsedInBytes"))
        for r in rows
        if r.get("reportDate") and r.get("siteType") in (None, "All")
    }
    return [[d, points[d]] for d in sorted(points)]


@register
class SharePointUsage(Collector):
    key = "sharepoint_usage"
    title = "SharePoint and OneDrive usage"
    description = (
        "Every site and OneDrive with storage, activity and sharing link counts, from Microsoft's usage reports."
    )
    permissions = ("Reports.Read.All",)
    needs = ("sharepoint",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("sharepoint") is False:
            ctx.log("Tenant has no SharePoint licence; nothing to collect")
            ctx.objects("usage_status", [("status", {"available": False, "concealed": False})])
            return
        sites = ctx.paged(ctx.graph.get_all(SITE_USAGE, JSON, version="beta"))
        drives = ctx.paged(ctx.graph.get_all(ONEDRIVE_USAGE, JSON, version="beta"))
        site_rows = [site_row(r) for r in sites]
        drive_rows = [onedrive_row(r) for r in drives]
        ctx.objects("site", [(_key(r, f"hidden-site-{i}"), r) for i, r in enumerate(site_rows)])
        ctx.objects("onedrive", [(_key(r, f"hidden-onedrive-{i}"), r) for i, r in enumerate(drive_rows)])

        history = {}
        for name, path in (("sharepoint", SITE_STORAGE), ("onedrive", ONEDRIVE_STORAGE)):
            try:
                history[name] = _series(ctx.graph.get_all(path, JSON, version="beta").items)
            except GraphError as exc:
                ctx.warn(f"Storage history unavailable ({name}): {exc.message}")
        ctx.objects("storage_history", [(k, {"points": v}) for k, v in history.items()])

        hidden = any(r["concealed"] for r in site_rows + drive_rows)
        ctx.objects(
            "usage_status",
            [
                (
                    "status",
                    {
                        "available": True,
                        "concealed": hidden,
                        "reportDate": next((r["reportDate"] for r in site_rows + drive_rows if r["reportDate"]), None),
                    },
                )
            ],
        )
        if hidden:
            ctx.log("Microsoft is concealing names in usage reports; sites and OneDrives show as codes", "warning")

        live = [r for r in site_rows if not r["deleted"]]
        ctx.metric("sharepoint.sites", len(live))
        ctx.metric("sharepoint.storage_bytes", sum(r["storageUsed"] for r in live))
        ctx.metric("sharepoint.files", sum(r["files"] for r in live))
        ctx.metric("sharepoint.links.anyone", sum(r["anyoneLinks"] for r in live))
        ctx.metric("sharepoint.links.company", sum(r["companyLinks"] for r in live))
        ctx.metric("sharepoint.links.guest", sum(r["guestLinks"] for r in live))
        live_drives = [r for r in drive_rows if not r["deleted"]]
        ctx.metric("onedrive.accounts", len(live_drives))
        ctx.metric("onedrive.storage_bytes", sum(r["storageUsed"] for r in live_drives))


# -- Shared files ------------------------------------------------------------------

ITEM_FIELDS = "id,name,webUrl,parentReference,shared,file,folder,size,lastModifiedDateTime,deleted,root"
# What describe_permissions reads. Asking for everything returns grantedTo and grantedToIdentities too,
# which Microsoft retired in 2023 (it sends Deprecation and Sunset headers); the V2 fields replace them.
PERMISSION_FIELDS = (
    "id,roles,link,grantedToV2,grantedToIdentitiesV2,inheritedFrom,expirationDateTime,hasPassword,invitation"
)
MAX_DRIVES = 3000
MAX_PAGES_PER_DRIVE = 250  # 250 pages of up to 200 items: 50,000 items per library
MAX_PERMISSION_LOOKUPS = 5000  # shared items whose permissions are read per run
# One run's share of the night, so a huge client can't hold a collector thread until morning: this many
# delta pages across every library (about a million items), or this long, whichever comes first. The
# libraries left over keep their last results and are scanned first the next night.
MAX_PAGES = 6000
TIME_BUDGET = timedelta(hours=2)
# After a library's first full walk, each night asks Microsoft only for what changed since (its delta link,
# kept as a ``drive_cursor`` object) and re-reads the permissions of changed items only; the rest keep last
# night's answer. Every library is walked whole again after this long, so nothing drifts for good.
FULL_SCAN_DAYS = 30
# How items are read, kept on each library's cursor: a library last read another way is walked whole again. 2 (2.10)
# leaves out what only inherits its permissions, and reads what has its own inside a shared folder.
SCAN_VERSION = 2
# Asked of the change feed: say an item is shared only when it has permissions of its own (or is the library's
# top), instead of on everything inside a shared site or folder too. An empty ``shared`` means its own, no links.
HIERARCHY = {"Prefer": "hierarchicalsharing"}
# If this many items in a row inside shared folders turn out only to inherit, the library doesn't do as asked, and
# the rest inside shared folders aren't looked up one by one.
NESTED_TRIES = 50
MAX_STORED_ITEMS = 20000  # shared files and folders kept per tenant; the ones shared furthest come first
clock = time.monotonic
SCOPES = {
    "anonymous": "Anyone",
    "organization": "Organisation",
    "users": "Specific people",
    "existingAccess": "People with access",
}
ROLE_WORDS = {"read": "View", "write": "Edit", "owner": "Full control"}
LINK_WORDS = {
    "view": "View",
    "edit": "Edit",
    "review": "Review",
    "embed": "Embed",
    "blocksDownload": "View, no download",
    "createOnly": "Upload only",
    "addressBar": "View",
}


def _identity_email(identity: dict | None) -> str | None:
    """Best address for a grantedToV2 / grantedToIdentitiesV2 entry."""
    for part in ("user", "siteUser", "group", "siteGroup"):
        who = (identity or {}).get(part) or {}
        email = who.get("email") or who.get("loginName", "").split("|")[-1]
        if email and "@" in email:
            return email.lower()
        if who.get("displayName"):
            return who["displayName"]
    return None


def _is_guest(identity: dict | None) -> bool:
    for part in ("user", "siteUser"):
        login = ((identity or {}).get(part) or {}).get("loginName") or ""
        if "#ext#" in login.lower() or "urn:spo:guest" in login.lower():
            return True
    return False


def _everyone(identity: dict) -> str | None:
    """Whether a grant is to everyone at once: "all" with guests, "members" without, or None. Told by the login
    SharePoint gives those two, because their names follow the site's language."""
    for part in ("user", "siteUser"):
        who = identity.get(part)
        kind, _ = classify_login(who.get("loginName") if isinstance(who, dict) else None)
        if kind in ("everyone", "everyone_but_guests"):
            return "all" if kind == "everyone" else "members"
    return None


def _is_group(identity: dict | None) -> bool:
    return any((identity or {}).get(part) for part in ("group", "siteGroup"))


def _can(roles: list, link: dict | None) -> str:
    if link:
        return LINK_WORDS.get(link.get("type"), link.get("type") or "View")
    if "owner" in roles:
        return ROLE_WORDS["owner"]
    return ROLE_WORDS["write"] if "write" in roles else ROLE_WORDS["read"]


def _grant_key(p: dict) -> tuple | None:
    """What makes two permissions the same grant: the link, or who has which roles."""
    if isinstance(link := p.get("link"), dict):
        return ("link", p.get("id") or link.get("webUrl"))
    identity = p.get("grantedToV2") if isinstance(p.get("grantedToV2"), dict) else {}
    for part in ("siteUser", "siteGroup", "group", "user"):
        if isinstance(who := identity.get(part), dict):
            name = next((who[k] for k in ("loginName", "id", "email", "displayName") if who.get(k)), "")
            roles = tuple(sorted(r for r in p.get("roles") or [] if isinstance(r, str)))
            return ("grant", str(name).lower(), roles)
    return None


def _grant_keys(perms: list[dict]) -> set[tuple]:
    return {key for p in perms if (key := _grant_key(p))}


def own_permissions(perms: list[dict], above: set[tuple] | None = None) -> list[dict]:
    """The permissions an item has of its own, leaving out what it only inherits.

    Microsoft's reference says SharePoint doesn't give ``inheritedFrom``, but it does send it, empty, on what's
    inherited, so its being there at all is what counts. That's not enough: sharing a file copies its site's
    groups to it, and from then on they don't say they're inherited. So ``above`` is what the library (or the
    shared folder the item is in) grants, as ``_grant_keys``: while the item still grants all of that, the same
    grants on the item aren't its own either. An item that has lost some of them was given permissions of its
    own, so what's left all counts. Grants with no roles don't matter to that: they open nothing (Limited Access,
    left on a library because something inside it is shared). None: not known, so only Microsoft's word is used.
    """
    own = [p for p in perms if p.get("inheritedFrom") is None]
    if above and {k for k in above if k[0] == "grant" and k[2]} <= _grant_keys(perms):
        own = [p for p in own if _grant_key(p) not in above]
    return own


def describe_permissions(perms: list[dict], domains: set[str], now: datetime | None = None) -> dict:
    """Reduce an item's own (not inherited) permissions to what matters for exposure, and list each grant.

    ``grants`` is one row per way in: a person, group or guest given access directly, each person a link
    was sent to, or an anyone or organisation-wide link on its own. ``kind`` is person, guest (a guest
    account or an outside address), group, anyone or organisation; ``how`` says direct or link. A grant
    past its expiry (at ``now``) is listed, so the report can say so, but no longer counts as access.
    """
    links, people, grants = [], [], []
    for p in perms:
        if p.get("inheritedFrom") is not None:  # there but empty is inherited too (``own_permissions``)
            continue
        roles = [r for r in p.get("roles") or [] if r != "owner"] if isinstance(p.get("roles"), list) else []
        link = p.get("link") if isinstance(p.get("link"), dict) else None
        expires = p.get("expirationDateTime") or None
        ends = parse_ts(expires)
        expired = bool(now and ends and ends < now)
        if link:
            scope = link.get("scope") or "users"
            identities = [i for i in p.get("grantedToIdentitiesV2") or [] if isinstance(i, dict)]
            granted = [_identity_email(i) for i in identities]
            external = [g for g in granted if g and "@" in g and is_external(g, domains)]
            if expired:
                links_in = []  # listed as a grant below, but it opens nothing any more
            else:
                links_in = links
            links_in.append(
                {
                    "scope": scope,
                    "type": link.get("type") or "view",
                    "expires": expires,
                    "password": bool(p.get("hasPassword")),
                    "people": [g for g in granted if g],
                    "external": external,
                }
            )
            can = _can(roles, link)
            how = {"anonymous": "Anyone link", "organization": "Organisation link"}.get(scope, "Link")
            if scope in ("anonymous", "organization"):
                grants.append(
                    {
                        "who": "Anyone with the link" if scope == "anonymous" else "Everyone in the organisation",
                        "kind": "anyone" if scope == "anonymous" else "organisation",
                        "how": how,
                        "can": can,
                        "outside": scope == "anonymous",
                        "expires": expires,
                        "password": bool(p.get("hasPassword")),
                    }
                )
            for identity, who in zip(identities, granted, strict=True):
                if not who:
                    continue
                outside = _is_guest(identity) or who in external
                grants.append(
                    {
                        "who": who,
                        "kind": "group" if _is_group(identity) else ("guest" if outside else "person"),
                        "how": how,
                        "can": can,
                        "outside": outside,
                        "expires": expires,
                        "password": bool(p.get("hasPassword")),
                    }
                )
            continue
        if "owner" in (p.get("roles") or []) and not roles:
            continue
        for identity in [p.get("grantedToV2")] + (p.get("grantedToIdentitiesV2") or []):
            if not isinstance(identity, dict):
                continue
            who = _identity_email(identity)
            if not who:
                continue
            invited = ((p.get("invitation") or {}).get("email") or "").lower()
            external = (
                _is_guest(identity)
                or bool(invited and is_external(invited, domains))
                or ("@" in who and bool(domains) and is_external(who, domains))
            )
            if not expired:
                people.append({"who": invited or who, "roles": roles, "external": external})
            grants.append(
                {
                    "who": invited or who,
                    "kind": "group" if _is_group(identity) else ("guest" if external else "person"),
                    "how": "Direct",
                    "can": _can(roles, None),
                    "outside": external,
                    "expires": expires,
                    "password": False,
                }
                | ({"everyone": everyone} if (everyone := _everyone(identity)) else {})
            )
    anyone = [lk for lk in links if lk["scope"] == "anonymous"]
    org = [lk for lk in links if lk["scope"] == "organization"]
    outside = sorted({e for lk in links for e in lk["external"]} | {p["who"] for p in people if p["external"]})
    exposure = "anyone" if anyone else ("external" if outside else ("organization" if org else None))
    expiries = [g["expires"] for g in grants if g["expires"]]
    return {
        "exposure": exposure,
        "links": links,
        "people": people,
        "grants": grants,
        "externalPeople": outside,
        "internalPeople": sorted(
            {p["who"] for p in people if not p["external"]}
            | {g for lk in links for g in lk["people"] if g not in lk["external"]}
        ),
        "anyoneLinks": len(anyone),
        "orgLinks": len(org),
        "neverExpires": any(not lk["expires"] for lk in anyone),
        "expires": min(expiries) if expiries else None,
    }


def _links(item: dict) -> list[dict]:
    return [lk for lk in item.get("links") or [] if isinstance(lk, dict)]


def anyone_can_edit(item: dict) -> bool:
    """Whether an anyone link on a shared item (from ``describe_permissions``) lets whoever has it edit."""
    return any(lk.get("scope") == "anonymous" and lk.get("type") == "edit" for lk in _links(item))


def outside_can_edit(item: dict) -> bool:
    """Whether someone outside the organisation can edit the item: by an anyone edit link, an edit link sent to
    them, or access given to them directly."""
    return (
        anyone_can_edit(item)
        or any(lk.get("type") == "edit" and lk.get("external") for lk in _links(item))
        or any(
            isinstance(p, dict) and p.get("external") and "write" in (p.get("roles") or [])
            for p in item.get("people") or []
        )
    )


def org_can_edit(item: dict) -> bool:
    """Whether an organisation-wide link on the item lets everyone in the organisation edit."""
    return any(lk.get("scope") == "organization" and lk.get("type") == "edit" for lk in _links(item))


def _shared_by(item: dict) -> tuple[str | None, str | None]:
    """Who shared the item and when, from its ``shared`` facet (Microsoft fills it on the item itself)."""
    shared = item.get("shared") if isinstance(item.get("shared"), dict) else {}
    by = shared.get("sharedBy") if isinstance(shared.get("sharedBy"), dict) else {}
    return _identity_email(by), shared.get("sharedDateTime") or None


class Budget:
    """One run's allowance of delta pages and time; the scan stops at whichever runs out first."""

    def __init__(self):
        self.started = clock()
        self.pages = 0
        self.lookups = 0

    @property
    def time_spent(self) -> str | None:
        if clock() - self.started >= TIME_BUDGET.total_seconds():
            return f"the {int(TIME_BUDGET.total_seconds() // 3600)}-hour limit"
        return None

    @property
    def spent(self) -> str | None:
        """What ran out, in words, or None while there's allowance left."""
        if self.pages >= MAX_PAGES:
            return f"the limit of {plural(MAX_PAGES, 'page')} a night"
        if self.lookups >= MAX_PERMISSION_LOOKUPS:
            return f"the limit of {MAX_PERMISSION_LOOKUPS:,} sharing lookups a night"
        return self.time_spent

    def over(self) -> bool:
        return self.spent is not None

    def no_lookups(self) -> bool:
        """True once the sharing lookups a library's items still need can't be made this run: the pages a
        run may read don't stop the lookups of a library already read."""
        return self.lookups >= MAX_PERMISSION_LOOKUPS or self.time_spent is not None


def _in_turn(drives: list[dict], next_drive: str | None) -> list[dict]:
    """The libraries in a fixed order, starting from where the last run stopped (if that library is still
    there), so a run that reaches its budget leaves the rest to go first the next night."""
    drives = sorted(drives, key=lambda d: d["id"])
    for n, drive in enumerate(drives):
        if drive["id"] == next_drive:
            return drives[n:] + drives[:n]
    return drives


def _path(item: dict) -> str:
    parent = (item.get("parentReference") or {}).get("path") or ""
    parent = parent.split("root:", 1)[1] if "root:" in parent else ""
    return f"{parent}/{item.get('name')}".lstrip("/")


def _ranked(rows: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    """The items shared furthest first, so a cut keeps what matters most."""
    rank = {"anyone": 0, "external": 1, "organization": 2}
    return sorted(rows, key=lambda kv: (rank.get(kv[1].get("exposure"), 3), kv[0]))


class _DriveScan:
    """What one library's walk found: its shared items, how many unchanged ones it kept, and its cursor."""

    def __init__(self):
        self.found: list[tuple[str, dict]] = []
        self.kept = 0
        self.items = 0  # items read this run
        self.complete = True
        self.cursor: dict | None = None
        self.full = False
        self.unread = 0  # items whose sharing Microsoft didn't answer for, which keep what was read last


@register
class SharedFiles(Collector):
    key = "shared_files"
    title = "Shared files"
    description = (
        "Every file and folder in SharePoint and OneDrive shared with anyone, the whole organisation, "
        "people outside it, or given its own permissions. Needs the Sites.Read.All permission."
    )
    permissions = ("Sites.Read.All",)
    needs = ("sharepoint",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("sharepoint") is False:
            ctx.log("Tenant has no SharePoint licence; nothing to scan")
            ctx.objects("scan_status", [("status", {"available": False, "reason": "no_sharepoint"})])
            return
        catalog = Lookups(ctx, self.key, SITE_FIELDS, DRIVE_FIELDS)
        self.unread_sites: set[str] = set()  # addresses of sites Microsoft didn't answer for
        try:
            drives = self._drives(ctx, catalog)
        except PermissionMissing as exc:
            reason, why = refused(ctx, "reading files", exc)
            ctx.warn(why)
            ctx.objects("scan_status", [("status", {"available": False, "reason": reason})])
            return

        snap = TenantSnapshot(ctx.conn, ctx.tenant)
        domains = tenant_domains(snap) or set()
        previous = (snap.objects("shared_files", "scan_status") or [None])[0] or {}
        last_items: dict[str, dict] = {}
        for item in snap.objects("shared_files", "shared_item") or []:
            last_items[item["_id"]] = {k: v for k, v in item.items() if k not in ("_id", "_kind")}
        cursors = {c["_id"]: c for c in snap.objects("shared_files", "drive_cursor") or []}
        now = datetime.now(UTC)
        self.now_dt = now
        self.now = now.strftime(ISO)
        rescan_before = (now - timedelta(days=FULL_SCAN_DAYS)).strftime(ISO)
        drives = _in_turn(drives, previous.get("next_drive"))
        budget = Budget()
        scanned = kept = changed = 0
        full_scans = 0
        stored: list[tuple[str, dict]] = []
        new_cursors: list[tuple[str, dict]] = []
        skipped_drives = unread_items = 0
        unread_drives: set[str] = set()
        scanned_drives = 0
        stopped = None
        for n, drive in enumerate(drives):
            stopped = budget.spent or (f"the limit of {MAX_DRIVES:,} libraries a night" if n >= MAX_DRIVES else None)
            if stopped:
                break
            cursor = cursors.get(drive["id"])
            incremental = bool(
                cursor
                and cursor.get("deltaLink")
                and cursor.get("scan") == SCAN_VERSION
                and (cursor.get("fullScanAt") or "") > rescan_before
            )
            try:
                scan = self._scan_drive(ctx, drive, budget, domains, last_items, cursor, incremental)
            except GraphError as exc:
                skipped_drives += 1
                if unanswered(exc):
                    unread_drives.add(drive["id"])
                ctx.log(f"Skipped {drive['webUrl'] or drive['id']}: {exc.message}", "warning")
                continue
            if not scan.complete and (scanned_drives or not scan.items):
                # The budget ran out part-way through this library: it's scanned again, whole, next time.
                # (Unless it was the first and it did read something: then it keeps what was read, so one
                # library that alone takes longer than the budget can't stop the others ever being scanned.)
                stopped = budget.spent
                break
            stored.extend(scan.found)
            if scan.cursor:
                new_cursors.append((drive["id"], scan.cursor))
            scanned += scan.items
            kept += scan.kept
            changed += len(scan.found) - scan.kept
            full_scans += scan.full
            unread_items += scan.unread
            scanned_drives += 1
        left = drives[scanned_drives + skipped_drives :]
        next_drive = left[0]["id"] if left else None
        carried = outdated = 0
        if left:
            # Those libraries keep what the last scan found, so a report doesn't lose its rows for a night.
            left_ids = {d["id"] for d in left}
            for item_id, item in last_items.items():
                if item_id.split(":", 1)[0] in left_ids:
                    stored.append((item_id, item))
                    carried += 1
            for d in left:
                outdated += bool(d["id"] in cursors and cursors[d["id"]].get("scan") != SCAN_VERSION)
                if d["id"] in cursors:
                    new_cursors.append((d["id"], plain(cursors[d["id"]])))
            ctx.warn(
                f"Scanned {plural(scanned_drives, 'library')} of {len(drives)} before reaching {stopped}; "
                f"the other {len(left)} keep their last results and are scanned first next time"
            )
            ctx.truncated = True
        listed = {d["id"] for d in drives}

        def unread(drive_id: str, item: dict) -> bool:
            """Whether Microsoft didn't answer for an item's library, or for the site or person it's in."""
            if drive_id in listed:
                return drive_id in unread_drives
            return item.get("siteUrl") in self.unread_sites or (item.get("owner") or "").lower() in catalog.unread

        # No answer isn't "nothing is shared": what was read last stays until Microsoft answers again.
        for item_id, item in last_items.items():
            if unread(item_id.split(":", 1)[0], item):
                stored.append((item_id, item))
                carried += 1
        for drive_id, cursor in cursors.items():
            if drive_id in unread_drives or (drive_id not in listed and (self.unread_sites or catalog.unread)):
                new_cursors.append((drive_id, plain(cursor)))
        if no_entry := skipped_drives - len(unread_drives):
            ctx.warn(f"{plural(no_entry, 'library')} couldn't be read")
        for n, what in (
            (len(self.unread_sites), "site"),
            (len(catalog.unread), "OneDrive"),
            (len(unread_drives), "library"),
            (unread_items, "shared item"),
        ):
            if n:
                ctx.warn(f"{plural(n, what)} couldn't be read, so what was read last is kept")
        if len(stored) > MAX_STORED_ITEMS:
            ctx.warn(
                f"Found {len(stored):,} shared files and folders; keeping the {MAX_STORED_ITEMS:,} shared furthest"
            )
            ctx.truncated = True
            stored = _ranked(stored)[:MAX_STORED_ITEMS]
        catalog.save()
        ctx.objects("shared_item", stored)
        ctx.objects("drive_cursor", new_cursors)
        ctx.objects(
            "scan_status",
            [
                (
                    "status",
                    {
                        "available": True,
                        "drives": len(drives),
                        "items": scanned,
                        "lookups": budget.lookups,
                        "scanned_drives": scanned_drives,
                        "full_scans": full_scans,
                        "kept": kept,
                        "changed": changed,
                        "next_drive": next_drive,
                        "carried": carried,
                        "outdated": outdated,  # libraries still holding what an earlier version read
                        "at": self.now,
                    },
                )
            ],
        )
        if scanned_drives and full_scans < scanned_drives:
            ctx.log(
                f"Asked Microsoft for changes only in {scanned_drives - full_scans} of {scanned_drives} libraries: "
                f"{plural(changed, 'shared item')} changed, {kept:,} unchanged"
            )
        rows = [r for _, r in stored]
        ctx.metric("sharing.items_scanned", scanned)
        ctx.metric("sharing.anyone_items", sum(r["exposure"] == "anyone" for r in rows))
        ctx.metric("sharing.external_items", sum(bool(r["externalPeople"]) for r in rows))
        ctx.metric("sharing.org_items", sum(r["orgLinks"] > 0 for r in rows))
        ctx.metric("sharing.unique_items", len(rows))
        ctx.metric(OUTSIDE_PEOPLE, len(outside_people(rows, self.now_dt)))

    def _scan_drive(
        self,
        ctx: RunContext,
        drive: dict,
        budget: Budget,
        domains: set[str],
        last_items: dict,
        cursor: dict | None,
        incremental: bool,
    ) -> _DriveScan:
        """Walk one library: whole, or (``incremental``) only what changed since its delta link."""
        scan = _DriveScan()
        prefix = drive["id"] + ":"
        mine = {k: v for k, v in last_items.items() if k.startswith(prefix)}
        pages = min(MAX_PAGES_PER_DRIVE, MAX_PAGES - budget.pages)
        result = None
        # What's found on a library's first read was shared some time before, not when it was seen: only what
        # turns up after that is dated by when it was first seen.
        read_before = bool(cursor and cursor.get("scan") == SCAN_VERSION)
        first_read = (
            None if read_before else min((v["firstSeen"] for v in mine.values() if v.get("firstSeen")), default="")
        )

        def first_seen(key: str) -> str | None:
            if key in mine:
                seen = mine[key].get("firstSeen")
                return None if seen == first_read else seen  # an earlier version dated the first read's too
            return self.now if read_before else None

        if incremental:
            try:
                result = ctx.graph.get_all(cursor["deltaLink"], headers=HIERARCHY, max_pages=pages, stop=budget.over)
            except GraphError as exc:
                if exc.status != 410:  # 410 Gone: the token expired, so walk the library whole again
                    raise
                ctx.log(f"Change tracking for {drive['webUrl'] or drive['id']} expired; scanning it whole")
                incremental = False
        if not incremental:
            scan.full = True
            result = ctx.graph.get_all(
                f"/drives/{drive['id']}/root/delta",
                {"$select": ITEM_FIELDS},
                headers=HIERARCHY,
                max_pages=pages,
                stop=budget.over,
            )
        budget.pages += result.pages
        if result.truncated:
            scan.complete = False
            if not budget.spent:
                ctx.warn(f"Stopped scanning {drive['webUrl']} after {MAX_PAGES_PER_DRIVE} pages")
        items = [i for i in result.items if "deleted" not in i and "root" not in i]
        scan.items = len(items)
        gone = {prefix + i["id"] for i in result.items if "deleted" in i}
        by_id = {i["id"]: i for i in items}
        # Listed twice: the last one counts. One listed before is read again even if it doesn't say it's shared any
        # more, because the feed only promises to say so when the sharing itself changed.
        candidates = {i["id"]: i for i in items if i.get("shared") is not None or prefix + i["id"] in mine}
        shared_ids = set(candidates)
        if not scan.full:
            # Unchanged items keep last night's answer.
            unchanged = {k: v for k, v in mine.items() if k not in gone and k[len(prefix) :] not in by_id}
            shared_ids |= {k[len(prefix) :] for k in unchanged}
            scan.found.extend(unchanged.items())
            scan.kept = len(unchanged)

        def parents(item: dict) -> list[str]:
            """The folders an item is in, nearest first, as far as this read listed them."""
            out: list[str] = []
            while item is not None and (up := (item.get("parentReference") or {}).get("id")) and up not in out:
                out.append(up)
                item = by_id.get(up)
            return out

        library = self._library_grants(ctx, drive, budget) if candidates else None
        granted: dict[str, set[tuple]] = {}  # what each item read so far grants
        only_inherit = 0  # items in a row, inside shared folders, with nothing of their own
        # Folders before what's in them, so what a file inherits from its folder is known.
        for _, item in sorted(((len(parents(i)), i) for i in candidates.values()), key=lambda pair: pair[0]):
            above = parents(item)
            nested = any(p in shared_ids for p in above)
            if nested and only_inherit >= NESTED_TRIES:
                continue
            if budget.no_lookups():
                scan.complete = False
                break
            budget.lookups += 1
            try:
                perms = ctx.graph.get_all(
                    f"/drives/{drive['id']}/items/{item['id']}/permissions", {"$select": PERMISSION_FIELDS}
                ).items
            except GraphError as exc:
                ctx.log(f"Couldn't read sharing for {item.get('webUrl')}: {exc.message}", "warning")
                if unanswered(exc):
                    scan.unread += 1
                    if (key := prefix + item["id"]) in mine:
                        scan.found.append((key, mine[key]))
                continue
            granted[item["id"]] = _grant_keys(perms)
            inherited = next((granted[p] for p in above if p in granted), library)
            info = describe_permissions(own_permissions(perms, inherited), domains, self.now_dt)
            if not info["grants"]:
                only_inherit += nested
                if only_inherit == NESTED_TRIES:
                    ctx.log(
                        f"Skipped the rest inside shared folders of {drive['webUrl'] or drive['id']}: they only inherit"
                    )
                continue
            only_inherit = 0
            key = prefix + item["id"]
            by, at = _shared_by(item)
            scan.found.append(
                (
                    key,
                    {
                        "name": item.get("name"),
                        "path": _path(item),
                        "webUrl": item.get("webUrl"),
                        "folder": "folder" in item,
                        "size": item.get("size"),
                        "lastModified": item.get("lastModifiedDateTime"),
                        "site": drive["site"],
                        "siteUrl": drive["siteUrl"],
                        "library": drive["name"],
                        "personal": drive["personal"],
                        "owner": drive["owner"],
                        "sharedBy": by,
                        "sharedAt": at,
                        "firstSeen": first_seen(key),
                        **info,
                    },
                )
            )
        if scan.unread:
            scan.cursor = plain(cursor) if cursor else None  # the next read lists those items again
        elif scan.complete and result.delta_link:
            scan.cursor = {
                "deltaLink": result.delta_link,
                "fullScanAt": self.now if scan.full else (cursor or {}).get("fullScanAt") or self.now,
                "checkedAt": self.now,
                "scan": SCAN_VERSION,
            }
        return scan

    @staticmethod
    def _library_grants(ctx: RunContext, drive: dict, budget: Budget) -> set[tuple] | None:
        """What a library itself grants, which everything in it inherits; None when that can't be read."""
        if budget.no_lookups():
            return None
        budget.lookups += 1
        try:
            perms = ctx.graph.get_all(f"/drives/{drive['id']}/root/permissions", {"$select": PERMISSION_FIELDS}).items
        except GraphError as exc:
            ctx.log(f"Couldn't read who {drive['webUrl'] or drive['id']} is shared with: {exc.message}", "warning")
            return None
        return _grant_keys(perms)

    def _drives(self, ctx: RunContext, catalog: Lookups) -> list[dict]:
        """Every document library and OneDrive, de-duplicated by drive ID."""
        drives: dict[str, dict] = {}
        owners: set[str] = set()  # IDs and addresses of people whose OneDrive a site listing already gave
        sites = catalog.sites()
        for site in sites:
            personal = bool(site.get("isPersonalSite")) or "/personal/" in (site.get("webUrl") or "")
            try:
                found = ctx.graph.get_all(
                    f"/sites/{site['id']}/drives", {"$select": "id,name,webUrl,driveType,owner"}
                ).items
            except GraphError as exc:  # a locked or broken site shouldn't stop the scan
                ctx.log(f"Couldn't list libraries of {site.get('webUrl')}: {exc.message}", "warning")
                if unanswered(exc):
                    self.unread_sites.add(site.get("webUrl"))
                continue
            for d in found:
                owner = (d.get("owner") or {}).get("user") or {}
                if personal or d.get("driveType") == "business":
                    owners.update(x.lower() for x in (owner.get("id"), owner.get("email")) if x)
                drives[d["id"]] = {
                    "id": d["id"],
                    "name": d.get("name"),
                    "webUrl": d.get("webUrl"),
                    "site": site.get("displayName") or site.get("webUrl"),
                    "siteUrl": site.get("webUrl"),
                    "personal": personal or d.get("driveType") == "business",
                    "owner": owner.get("email") or owner.get("displayName"),
                }
        # Site listings don't always include OneDrives, so ask for each licensed
        # person's OneDrive too. A 404 means they never opened it. People whose
        # OneDrive the listing already gave are skipped: asking again returns the
        # same drive, which the listing's entry would win over anyway.
        for user in TenantSnapshot(ctx.conn, ctx.tenant).objects("users", "user") or []:
            if user.get("userType") != "Member" or not user.get("licensed"):
                continue
            if owners & {(x or "").lower() for x in (user.get("_id"), user.get("userPrincipalName"), user.get("mail"))}:
                continue
            d = catalog.onedrive(user)
            if d is None:
                continue
            drives.setdefault(
                d["id"],
                {
                    "id": d["id"],
                    "name": d.get("name"),
                    "webUrl": d.get("webUrl"),
                    "site": f"OneDrive of {user.get('userPrincipalName')}",
                    "siteUrl": d.get("webUrl"),
                    "personal": True,
                    "owner": user.get("userPrincipalName"),
                },
            )
        return list(drives.values())
