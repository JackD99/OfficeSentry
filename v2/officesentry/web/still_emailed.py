"""Saying whose address is still on emails when an account loses something: disabled, deleted, another role, or a client
that was taken away from it, itself or through a client group. Which emails still go there is decided as each one is
sent (``mail_access``)."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from flask import flash, g, url_for
from markupsafe import Markup

from .. import delivery
from .access import can_open, current, tenant_ids, visible_tenants

SHOWN = 5  # addresses and clients named before "2 more"


def contacts(user) -> list[dict]:
    """The contacts with this account's address, on the clients the signed-in person sees: who it's a contact of, the
    page to remove it on, and whether it's only the account's alert address, which nothing is checked for
    (``mail_access``)."""
    seen = g.db.execute("SELECT id, name FROM tenants") if current().sees_all else visible_tenants(g.db, g.user, True)
    names = {t["id"]: t["name"] for t in seen}
    own = {(user["username"] or "").casefold(), (user["entra_upn"] or "").casefold()}
    out = []
    for c in delivery.contacts_of(g.db, user):
        found = {"id": c["id"], "tenant_id": c["tenant_id"], "email": c["email"], "page": ""}
        found["alerts_only"] = c["email"].casefold() not in own
        if c["tenant_id"] is None:
            page = url_for("email.overview", _anchor="team") if can_open("email.overview") else ""
            out.append({**found, "whose": "your team", "page": page})
        elif c["tenant_id"] in names:
            to = {"tenant_id": c["tenant_id"]}
            page = url_for("email.tenant_emails", **to) if can_open("email.tenant_emails", **to) else ""
            out.append({**found, "whose": names[c["tenant_id"]], "page": page})
    return out


def joined(parts: list):
    """ "your team, Alpha Ltd and Bravo Inc", links included."""
    return Markup(" and ").join([*([Markup(", ").join(parts[:-1])] if parts[1:] else []), parts[-1]])


def _some(parts: Iterable) -> Markup:
    every = list(dict.fromkeys(parts))
    more = [f"{len(every) - SHOWN:,} more"] if len(every) > SHOWN else []
    return joined([*every[:SHOWN], *more])


def warn(found: list[dict]) -> None:
    """Where these addresses are still contacts, and what goes there now."""
    for alerts_only in (False, True):
        kind = [f for f in found if f["alerts_only"] == alerts_only]
        if not kind:
            continue
        one = len({f["email"].casefold() for f in kind}) == 1
        links = (Markup('<a href="{}">{}</a>').format(f["page"], f["whose"]) if f["page"] else f["whose"] for f in kind)
        if alerts_only:
            then = "It's only where their alerts went" if one else "They're only where people's alerts went"
            then += ", so emails go on being sent there. Remove the contact to stop them."
        else:
            then = f"Emails the account{'' if one else 's'} can't open no longer go there. "
            then += "Remove the contact if it shouldn't get any."
        flash(
            Markup("{} {} of {}. {}").format(
                _some(f["email"] for f in kind),
                "is still a contact" if one else "are still contacts",
                _some(links),
                then,
            ),
            "warning",
        )


def through_groups(group_ids: Iterable[int]) -> Callable[[], None]:
    """Before clients leave these groups or a group goes: who sees which clients through them. Call what comes back once
    it's saved. It says whose address is still a contact of a client they lost, or of the team."""
    ids = list(group_ids)
    people = g.db.execute(
        "SELECT * FROM users WHERE disabled = 0 AND id IN (SELECT user_id FROM user_tenant_groups"
        f" WHERE group_id IN ({','.join('?' * len(ids))})) ORDER BY username COLLATE NOCASE",
        ids,
    ).fetchall()
    before = {u["id"]: tenant_ids(g.db, u) for u in people}

    def say() -> None:
        found = []
        for user in people:
            now = tenant_ids(g.db, user)
            if now is None or not (lost := before[user["id"]] - now):
                continue
            # Only somebody who can open the page that lists the contacts is told about them here.
            found += [c for c in contacts(user) if c["page"] and (c["tenant_id"] is None or c["tenant_id"] in lost)]
        warn(found)

    return say
