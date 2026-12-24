"""Settings, Domain lookups: the switch, what it tells the registries, and which of them are asked.

``domain_lookups.py`` holds the switch and ``domain_names.py`` says which registry a name belongs to; this page asks
nobody anything.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlsplit

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import client_settings, domain_lookups, store
from .. import domain_names as names
from ..collectors.domains import tenant_domain_names
from .access import needs, visible_tenants
from .client_overrides import differing
from .confirm import confirm_first

bp = Blueprint("domain_lookups", __name__)


@dataclass(frozen=True)
class Registry:
    host: str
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
        run = store.latest_run(g.db, t["id"], "tenant_profile")
        held = tenant_domain_names(store.run_objects(g.db, run["id"], "organization")) if run else []
        found = {names.lookup(name) for name in held if not names.microsofts(name)}
        without |= {f.name for f in found if not f.url}
        for f in found:
            if f.url:
                host = urlsplit(f.url).hostname or ""
                count[host] += 1
                endings.setdefault(host, set()).add(f".{f.ending}")
    return [Registry(h, sorted(endings[h]), n) for h, n in count.most_common()], len(without)


@bp.get("/admin/domain-lookups")
@needs("settings.manage", kind="admin")
def settings():
    registries, without = _asked()
    return render_template(
        "domain_lookups.html",
        enabled=domain_lookups.enabled(g.db),
        registries=registries,
        without=without,
        differs=differing(client_settings.LOOKUP_KEY),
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
    if domain_lookups.switch(g.db, choice == "on", g.user["username"]):
        flash(
            "Domain lookups are on. The first answers come with tonight's collection."
            if choice == "on"
            else "Domain lookups are off. No registry is asked anything.",
            "success",
        )
    return redirect(url_for(".settings"))
