"""Checks over SharePoint and OneDrive snapshots."""

from __future__ import annotations

from datetime import datetime

from .. import site_groups
from ..collectors.sharepoint import anyone_can_edit
from ..collectors.sharepoint_lookup import is_system_site
from ..item_access import expired, grants, shared_items
from ..snapshot import TenantSnapshot
from ..storage import sites_unsized, tenant_storage
from ..text import plural, verb
from ..usage_sites import hidden, usage_sites
from .base import Finding, _absent, _unavailable, _with_ended, rule

LIBRARIES = ("library or OneDrive", "libraries and OneDrives")


def _where(item: dict) -> str:
    place = (
        (f"OneDrive of {item.get('owner')}" if item.get("owner") else "OneDrive")
        if item.get("personal")
        else f"{item.get('site')} / {item.get('library')}"
    )
    return f"{item.get('path') or item.get('name') or '?'} ({place})"


def _read_again(snap: TenantSnapshot) -> bool:
    """Whether every library has been read since 2.10 told an item's own permissions from the ones it inherits."""
    status = (snap.objects("shared_files", "scan_status") or [None])[0]
    return not status or not status.get("available") or status.get("outdated") == 0


@rule(
    "anyone_links",
    "No files are shared with anyone links",
    "Files are shared with links anyone can open",
    "Sharing",
    "Remove anyone links that are no longer needed, and set the rest to view-only with an expiry date. "
    "The Shared files report lists each one.",
    needs=("sharepoint",),
    revised="2.10",
    settled=_read_again,
)
def anyone_links(snap: TenantSnapshot, now: datetime):
    status = (snap.objects("shared_files", "scan_status") or [None])[0]
    if status and status.get("available"):
        shared = shared_items(snap, now) or []
        items = [i for i in shared if i.get("exposure") == "anyone"]
        ended = [
            i["_id"]
            for i in shared
            if i.get("exposure") != "anyone" and any(g.get("kind") == "anyone" and expired(g, now) for g in grants(i))
        ]
        libraries = status.get("drives") or 0
        if not items and not libraries:
            return _unavailable("The Shared files scan found no library or OneDrive to look in")
        findings = [
            Finding(
                "high" if anyone_can_edit(i) else "medium",
                _where(i),
                ("Anyone can edit" if anyone_can_edit(i) else "Anyone can view")
                + (", link never expires" if i.get("neverExpires") else ""),
                i["_id"],
            )
            for i in items
        ]
        return _with_ended(
            ("fail", f"{plural(len(findings), 'file or folder')} shared with anyone", findings)
            if findings
            # Most nights the scan asks only for what changed, so the files it read say nothing of how many it knows.
            else ("pass", f"No anyone links in {plural(libraries, *LIBRARIES)}", []),
            ended,
        )
    usage = (snap.objects("sharepoint_usage", "usage_status") or [None])[0]
    if usage is None:
        return _unavailable("SharePoint usage hasn't been collected yet")
    if not usage.get("available"):
        return _absent("The tenant has no SharePoint licence")
    live = [s for s in usage_sites(snap) or [] if not s.get("deleted")]
    sites = [s for s in live if s.get("anyoneLinks")]
    # Microsoft can leave a site's count blank. That isn't none, and what was found on it before stays open.
    unread = [s["_id"] for s in live if s.get("anyoneLinks") is None]
    findings = [
        Finding(
            "medium",
            s.get("url") or f"Site with {'a hidden name' if hidden(s) else 'no address given'} ({s.get('template')})",
            plural(s["anyoneLinks"], "anyone link"),
            s["_id"],
        )
        for s in sites
    ]
    total = sum(s["anyoneLinks"] for s in sites)
    if findings:
        return ("fail", f"{plural(total, 'anyone link')} across {plural(len(sites), 'site')}", findings, None, unread)
    if unread:
        have = verb(len(unread), "has", "have")
        return _unavailable(f"Microsoft didn't say how many anyone links {plural(len(unread), 'site')} {have}")
    return ("pass", "No site has anyone links", [])


