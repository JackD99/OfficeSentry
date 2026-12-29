"""The sites in Microsoft's usage report, with the addresses the report leaves out.

Microsoft has left the site address blank in its SharePoint usage report since 2023 (its service health issue
SP676147), whether or not the tenant hides names in reports. The site's ID is still there, and the other
SharePoint collectors list every site with its ID, name and address (``Lookups``), so ``usage_sites`` puts the
two together. Only a row Microsoft did hide (``concealed``: no ID either, and a code for the owner) stays unnamed.

It's done when the data is read rather than when it's collected, so it holds for what was collected before too.
"""

from __future__ import annotations

from collections.abc import Callable

from .snapshot import TenantSnapshot

COLLECTOR = "sharepoint_usage"
SITE_LISTS = ("shared_files", "site_access", "sharepoint_storage", "site_permissions")


def collection_id(site_id) -> str:
    """The site collection's ID in a Graph site ID ("<host>,<site collection>,<site>"), which is the usage
    report's ``siteId``. Empty for any other ID."""
    parts = site_id.split(",") if isinstance(site_id, str) else []
    return parts[1].lower() if len(parts) == 3 else ""


def listed(snap: TenantSnapshot) -> dict[str, dict]:
    """Every site collection by its ID: the top site's address and name, from the last collected list of sites.
    A collection's subsites are in that list too, under longer addresses."""
    out: dict[str, dict] = {}
    for collector in SITE_LISTS:
        for held in snap.objects(collector, "lookup_sites") or []:
            found = held.get("sites")
            for site in (s for s in (found if isinstance(found, list) else []) if isinstance(s, dict)):
                url, cid = site.get("webUrl"), collection_id(site.get("id"))
                if cid and isinstance(url, str) and url and (cid not in out or len(url) < len(out[cid]["url"])):
                    out[cid] = {"url": url, "name": site.get("displayName")}
        if out:
            break
    return out


def usage_sites(snap: TenantSnapshot) -> list[dict] | None:
    """Microsoft's site usage rows, each with its address and, where it had to be looked up, its name. None
    before they're collected."""
    rows = snap.objects(COLLECTOR, "site")
    if rows is None or all(r.get("url") or not r.get("siteId") for r in rows):
        return rows
    known = listed(snap)
    return [{**r, **known.get(r["siteId"].lower(), {})} if not r.get("url") and r.get("siteId") else r for r in rows]


def finder(snap: TenantSnapshot) -> Callable[[str | None, str | None], dict]:
    """A function giving a site's row in the usage report from its Graph ID and address, or {} when it has none."""
    rows: dict[str, dict] = {}
    for r in usage_sites(snap) or []:
        for key in (r.get("siteId"), r.get("url")):
            if isinstance(key, str) and key:
                rows[key.lower().rstrip("/")] = r

    def find(site_id: str | None, url: str | None) -> dict:
        by_url = rows.get(url.lower().rstrip("/")) if isinstance(url, str) else None
        return by_url or rows.get(collection_id(site_id)) or {}

    return find


def hidden(row: dict) -> bool:
    """Whether Microsoft hides this site's name because the tenant's setting says so, not only its address."""
    return bool(row.get("concealed"))
