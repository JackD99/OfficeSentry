"""How each settings page is set now, in a few words: "On, to Slack", "Last backup 6 hours ago".

The front page of Settings says it beside each subject and puts what ``needs`` somebody first; each page says the same
words under its title (``scope_here`` in ``_scope.html``). ``settings_pages.py`` only asks for a page the person may
open. A page this has no words for says nothing here; one whose words couldn't be worked out says so, and never that
all is well.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from flask import current_app, g

from .. import (
    alerts,
    cert_lifecycle,
    client_portal,
    daytime,
    defender_app,
    domain_lookups,
    extra_data,
    gate,
    key_checklist,
    mailer,
    own_app,
    own_checks,
    reach,
    real_clients,
    retention,
    roles,
    seats,
    setup_guide,
    share_links,
    sso,
    standards,
    store,
    system_health,
    tenant_groups,
    updates,
)
from ..api import tokens
from ..auditlog import addon
from ..config import APPROVALS, INTERNET, PRIVATE
from ..db import is_locked
from ..desks import DESKS
from ..documentation import settings as documentation
from ..documentation import tools
from ..formatting import day
from ..reports import branding, defaults, standard_answers, stationery
from ..text import listed, plural
from . import public_demo
from .access import current, visible_tenants
from .one_company import one_company

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Now:
    """``needs``: somebody has to do something, so it leads the front page."""

    text: str
    needs: bool = False


UNREAD = Now("Couldn't be read")


def _cfg():
    return current_app.extensions["officesentry.config"]


def _clients() -> list:
    return visible_tenants(g.db, g.user)


def _on(on: bool, more: str = "") -> Now:
    return Now(f"On{', ' + more if more else ''}" if on else "Off")


def _some(n: int, noun: str, none: str = "None yet") -> Now:
    return Now(plural(n, noun) if n else none)


def _saved(key: str) -> str:
    row = g.db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return (row["value"] if row else "") or ""


# -- Clients --------------------------------------------------------------------------------------------------------


def _client_list() -> Now:
    found = _clients()
    paused = sum(not t["enabled"] for t in found)
    if one_company():
        return Now("Not added yet" if not found else "Paused" if paused else "Collected every night")
    return Now(f"{plural(len(found), 'client')}{f', {paused} paused' if paused else ''}" if found else "No clients yet")


def _onboarding() -> Now:
    waiting = sum(not t["consented_at"] for t in _clients())
    return Now(f"{waiting} not approved yet" if waiting else "Everyone has approved")


def _portal() -> Now:
    choice = client_portal.default_portal(g.db).choice
    if choice == client_portal.NOTHING:
        return Now("Clients see nothing")
    reports = "every report" if choice.reports is None else plural(len(choice.reports), "report")
    return Now(f"Clients see {plural(len(choice.pages), 'page')} and {reports}")


def _share() -> Now:
    links = sum(link.active for link in share_links.everyone(g.db))
    return _on(share_links.enabled(g.db), f"{plural(links, 'link')} open" if links else "no links open")


def _connections() -> Now:
    ready = [c for c in store.list_connections(g.db) if c["client_id"]]
    if not ready:
        return Now("Not set up yet", needs=True)
    soon = [e for c in ready if (e := cert_lifecycle.connection_expiry(c)) and e.level]
    if soon:
        return Now(f"A certificate {min(soon, key=lambda e: e.days).when}", needs=True)
    return Now(f"Connected, certificate good until {day(min(c['not_after'] for c in ready))}")


def _daytime() -> Now:
    if not g.get("public_demo") and not gate.collecting(_cfg().data_dir):
        return Now("Stopped by the lockdown", needs=True)
    return Now("Every night, and through the day" if daytime.setting(g.db) == daytime.STANDARD else "Every night")


def _extra() -> Now:
    off = sum(extra_data.is_off(g.db, t["id"]) for t in _clients())
    if one_company():
        return Now("Some of it is off" if off else "Everything")
    return Now(f"Off for {plural(off, 'client')}" if off else "On for every client")


def _defender() -> Now:
    ready = [c for c in defender_app.connections(g.db) if c["client_id"]]
    return Now("Its app is ready" if ready else "Not set up")


# -- Reports and email ----------------------------------------------------------------------------------------------


def _branding() -> Now:
    b = branding.load(g.db)
    if b.is_default:
        return Now("No name or logo yet")
    return Now(f"{b.display_name}, {'with' if b.logo else 'without'} a logo")


def _prices() -> Now:
    own = g.db.execute("SELECT COUNT(*) FROM sku_prices").fetchone()[0]
    return Now(f"{plural(own, 'price')} of your own" if own else "Microsoft's list prices")


def _seats() -> Now:
    words = {"people": "people", "computers": "computers", "mailboxes": "shared mailboxes"}
    return Now(listed([words.get(line, line) for line in seats.rules(g.db).lines]).capitalize() or "Nothing counted")


def _answers() -> Now:
    written = standard_answers.every(g.db)
    old = sum(s.old for s in written.values())
    again = f", {old} to look at again" if old else ""
    return Now(plural(len(written), "answer") + again if written else "None yet")


def _email() -> Now:
    s = mailer.mail_settings(g.db)
    if not mailer.is_configured(s):
        return Now("Not set up, so no email is sent", needs=True)
    if (e := cert_lifecycle.mail_expiry(s)) and e.level:
        return Now(f"Its certificate {e.when}", needs=True)
    return Now(f"From {mailer.sender_label(s)}")


_FORMATS = {"teams": "to Teams", "slack": "to Slack", "generic": "to your webhook"}


def _alerts() -> Now:
    s = alerts.settings(g.db)
    to = [_FORMATS[s["alerts.format"]]] if s["alerts.enabled"] == "1" and s["alerts.url_enc"] else []
    to += ["by email"] if s["alerts.email"] == "1" and mailer.is_configured(mailer.mail_settings(g.db)) else []
    return _on(bool(to), listed(to))


def desk_now(desk) -> Now:
    s = desk.settings(g.db)
    if waiting := desk.waiting(g.db):
        return Now(f"{plural(waiting, 'ticket')} waiting for you", needs=True)
    if s[f"{desk.key}.enabled"] == "1":
        return Now("On")
    return Now("Connected, tickets off" if desk.credentials_saved(s) else "Not connected")


def _ticketing() -> Now:
    """Every system in one go, for the page they share."""
    used = [d for d in DESKS if d.credentials_saved(d.settings(g.db))]
    if not used:
        return Now("Not connected")
    now = [(d, desk_now(d)) for d in used]
    d, first = next(((d, n) for d, n in now if n.needs), now[0])
    return Now(f"{d.name}: {first.text[0].lower() + first.text[1:]}", first.needs)


def _documentation() -> Now:
    s = documentation.load(g.db)
    if not documentation.connected(s):
        return Now("Not connected")
    name = tools.TOOLS[s["documentation.tool"]].label
    if s["documentation.problem"]:
        return Now(f"{name} has stopped", needs=True)
    seen = {t["id"] for t in _clients()}
    on = sum(1 for tid, row in documentation.clients(g.db).items() if tid in seen and row["on_at"])
    return Now(f"{name}, on for {plural(on, 'client')}")


# -- Team -----------------------------------------------------------------------------------------------------------


def _users() -> Now:
    if not current().sees_all:  # the page leaves out who they can't see, so a count would say there are more
        return Now("")
    staff, theirs = g.db.execute(
        "SELECT COUNT(*) FILTER (WHERE role <> 'client'), COUNT(*) FILTER (WHERE role = 'client') FROM users"
        " WHERE disabled = 0"
    ).fetchone()
    clients = f", {theirs} from clients" if theirs else ""
    return Now(f"{staff} on your team{clients}")


def _sign_in() -> Now:
    s = sso.settings(g.db)
    if (e := cert_lifecycle.sign_in_expiry(s)) and e.level:
        return Now(f"Its certificate {e.when}", needs=True)
    return _on(sso.enabled(s) or sso.clients_enabled(s))


def _api() -> Now:
    used = sum(t.active for t in tokens.everyone(g.db))
    return _on(tokens.enabled(g.db), plural(used, "token"))


# -- System ---------------------------------------------------------------------------------------------------------


def _guide() -> Now:
    c = setup_guide.choice(g.db)
    return Now("Your own company" if c.company else "Looking after clients" if c.use else "Not answered yet")


def _status() -> Now:
    health = public_demo.health() if g.get("public_demo") else system_health.assess(g.db, _cfg())
    # Backups have a line of their own.
    wrong = [c for c in health.attention if c.key != "backup"]
    return Now(f"{wrong[0].label}: {wrong[0].summary}", needs=True) if wrong else Now("Working as it should")


def _real_clients() -> Now:
    still = sum(x.state == real_clients.OPEN for x in real_clients.lines(g.db, _cfg()))
    return Now(f"{plural(still, 'step')} left" if still else "Nothing left to do")


def _reach() -> Now:
    key = "" if g.get("public_demo") else reach.of(g.db, _cfg()).key
    words = {PRIVATE: "Only your own network", APPROVALS: "Only approvals from outside", INTERNET: "Anyone, to sign in"}
    return Now(words.get(key, "Not worked out"))


def _backups() -> Now:
    now = datetime.now(UTC)
    check = public_demo.backups(now)["check"] if g.get("public_demo") else system_health.check_backup(g.db, _cfg(), now)
    return Now(check.summary, needs=check.status != system_health.OK)


def _retention() -> Now:
    p = retention.load(g.db, _cfg())
    return Now(
        f"Daily for {retention.describe('keep_daily', p.keep_daily)}, "
        f"monthly {'' if p.keep_monthly is None else 'for '}{retention.describe('keep_monthly', p.keep_monthly)}"
    )


def _trouble() -> Now:
    if not g.get("public_demo") and gate.closed(_cfg().data_dir).get(gate.LOCKDOWN):
        return Now("Locked down", needs=True)
    return Now("Not locked down")


def _our_app() -> Now:
    signs = len(own_app.open_signs(g.db))
    return Now(f"{plural(signs, 'thing')} to explain" if signs else "Nothing to explain", needs=bool(signs))


def _keys() -> Now:
    if started := key_checklist.current(g.db):
        left = sum(x.state == "open" for x in key_checklist.lines(g.db, started))
        return Now(f"Under way, {plural(left, 'key')} left", needs=True)
    past = key_checklist.past(g.db, 1)
    return Now(f"Last finished {day(past[0]['finished_at'])}" if past else "Never done here")


def _updates() -> Now:
    newer = None if g.get("public_demo") else updates.available(g.db)
    if newer:
        return Now(f"{newer.version} is out", needs=True)
    seen = g.get("public_demo") or updates.checking(g.db)
    return Now("Up to date" if seen and updates.running() else "Not checked for newer versions")


NOW: dict[str, Callable[[], Now]] = {
    "tenant_admin.clients": _client_list,
    "onboarding.index": _onboarding,
    "groups.index": lambda: _some(len(tenant_groups.all_groups(g.db)), "group"),
    "standards.index": lambda: _some(len(standards.every(g.db)), "standard"),
    "own_checks.index": lambda: _some(len(own_checks.every(g.db)), "check"),
    "client_portal.settings": _portal,
    "share.settings": _share,
    "admin.connections": _connections,
    "data_collection.settings": _daytime,
    "extra_data.settings": _extra,
    "audit_addon.settings": lambda: _on(addon.enabled(g.db)),
    "defender_app.settings": _defender,
    "domain_lookups.settings": lambda: _on(domain_lookups.enabled(g.db)),
    "branding.settings": _branding,
    "stationery.settings": lambda: Now("Your own" if _saved(stationery.KEY) else "Office Sentry's own"),
    "reports.prices": _prices,
    "seats.settings": _seats,
    "standard_answers.index": _answers,
    "views.defaults_page": lambda: _some(len(defaults.every(g.db)), "report", "None set"),
    "email.settings": _email,
    "alerts.settings": _alerts,
    "ticketing.index": _ticketing,
    "documentation.settings": _documentation,
    "admin.users": _users,
    "roles.index": lambda: _some(len(roles.all_roles(g.db)), "role"),
    "sso.settings_page": _sign_in,
    "api_pages.settings": _api,
    "assistant_pages.settings": lambda: _on(tokens.assistants_enabled(g.db)),
    "activity.index": lambda: Now(
        f"Kept {'' if (kept := retention.load(g.db, _cfg()).audit_days) is None else 'for '}"
        f"{retention.describe('audit_days', kept)}"
    ),
    "setup_guide.index": _guide,
    "system.status": _status,
    "real_clients.index": _real_clients,
    "reach.index": _reach,
    "backups.index": _backups,
    "retention.settings": _retention,
    "trouble.index": _trouble,
    "own_app.index": _our_app,
    "key_checklist.index": _keys,
    "updates.index": _updates,
    **{d.endpoint: (lambda d=d: desk_now(d)) for d in DESKS},
}


def of(endpoint: str) -> Now:
    """How the page at ``endpoint`` is set. The caller has made sure the person may open it. Once a request."""
    kept = g.setdefault("settings_now", {})
    if endpoint not in kept:
        try:
            kept[endpoint] = NOW[endpoint]() if endpoint in NOW else Now("")
        except Exception as exc:  # one setting that can't be read never takes the page with all of them away
            if is_locked(exc):  # the whole portal is waiting, which has a page of its own
                raise
            log.exception("Working out how %s is set failed", endpoint)
            kept[endpoint] = UNREAD
    return kept[endpoint]
