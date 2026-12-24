"""Settings, Domain lookups: the switch, what it tells the registries, and which of them are asked.

``domain_lookups.py`` holds the switch and ``domain_names.py`` says which registry a name belongs to; this page asks
nobody anything.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlsplit

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import client_settings, domain_lookups
from .. import domain_names as names
from ..collectors.domain_registration import held
from .access import needs, visible_tenants
from .confirm import confirm_first

bp = Blueprint("domain_lookups", __name__)

# What the largest registries ask of whoever looks names up, from the links in their own answers.
TERMS = {
    "rdap.identitydigital.services": "https://www.identity.digital/policies/rdds-access-policy",
    "rdap.nic.biz": "https://www.registry.godaddy/rdap",
    "rdap.nic.us": "https://www.registry.godaddy/rdap",
    "rdap.nominet.uk": "https://nominet.uk/rdap-tos",
    "rdap.publicinterestregistry.org": "https://thenew.org/org-people/about-pir/policies/",
    "rdap.verisign.com": (
        "https://www.verisign.com/domain-names/registration-data-access-protocol/terms-service/index.xhtml"
    ),
}


@dataclass(frozen=True)
class Registry:
    host: str
    terms: str
    endings: list[str]
    names: int


def _asked() -> tuple[list[Registry], int]:
    """The registries that hold the clients' names, most names first, and how many names have nobody to ask."""
    count: Counter = Counter()
    endings: dict[str, set[str]] = {}
    without = set()
    left_out = client_settings.every(g.db, (client_settings.LOOKUP_KEY,))
    for t in visible_tenants(g.db, g.user):
        if t["id"] in left_out or not t["enabled"]:
            continue
        found = held(g.db, t["id"])
        without |= {f.name for f in found if not f.url}
        for f in found:
            if f.url:
                host = urlsplit(f.url).hostname or ""
                count[host] += 1
                endings.setdefault(host, set()).add(f".{f.ending}")
    return [Registry(h, TERMS.get(h, ""), sorted(endings[h]), n) for h, n in count.most_common()], len(without)


@bp.get("/admin/domain-lookups")
@needs("settings.manage", kind="admin")
def settings():
    registries, without = _asked()
    return render_template(
        "domain_lookups.html",
        enabled=domain_lookups.enabled(g.db),
        registries=registries,
        without=without,
        clients=visible_tenants(g.db, g.user, archived=True),
        left_out=client_settings.every(g.db, (client_settings.LOOKUP_KEY,)),
        soon=names.SOON,
    )


@bp.post("/admin/domain-lookups")
@needs("settings.manage", kind="admin")
@confirm_first("ask registries about your clients' domain names", when=lambda: request.form.get("enabled") == "on")
def switch():
    if g.public_demo:
        abort(404)
    choice = request.form.get("enabled")
    if choice not in ("on", "off"):
        abort(400)
    if choice == "on":  # first, so nobody left out is ever asked about; one added since the page was drawn is, too
        ticked = set(request.form.getlist("clients", type=int))
        changed = [
            domain_lookups.leave_out(g.db, t["id"], t["id"] not in ticked, g.user["username"])
            for t in visible_tenants(g.db, g.user, archived=True)
        ]
        if domain_lookups.enabled(g.db):
            flash("Saved." if any(changed) else "Nothing changed.", "success")
    if domain_lookups.switch(g.db, choice == "on", g.user["username"]):
        flash(
            "Domain lookups are on. The first answers come with tonight's collection."
            if choice == "on"
            else "Domain lookups are off. No registry is asked anything.",
            "success",
        )
    return redirect(url_for(".settings"))
