"""What a site's SharePoint groups say, from the Site permissions snapshots (``collectors/site_permissions.py``).

SharePoint won't tell a read-only app which permission level a group holds, so a site's owners, members and
visitors groups stand for the levels SharePoint gives them: Full Control, Edit and Read. A group that hides its
members from people outside it has ``members`` None, which nothing here takes for an empty group.
"""

from __future__ import annotations

from .collectors.sharepoint_logins import guest_address

ROLES = ("owners", "members", "visitors")  # the groups every site has, most access first
NESTED = ("group_members", "group_owners", "security_group")


def of(site: dict, role: str | None = None) -> list[dict]:
    """The site's SharePoint groups, or only its owners, members or visitors group."""
    groups = [g for g in site.get("groups") or [] if isinstance(g, dict)]
    return groups if role is None else [g for g in groups if g.get("role") == role]


def members(group: dict) -> list[dict]:
    return [m for m in group.get("members") or [] if isinstance(m, dict)]


def hidden(group: dict) -> bool:
    """Whether SharePoint wouldn't say who is in the group."""
    return not isinstance(group.get("members"), list)


def owners_hidden(site: dict) -> bool:
    """Whether the site has an owners group whose members can't be read."""
    return any(hidden(g) for g in of(site, "owners"))


def nested_guests(member: dict, groups: dict[str, dict]) -> list[str]:
    """The guests a Microsoft 365 group brings into a SharePoint group, by address, from the Groups collection
    (``groups``: its rows by id): its owners' or members' guests, whichever ``member`` stands for."""
    group = groups.get(str(member.get("id") or "").lower())
    if not isinstance(group, dict) or not group.get("examined"):
        return []
    if member.get("kind") == "group_owners":
        upns = [o.get("upn") for o in group.get("owners") or [] if isinstance(o, dict)]
        return [guest_address(u.lower(), None) for u in upns if isinstance(u, str) and "#ext#" in u.lower()]
    if member.get("kind") == "group_members":
        return [guest_address(g.lower(), None) for g in group.get("guests") or [] if isinstance(g, str)]
    return []


def owners_unread(site: dict, groups: dict[str, dict]) -> bool:
    """Whether a Microsoft 365 group stands in the site's owners group and nobody has read who is in it (it's not in
    the Groups collection, or its people couldn't be read), so a guest it brings in wouldn't show."""
    nested = [m for g in of(site, "owners") for m in members(g) if m.get("kind") in ("group_owners", "group_members")]
    return any(not (groups.get(str(m.get("id") or "").lower()) or {}).get("examined") for m in nested)


def guest_owners(site: dict, groups: dict[str, dict]) -> dict[str, str]:
    """Each guest in the site's owners group, by address, with the name of the group they're in."""
    found: dict[str, str] = {}
    for g in of(site, "owners"):
        for m in members(g):
            guests = [str(m.get("id") or m.get("name") or "?")] if m.get("kind") == "guest" else []
            for address in guests or nested_guests(m, groups):
                found.setdefault(address, str(g.get("name") or "the owners group"))
    return found
