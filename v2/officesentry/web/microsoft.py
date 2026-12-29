"""The "Open in Microsoft" links on a page (``_open_in_microsoft.html``), for whoever is reading it.

``links`` is the one way a page gets them, so who sees them is decided here: staff, signed in to the portal. Clients,
auditors and the API get none, and nor does staff's preview of what a client sees. The public demo has none either: its
clients aren't at Microsoft.
"""

from __future__ import annotations

import logging
from urllib.parse import unquote

from flask import g

from ..microsoft_links import CHECKS, POLICY_REPORTS, ROWS, Client, Link
from ..reports import rows
from ..reports.object_page import ObjectPage
from ..reports.profile.base import Profile
from ..snapshot import TenantSnapshot
from .access import can_open, is_staff, visible_tenants


def links(tenant, about) -> list[Link]:
    """Where Microsoft has what a page is ``about``: a person's, device's, mailbox's, group's or site's page, a
    finding's sheet, or the details of a row. ``tenant`` is its client."""
    if g.get("db") is None or not is_staff() or g.get("public_demo") or g.get("preview_tenant"):
        return []
    try:
        return [link for link in _links(tenant, about) if link]
    except Exception:  # odd stored data mustn't take down a page for the sake of a link
        logging.getLogger(__name__).exception("No link to Microsoft")
        return []


def for_checks(tenant, keys: list[str]) -> dict[str, list[Link]]:
    """Where in Microsoft to put right what each of these checks found, by the check."""
    if g.get("db") is None or not is_staff() or g.get("public_demo") or g.get("preview_tenant"):
        return {}
    client, found = Client(TenantSnapshot(g.db, tenant)), {}
    for key in keys:
        near = CHECKS.get(key)
        try:
            link = client.near(near.address) if near else None
        except Exception:  # as for ``links``: odd stored data costs the link, not the page
            logging.getLogger(__name__).exception("No link to Microsoft")
            link = None
        if link:
            found[key] = [link]
    return found


def _links(tenant, about) -> list[Link | None]:
    if isinstance(about, rows.Details):
        return _row(about)
    client = Client(TenantSnapshot(g.db, tenant))
    if isinstance(about, Profile):
        return [client.person(about.user_id, about.upn or about.name)]
    if isinstance(about, ObjectPage):
        match about.kind:
            case "device":
                return [client.device(about.object_id)]
            case "group":
                return [client.group(about.object_id, about.name)]
            case "mailbox":
                return [client.mailbox(about.subtitle or about.name)]
            case "site":
                return [client.site(about.name, about.subtitle)]
        return []
    person = about.finding["object_id"] if about.subject_kind == "Account" else ""
    if person and about.subject_href:
        person = about.subject_href.rsplit("/", 1)[-1]  # some findings know the account only by its address
    return client.finding(about.finding, about.category, person)


def _row(row: rows.Details) -> list[Link | None]:
    """Where Microsoft has what a row is about: its policy, its app, whoever or whatever it names that has a page here
    the reader can open, or else the admin centre that lists such things."""
    tenant = next((t for t in visible_tenants(g.db, g.user) if t["id"] == row.tenant_id), None)
    if tenant is None:
        return []
    client, said = Client(TenantSnapshot(g.db, tenant)), dict(row.facts)
    if row.reads in POLICY_REPORTS and said.get("Policy"):
        return [client.policy_named(str(said["Policy"]))]
    if said.get("App ID") and (app := client.app(str(said["App ID"]))):
        return [app]
    page = next((p for p in row.pages if p.kind and can_open(p.href)), None)
    if page:
        thing = unquote(page.href.split("?")[0].rsplit("/", 1)[-1])
        match page.kind:
            case "person":
                return [client.person(thing, page.name)]
            case "device":
                return [client.device(thing)]
            case "group":
                return [client.group(thing, page.name)]
            case "mailbox":
                return [client.mailbox(page.name)]
            case "site":
                return [client.site(page.name)]
    near, column = ROWS.get(row.reads, (None, ""))
    return [client.near(near.address, str(said.get(column) or ""))] if near else []
