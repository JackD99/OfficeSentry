"""Who is in each SharePoint site's groups, and which lists and subsites have permissions of their own.

Graph can't say who is in a SharePoint group, or which lists and subsites stopped following their site's
permissions. This collector reads those from each site's own REST API (``sharepoint_api.py``), signing in as
the app with its certificate. It needs the application permission Sites.Read.All on the "Office 365 SharePoint
Online" resource, which comes with the bundled consent batch; until the client approves it the collector
stores that it's waiting, without making the run partial, and the report says so.

For every team site (OneDrives are the File and folder permissions report's): its SharePoint groups and their
members, which of them are the site's owners, members and visitors groups, how many older versions each library
keeps, the lists and libraries that don't inherit the site's permissions, and the subsites that don't. Everything
here is GET only.

SharePoint refuses this app the list of a site's subsites (``/web/webs``), so Graph lists them (``/sites/{id}/sites``,
which Graph's own Sites.Read.All allows). Graph doesn't say which have permissions of their own: each is asked.

What it never asks for is ``/roleassignments``, on a site, list or subsite: who holds which permission level.
SharePoint only answers that for someone with its Enumerate Permissions right, which comes with Full Control,
so it refuses an app with Sites.Read.All everywhere. The report says what that leaves out. A group can also
hide its members from anyone outside it; its ``members`` is then None, never an empty list, so nothing reads
a hidden owners group as a site without an owner.
"""

from __future__ import annotations

import time
from datetime import timedelta

from ..entra import SHAREPOINT_APP_ID, label
from ..graph import GraphError, PermissionMissing
from ..sharepoint_api import SharePointAccessDenied, SharePointError, beside, host_of
from ..text import plural
from .base import Collector, RunContext, register
from .connection import granted
from .sharepoint_logins import classify_login, guest_address
from .sharepoint_lookup import DRIVE_FIELDS, SITE_FIELDS, Lookups, is_system_site

WEB_PARAMS = {
    "$select": "Id,Title,Url,HasUniqueRoleAssignments,AssociatedOwnerGroup/Id,AssociatedMemberGroup/Id,"
    "AssociatedVisitorGroup/Id",
    "$expand": "AssociatedOwnerGroup,AssociatedMemberGroup,AssociatedVisitorGroup",
}
GROUP_PARAMS = {
    "$select": "Id,Title,LoginName,OwnerTitle,OnlyAllowMembersViewMembership,Users/Id,Users/Title,"
    "Users/LoginName,Users/Email,Users/PrincipalType",
    "$expand": "Users",
}
# Asked instead when one group that hides its members makes SharePoint refuse the call above.
GROUP_LIST_PARAMS = {"$select": "Id,Title,LoginName,OwnerTitle,OnlyAllowMembersViewMembership"}
USER_PARAMS = {"$select": "Id,Title,LoginName,Email,PrincipalType"}
LIST_PARAMS = {
    "$select": "Id,Title,BaseType,Hidden,IsSystemList,HasUniqueRoleAssignments,ItemCount,EnableVersioning,"
    "MajorVersionLimit,EnableMinorVersions,MajorWithMinorVersionsLimit,RootFolder/ServerRelativeUrl",
    "$expand": "RootFolder",
    "$filter": "Hidden eq false",
    "$top": "5000",
}
SUBSITE_PARAMS = {"$select": "HasUniqueRoleAssignments"}
SUBSITE_LIST_PARAMS = {"$select": "id,name,displayName,webUrl"}

SITES_READ = label(SHAREPOINT_APP_ID, "Sites.Read.All")  # as the connection check names it
MAX_SITES = 3000
MAX_REQUESTS = 12_000  # per run, across every site
LISTS_KEPT = 500  # lists with their own permissions, per site
SUBSITES_KEPT = 100
SUBSITES_ASKED = 500  # per site, however deep they go
MEMBERS_KEPT = 200
GROUPS_KEPT = 100
TIME_BUDGET = timedelta(hours=1)
clock = time.monotonic

ROLE_ORDER = {"owners": 0, "members": 1, "visitors": 2}