@rule(
    "sharepoint_storage_space",
    "SharePoint storage isn't nearly full",
    "SharePoint storage is nearly full",
    "Storage",
    "Free up space before the tenant runs out, when people can no longer save files. The SharePoint storage "
    "report shows where the space goes and what to clear first; otherwise buy Office 365 Extra File Storage.",
    needs=("sharepoint",),
)
def sharepoint_storage_space(snap: TenantSnapshot, now: datetime):
    used, quota = tenant_storage(snap)
    if used is None:
        return _unavailable("SharePoint storage hasn't been collected yet")
    if quota is None:
        return _unavailable("The tenant has no licence that includes SharePoint")
    pct = 100 * used / quota.total
    share = "under 1%" if 0 < pct < 1 else f"{pct:.0f}%"
    summary = f"{share} of about {quota.total / 1024**4:.2f} TB used ({quota.explained})"
    if n := sites_unsized(snap):
        summary = f"At least {summary}; SharePoint didn't say what {plural(n, 'site')} {verb(n, 'uses', 'use')}"
    sites = sorted(snap.objects("sharepoint_storage", "site_storage") or [], key=lambda s: -(s.get("used") or 0))
    if pct < 85:
        # With a site's part of it missing this can look fixed when it isn't, so what was found stays open.
        return ("pass", summary, [], None, ["tenant", *(s["_id"] for s in sites)] if n else [])
    findings = [Finding("high" if pct >= 95 else "medium", "Tenant SharePoint storage", summary, "tenant")]
    findings += [
        Finding(
            "low",
            s.get("url") or s.get("site") or "?",
            f"{s['used'] / 1024**3:,.1f} GB, of which "
            + ("" if (binned := s.get("recycleBin")) is None else f"{binned / 1024**3:,.1f} GB in the recycle bin and ")
            + f"{(s.get('versions') or 0) / 1024**3:,.1f} GB older versions",
            s["_id"],
        )
        for s in sites[:5]
        if s.get("used") is not None
    ]
    return ("fail", summary, findings)


@rule(
    "site_owners",
    "Every site has at least two owners",
    "Sites have fewer than two owners",
    "Sharing",
    "Give each site a second owner (in the Microsoft 365 group, in the site's owners group, or as a site "
    "administrator) so access requests and content questions have someone to go to when one person leaves. "
    "The Site access report lists each site's owners.",
    needs=("sharepoint",),
)
def site_owners(snap: TenantSnapshot, now: datetime):
    status = (snap.objects("site_access", "access_status") or [None])[0]
    if status is None:
        return _unavailable("Site access hasn't been collected yet")
    if not status.get("available"):
        if status.get("reason") == "no_sharepoint":
            return _absent("The tenant has no SharePoint licence")
        return _unavailable("Office Sentry can't read this tenant's sites yet (Sites.Read.All)")
    sites = [
        s
        for s in snap.objects("site_access", "site") or []
        if isinstance(s, dict) and not is_system_site(s.get("url"), s.get("template"))
    ]
    findings = []
    # A site whose owners can't be read this time hasn't been fixed: what was found on it stays open.
    unread = [s["_id"] for s in sites if s.get("ownerCount") is None]
    for s in sites:
        count = s.get("ownerCount")
        if count is None or count >= 2:
            continue
        where = {"group": "Microsoft 365 group", "sharepoint": "site administrators and owners group"}.get(
            s.get("ownerSource"), "site administrators"
        )
        findings.append(
            Finding(
                "high" if count == 0 else "low",
                s.get("name") or s.get("url") or "?",
                f"No enabled owner ({where})" if count == 0 else f"One owner ({where})",
                s["_id"],
            )
        )
    known = sum(1 for s in sites if s.get("ownerCount") is not None)
    if sites and not known:
        return _unavailable(
            "No site's owners could be counted: the owners of sites with no Microsoft 365 group are in "
            "SharePoint groups, "
            + (
                "which hide their members or hold another group"
                if all(s.get("sharePointRead") for s in sites)
                else "which can't be read until the SharePoint permission is approved"
            )
        )
    if findings:
        none = sum(1 for f in findings if f.severity == "high")
        summary = ", ".join(
            part
            for part in (
                f"{plural(none, 'site')} with no owner" if none else "",
                f"{plural(len(findings) - none, 'site')} with one owner" if len(findings) > none else "",
            )
            if part
        )
        return ("fail", summary, findings, None, unread)
    return ("pass", f"{plural(known, 'site')} checked, each with two or more owners", [], None, unread)


def _outsiders_counted(snap: TenantSnapshot) -> bool:
    """Whether the groups have been read since members from outside were kept with their guests (2.13)."""
    groups = snap.objects("groups", "group") or []
    return all("outsideMemberCount" in g for g in groups if isinstance(g, dict) and g.get("examined"))


