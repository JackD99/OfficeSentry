"""The "Open in Microsoft" links on a page (``_open_in_microsoft.html``), for whoever is reading it.

``links`` is the one way a page gets them, so who sees them is decided here: staff, signed in to the portal. Clients,
auditors and the API get none, and nor does staff's preview of what a client sees. The public demo has none either: its
clients aren't at Microsoft.
"""

from __future__ import annotations

import logging

from flask import g

from ..microsoft_links import POLICY_REPORTS, Client, Link
from ..reports import rows
from ..reports.object_page import ObjectPage
from ..reports.profile.base import Profile
from ..snapshot import TenantSnapshot
from .access import is_staff, visible_tenants


def links(tenant, about) -> list[Link]:
    """Where Microsoft has what a page is ``about``: a person's, device's, mailbox's, group's or site's page, a
    finding's sheet, or the details of a row naming a Conditional Access policy. ``tenant`` is its client."""
    if g.get("db") is None or not is_staff() or g.get("public_demo") or g.get("preview_tenant"):
        return []
    try:
        return [link for link in _links(tenant, about) if link]
    except Exception:  # odd stored data mustn't take down a page for the sake of a link
        logging.getLogger(__name__).exception("No link to Microsoft")
        return []


def _links(tenant, about) -> list[Link | None]:
    if isinstance(about, rows.Details):
        return _policy(about)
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


def _policy(row: rows.Details) -> list[Link | None]:
    named = dict(row.facts).get("Policy")
    if row.report not in POLICY_REPORTS or not named:
        return []
    tenant = next((t for t in visible_tenants(g.db, g.user) if t["id"] == row.tenant_id), None)
    return [Client(TenantSnapshot(g.db, tenant)).policy_named(str(named))] if tenant else []