def principal(member: dict) -> dict | None:
    """A SharePoint group's member, as ``{name, kind, id, outside}``.

    Kinds: ``person``, ``guest``, ``group_members`` and ``group_owners`` (a Microsoft 365 group, by id),
    ``security_group`` (id), ``everyone`` and ``everyone_but_guests``. System accounts give None.
    """
    if not isinstance(member, dict):
        return None
    title = member.get("Title") if isinstance(member.get("Title"), str) else None
    kind, value = classify_login(member.get("LoginName"))
    if kind in ("system", "unknown"):
        return None
    if kind == "guest":
        address = guest_address(value, member.get("Email"))
        return {"name": title or address, "kind": "guest", "id": address, "outside": True}
    if kind == "person":
        address = (member.get("Email") or value or "").lower()
        return {"name": title or address, "kind": "person", "id": value, "outside": False}
    if kind == "everyone":
        return {"name": "Everyone", "kind": "everyone", "id": value, "outside": True}
    if kind == "everyone_but_guests":
        return {"name": "Everyone except external users", "kind": kind, "id": value, "outside": False}
    return {"name": title or value, "kind": kind, "id": value, "outside": False}


def _library(url: str, x: dict) -> dict:
    """A library, and how many older versions of each file it keeps. Not how many files are in it: that changes every
    night, and the whole site would be stored again for it."""
    return {
        "id": x.get("Id"),
        "title": x.get("Title") or "?",
        "url": _absolute(url, (x.get("RootFolder") or {}).get("ServerRelativeUrl")),
        "versioning": x.get("EnableVersioning"),
        "majorLimit": x.get("MajorVersionLimit"),
        "minorVersions": x.get("EnableMinorVersions"),
        "minorLimit": x.get("MajorWithMinorVersionsLimit"),
    }


class _Budget:
    def __init__(self):
        self.started = clock()
        self.requests = 0

    @property
    def spent(self) -> str | None:
        if self.requests >= MAX_REQUESTS:
            return f"the limit of {MAX_REQUESTS:,} requests a night"
        if clock() - self.started >= TIME_BUDGET.total_seconds():
            return f"the {int(TIME_BUDGET.total_seconds() // 60)}-minute limit"
        return None


class _NotApproved(Exception):
    """SharePoint refused the app before any site was read: the client hasn't approved the permission yet."""