@rule(
    "site_guest_full_control",
    "Guests don't have full control of sites",
    "Guests have full control of sites",
    "Sharing",
    "Take guests out of each site's owners group; give them Edit or Read through the site's members or visitors "
    "group instead. Owners have Full Control, which lets someone outside the organisation change who can open "
    "the site and delete anything on it. The Site permissions report lists them.",
    needs=("sharepoint",),
    revised="2.13",
    settled=_outsiders_counted,
)
def site_guest_full_control(snap: TenantSnapshot, now: datetime):
    status = (snap.objects("site_permissions", "permissions_status") or [None])[0]
    if status is None:
        return _unavailable("Site permissions haven't been collected yet")
    if not status.get("available"):
        if status.get("reason") == "no_sharepoint":
            return _absent("The tenant has no SharePoint licence")
        return _unavailable(
            "Waiting for the SharePoint permission to be approved"
            if status.get("reason") == "consent"
            else "Office Sentry can't read this tenant's SharePoint permissions yet"
        )
    sites = [
        s
        for s in snap.objects("site_permissions", "site") or []
        if isinstance(s, dict) and not is_system_site(s.get("url"))
    ]
    if not sites and status.get("unreadable"):
        return _unavailable("No site's permissions could be read on the last collection")
    groups = {
        g["_id"].lower(): g for g in snap.objects("groups", "group") or [] if isinstance(g, dict) and g.get("_id")
    }
    findings = [
        Finding(
            "high",
            f"{guest} on {s.get('name') or s.get('url') or '?'}",
            f"Full Control, in {group}",
            f"{s['_id']}|{guest}",
        )
        for s in sites
        for guest, group in sorted(site_groups.guest_owners(s, groups).items())
    ]
    # Nor has a site whose owners group couldn't be read this time been fixed.
    nested = {s["_id"] for s in sites if site_groups.owners_unread(s, groups)}
    unread = [s["_id"] for s in sites if site_groups.owners_hidden(s) or s["_id"] in nested]
    unread += [i for i in status.get("unread") or [] if isinstance(i, str)]
    if findings:
        guests = len({f.object_id.split("|", 1)[1] for f in findings})
        on = len({f.object_id.split("|", 1)[0] for f in findings})
        return ("fail", f"{plural(guests, 'guest')} with full control of {plural(on, 'site')}", findings, None, unread)
    hidden = sum(site_groups.owners_hidden(s) for s in sites)
    if hidden and hidden == len(sites):
        return _unavailable("Every site's owners group hides its members, so nobody can say if a guest is in one")
    checked = len(sites) - len({s["_id"] for s in sites if site_groups.owners_hidden(s)} | nested)
    if not checked:
        return _unavailable("The Microsoft 365 groups that own these sites couldn't be read, so guests may be in them")
    summary = f"{plural(checked, 'site')} checked; no guest is in an owners group"
    if hidden:
        summary += f". The owners group of {plural(hidden, 'other site')} hides its members"
    if nested:
        summary += (
            f". {plural(len(nested), 'site')} couldn't be checked, since who is in the group behind it wasn't read"
        )
    return ("pass", summary, [], None, unread)


@rule(
    "outside_edit_access",
    "People outside can only view shared files",
    "People outside can edit shared files",
    "Sharing",
    "Change sharing with people outside the organisation to view-only unless they need to edit, and "
    "remove sharing that's no longer needed. The File and folder permissions report lists each person "
    "outside and what they can edit.",
    needs=("sharepoint",),
    revised="2.10",
    settled=_read_again,
)
def outside_edit_access(snap: TenantSnapshot, now: datetime):
    status = (snap.objects("shared_files", "scan_status") or [None])[0]
    if status is None:
        return _unavailable("Shared files haven't been scanned yet")
    if not status.get("available"):
        if status.get("reason") == "no_sharepoint":
            return _absent("The tenant has no SharePoint licence")
        return _unavailable("Office Sentry can't read this tenant's files (Sites.Read.All)")
    items = shared_items(snap, now) or []
    if items and not any("grants" in i for i in items):
        return _unavailable("The last scan was made by an earlier version; the next one records who can edit")
    findings, ended = [], []
    for i in items:
        given = [
            g
            for g in grants(i)
            if g.get("outside") and g.get("kind") == "guest" and g.get("can") in ("Edit", "Full control")
        ]
        editors = sorted({g["who"] for g in given if not expired(g, now)})
        if editors:
            findings.append(Finding("medium", _where(i), "Can be edited by " + ", ".join(editors), i["_id"]))
        elif given:
            ended.append(i["_id"])
    outside = sum(1 for i in items if i.get("externalPeople"))
    return _with_ended(
        ("fail", f"{plural(len(findings), 'file or folder')} outside people can edit", findings)
        if findings
        else ("pass", f"Nothing of the {plural(outside, 'item')} shared outside can be edited from outside", []),
        ended,
    )