@register
class SitePermissions(Collector):
    key = "site_permissions"
    title = "Site permissions"
    description = (
        "Each SharePoint site's groups and their members, and the lists, libraries and subsites with "
        "permissions of their own. Needs Sites.Read.All on SharePoint (not Graph)."
    )
    permissions = (label(SHAREPOINT_APP_ID, "Sites.Read.All"),)
    needs = ("sharepoint",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("sharepoint") is False:
            ctx.log("Tenant has no SharePoint licence; nothing to read")
            ctx.objects("permissions_status", [("status", {"available": False, "reason": "no_sharepoint"})])
            return
        catalog = Lookups(ctx, self.key, SITE_FIELDS, DRIVE_FIELDS)
        try:
            sites = catalog.sites()
        except PermissionMissing as exc:  # Graph's Sites.Read.All: Site access says the same
            ctx.warn(
                "Reading site permissions needs the Sites.Read.All permission. Re-send the consent link from the "
                f"client page to add it. ({exc.message})"
            )
            ctx.objects("permissions_status", [("status", {"available": False, "reason": "permission"})])
            return
        team_sites = sorted(
            (
                s
                for s in sites
                if isinstance(s, dict)
                and not s.get("isPersonalSite")
                and isinstance(s.get("webUrl"), str)
                and ctx.graph.cloud.is_sharepoint(host_of(s["webUrl"]))
                and not host_of(s["webUrl"]).split(".", 1)[0].endswith("-my")
                and not is_system_site(s["webUrl"])
            ),
            key=lambda s: s["webUrl"].lower(),
        )
        listed = {s["webUrl"].lower() for s in team_sites}
        clients: dict[str, object] = {}
        budget = _Budget()
        stored: list[tuple[str, dict]] = []
        unreadable = refusals = 0
        refusal = ""  # what SharePoint last refused, and its message
        # SharePoint refusing the app means the client hasn't approved the permission, unless the connection
        # check says it's granted: then the site itself is locked, and only that site is unreadable.
        approved = granted(ctx, SITES_READ) is True
        stopped = None
        try:
            for n, site in enumerate(team_sites):
                if n >= MAX_SITES:
                    stopped = f"the limit of {MAX_SITES:,} sites"
                    break
                if stopped := budget.spent:
                    break
                host = host_of(site["webUrl"])
                if host not in clients:
                    clients[host] = beside(ctx.graph, host)
                client = clients[host]
                if client is None:
                    ctx.log("This connection can't sign in to SharePoint with a certificate; nothing to read")
                    ctx.objects("permissions_status", [("status", {"available": False, "reason": "no_certificate"})])
                    return
                try:
                    stored.append((site["id"], self._site(ctx, client, site, budget, listed)))
                except SharePointAccessDenied as exc:
                    if not stored and not unreadable and not approved:
                        raise _NotApproved(exc.message) from exc
                    unreadable += 1
                    refusals += 1
                    refusal = f"{exc.call or 'the sign-in'}: {exc.message}"
                    ctx.log(f"SharePoint refused access to {site['webUrl']}, reading {refusal}", "warning")
                except SharePointError as exc:
                    if exc.status == 0 and not stored:  # SharePoint out of reach before any site was read
                        raise
                    unreadable += 1
                    ctx.log(f"Couldn't read the permissions of {site['webUrl']}: {exc.message}", "warning")
            if refusals and not stored and not approved:  # the first site failed another way, the rest refused
                raise _NotApproved(f"{plural(refusals, 'site')} refused")
        except _NotApproved as exc:
            ctx.log(
                "SharePoint refused the app: the client hasn't approved the SharePoint permission yet "
                f"(Sites.Read.All on Office 365 SharePoint Online). ({exc})"
            )
            catalog.save()
            ctx.objects("permissions_status", [("status", {"available": False, "reason": "consent"})])
            return
        if stopped:
            ctx.warn(
                f"Read the permissions of {plural(len(stored), 'site')} of {len(team_sites)}; stopped at {stopped}"
            )
            ctx.truncated = True
        if refusals and refusals == unreadable and not stored:
            ctx.warn(f"SharePoint refused every site, though the permission is approved (last, reading {refusal})")
        elif unreadable:
            ctx.warn(f"The permissions of {plural(unreadable, 'site')} couldn't be read")
        catalog.save()
        if unreadable and not stored:
            # Not one site was read: say why, rather than report a tenant whose sites grant nothing.
            reason = "denied" if refusals == unreadable else "unreadable"
            ctx.objects(
                "permissions_status", [("status", {"available": False, "reason": reason, "unreadable": unreadable})]
            )
            return
        ctx.objects("site", stored)
        read = {site_id for site_id, _ in stored}
        ctx.objects(
            "permissions_status",
            [
                (
                    "status",
                    {
                        "available": True,
                        "sites": len(stored),
                        "unreadable": unreadable,
                        "unread": [s["id"] for s in team_sites if s["id"] not in read],  # refused, or not reached
                        "requests": budget.requests,
                        "complete": not ctx.truncated,
                    },
                )
            ],
        )
        rows = [r for _, r in stored]
        ctx.metric("site_permissions.sites", len(rows))
        ctx.metric("site_permissions.unique_lists", sum(r["uniqueListCount"] or 0 for r in rows))
        ctx.metric("site_permissions.groups", sum(r["groupCount"] for r in rows))

    @classmethod
    def _site(cls, ctx: RunContext, client, site: dict, budget: _Budget, listed: set[str]) -> dict:
        url = site["webUrl"]

        def get_all(path, params):
            result = client.get_all(url, path, params)
            budget.requests += max(result.pages, 1)
            return [x for x in result.items if isinstance(x, dict)]

        def part(path, params, what):
            """A part the rest of the site stands without: None when SharePoint won't say."""
            try:
                return get_all(path, params)
            except SharePointError as exc:
                if exc.status == 0:
                    raise
                budget.requests += 1
                ctx.log(f"Couldn't read the {what} of {url}: {exc.message}", "warning")
                ctx.missed("site detail", exc)
                return None

        budget.requests += 1
        web = client.get(url, "/web", WEB_PARAMS)
        roles = {
            (web.get(f"Associated{name}Group") or {}).get("Id"): role
            for role, name in (("visitors", "Visitor"), ("members", "Member"), ("owners", "Owner"))
        }
        groups = cls._groups(get_all, part, budget, roles)

        lists = part("/web/lists", LIST_PARAMS, "lists")
        shown = [x for x in lists or [] if not x.get("IsSystemList")]
        unique_lists = [
            {
                "id": x.get("Id"),
                "title": x.get("Title") or "?",
                "url": _absolute(url, (x.get("RootFolder") or {}).get("ServerRelativeUrl")),
                "library": x.get("BaseType") == 1,
                "items": x.get("ItemCount") if isinstance(x.get("ItemCount"), int) else None,
            }
            for x in shown
            if x.get("HasUniqueRoleAssignments") is True
        ]
        subsites, unread = cls._subsites(ctx, client, site, budget, listed)
        return {
            "name": site.get("displayName") or web.get("Title") or url,
            "url": url,
            "groups": groups[:GROUPS_KEPT],
            "groupCount": len(groups),
            # None, not zero, for a part SharePoint wouldn't say.
            "lists": unique_lists[:LISTS_KEPT],
            "libraries": None if lists is None else [_library(url, x) for x in shown if x.get("BaseType") == 1],
            "listCount": None if lists is None else len(shown),
            "uniqueListCount": None if lists is None else len(unique_lists),
            "subsites": sorted(subsites or [], key=lambda w: not w["unique"])[:SUBSITES_KEPT],
            "subsiteCount": None if subsites is None else len(subsites),
            "subsitesUnread": unread,
        }

    @staticmethod
    def _subsites(ctx: RunContext, client, site: dict, budget: _Budget, listed: set[str]) -> tuple[list | None, int]:
        """The site's subsites, and theirs, each with whether its permissions are its own (``unique``, None when
        SharePoint won't say), and how many couldn't be read in full. None when Graph won't list them.

        ``listed`` are the addresses of every site read on its own. Graph can have a subsite there too: what's below
        it is then in its own row."""

        def below(site_id, url) -> list[dict] | None:
            try:
                result = ctx.graph.get_all(f"/sites/{site_id}/sites", SUBSITE_LIST_PARAMS)
            except GraphError as exc:
                budget.requests += 1
                ctx.log(f"Couldn't list the subsites of {url}: {exc.message}", "warning")
                ctx.missed("site detail", exc)
                return None
            budget.requests += max(result.pages, 1)
            return [w for w in ctx.paged(result) if isinstance(w, dict) and isinstance(w.get("webUrl"), str)]

        waiting = below(site["id"], site["webUrl"])
        if waiting is None:
            return None, 0
        found, unread = [], 0
        while waiting:
            w = waiting.pop(0)
            url, unique, deeper = w["webUrl"], None, None
            if len(found) < SUBSITES_ASKED and not budget.spent and host_of(url) == client.host:
                budget.requests += 1
                try:
                    unique = client.get(url, "/web", SUBSITE_PARAMS).get("HasUniqueRoleAssignments")
                except SharePointError as exc:
                    if exc.status == 0:
                        raise
                    ctx.log(f"Couldn't read the permissions of the subsite {url}: {exc.message}", "warning")
                    ctx.missed("site detail", exc)
                deeper = [] if url.lower() in listed or not w.get("id") else below(w["id"], url)
            unique = unique if isinstance(unique, bool) else None
            unread += unique is None or deeper is None
            waiting += deeper or []
            found.append({"title": w.get("displayName") or w.get("name") or url, "url": url, "unique": unique})
        return found, unread

    @staticmethod
    def _groups(get_all, part, budget: _Budget, roles: dict) -> list[dict]:
        """The site's SharePoint groups, owners first, each with its members or None when it hides them."""
        try:
            found, expanded = get_all("/web/sitegroups", GROUP_PARAMS), True
        except SharePointAccessDenied:
            # One group that only shows its members to its members is enough to refuse everyone's; ask for the
            # groups alone, then for each one's members, so only the hidden ones go unread.
            budget.requests += 1
            found, expanded = get_all("/web/sitegroups", GROUP_LIST_PARAMS), False
        out = []
        found = [g for g in found if isinstance(g.get("Id"), int)]
        for n, g in enumerate(sorted(found, key=lambda g: ROLE_ORDER.get(roles.get(g["Id"]), 3))):
            name = g.get("Title") or g.get("LoginName") or "?"
            if expanded:
                users = g.get("Users") if isinstance(g.get("Users"), list) else None
            elif n < GROUPS_KEPT and not budget.spent:
                users = part(f"/web/sitegroups/getbyid({g['Id']})/users", USER_PARAMS, f"members of {name}")
            else:
                users = None
            if not users and g.get("OnlyAllowMembersViewMembership") is True:
                users = None  # hidden, which SharePoint may also answer with nobody
            members = None if users is None else [p for p in (principal(u) for u in users) if p is not None]
            out.append(
                {
                    "id": g["Id"],
                    "name": name,
                    "owner": g.get("OwnerTitle"),
                    "role": roles.get(g["Id"]),
                    "members": None if members is None else members[:MEMBERS_KEPT],
                    "memberCount": None if members is None else len(members),
                }
            )
        return sorted(out, key=lambda g: (ROLE_ORDER.get(g["role"], 3), g["name"].lower()))


def _absolute(site_url: str, server_relative: str | None) -> str | None:
    if not isinstance(server_relative, str) or not server_relative.startswith("/"):
        return None
    return host_of(site_url) + server_relative
