"""Microsoft's own outages, open now, in words for whoever answers the phone: "Microsoft is having trouble delivering
mail, since 23 December" (pages through ``web/outages.py``).

An outage is an open **incident** in what the Service health report shows (``collectors/service_health.py``), so the
two never disagree; Microsoft's advisories, which affect some people or features and are nearly always there, stay on
the report. Microsoft gives an incident the same ID at every client it affects, so ``across`` makes it one line however
many clients that is.

What was last read more than ``FRESH`` ago isn't said to be happening now. A client that wasn't read since, or hasn't
approved the permission, is counted as not checked, never as fine.

Everyone on the team may see this for the clients they're granted, also without the report. So it only ever gives the
incident itself, and nothing else the report holds.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from . import capabilities, day_pictures, formatting, store
from .collectors.service_health import SUMMARY
from .devices import parse_ts
from .snapshot import TenantSnapshot

COLLECTOR = "service_health"
FRESH = timedelta(hours=36)  # as everywhere else: a night missed, and some

EXCHANGE, TEAMS, SHAREPOINT, OFFICE, EVERYONE = "exchange", "teams", "sharepoint", "office", "everyone"
# Microsoft's names for its services (lower case): what people call each one, and who uses it (``used_by``). One that
# isn't here goes by Microsoft's name, and isn't shown on a person's page, since we can't tell whether they use it.
SERVICES = {
    "exchange online": ("email", EXCHANGE),
    "microsoft teams": ("Teams", TEAMS),
    "sharepoint online": ("SharePoint", SHAREPOINT),
    "onedrive for business": ("OneDrive", SHAREPOINT),
    "microsoft 365 apps": ("the Office apps", OFFICE),
    "microsoft 365 for the web": ("Office on the web", OFFICE),
    "office for the web": ("Office on the web", OFFICE),
    "microsoft entra": ("Microsoft Entra, which people sign in with", EVERYONE),
    "azure active directory": ("Microsoft Entra, which people sign in with", EVERYONE),
    "microsoft 365 suite": ("Microsoft 365", EVERYONE),
}
# The service plans in a licence that give someone Teams or the Office apps, by Microsoft's names for them.
# ``capabilities`` knows those for mailboxes and for SharePoint and OneDrive.
PLANS = {
    TEAMS: re.compile(r"TEAMS(\d|_|$)", re.I),
    OFFICE: re.compile(r"OFFICESUBSCRIPTION|OFFICE_(BUSINESS|PRO|PROPLUS)|SHAREPOINTWAC", re.I),
}


@dataclass(frozen=True)
class Client:
    tenant: dict
    read_at: datetime  # when Microsoft was last asked


@dataclass
class Outage:
    id: str
    service: str
    feature: str
    title: str
    impact: str
    since: datetime | None
    updated: datetime | None  # when Microsoft last wrote about it
    clients: list[Client] = field(default_factory=list)

    @property
    def trouble(self) -> str:
        """ "delivering mail", "with Teams"."""
        name = self.service.lower()
        if name == "exchange online" and "deliver" in self.feature.lower():  # "E-Mail timely delivery"
            return "delivering mail"
        return f"with {SERVICES[name][0] if name in SERVICES else self.service or 'Microsoft 365'}"

    def sentence(self, now: datetime | None = None) -> str:
        started = _since(self.since, now or datetime.now(UTC))
        return f"Microsoft is having trouble {self.trouble}{f', since {started}' if started else ''}"


@dataclass
class Across:
    """What's open at the clients asked about."""

    outages: list[Outage] = field(default_factory=list)  # the one at most clients first, then the newest
    unchecked: list[dict] = field(default_factory=list)  # the clients we can't say it of


def _since(at: datetime | None, now: datetime) -> str:
    """ "23 December", with its year when that's another one, or "09:40 today", in the install's zone and style."""
    if at is None or at > now:
        return ""
    show = formatting.current()
    local, today = at.astimezone(show.tz), now.astimezone(show.tz)
    if local.date() == today.date():
        return f"{formatting.clock(local)} today"
    if show.style == "iso":
        return local.date().isoformat()
    year = "" if local.year == today.year else f"{',' if show.style == 'us' else ''} {local.year}"
    return f"{local:%B} {local.day}{year}" if show.style == "us" else f"{local.day} {local:%B}{year}"


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _outage(issue: dict) -> Outage:
    impact = _text(issue.get("impact"))
    return Outage(
        str(issue.get("_id")),
        _text(issue.get("service")),
        _text(issue.get("feature")),
        _text(issue.get("title")),
        f"{impact.rstrip()}…" if len(impact) >= SUMMARY else impact,
        parse_ts(issue.get("start")),
        parse_ts(issue.get("updated")),
    )


def _read(conn, tenant_id: int, now: datetime) -> tuple[list[Outage], datetime] | None:
    """A client's open incidents and when they were read, or None when that isn't known. It asks for this one data
    source only, since a page over every client asks for each of them."""
    run = store.latest_run(conn, tenant_id, COLLECTOR)
    if run is None:
        return None
    runs = {COLLECTOR: run}
    read_at = parse_ts(day_pictures.reads(conn, tenant_id, runs).get(COLLECTOR) or run["finished_at"])
    if read_at is None or now - read_at > FRESH:
        return None
    if picture := day_pictures.of(conn, tenant_id, runs).get(COLLECTOR):
        status, issues = (picture.objects.get(k, []) for k in ("service_health_status", "service_issue"))
    else:
        status, issues = (store.run_objects(conn, run["id"], k) for k in ("service_health_status", "service_issue"))
    parts = status[0].get("parts") if status else None
    if not isinstance(parts, dict) or parts.get("issues") != "read":
        return None
    return [_outage(i) for i in issues if i.get("classification") == "incident" and not i.get("resolved")], read_at


def _newest(outage: Outage) -> float:
    return -outage.since.timestamp() if outage.since else 0


def across(conn, tenants: Iterable, now: datetime | None = None) -> Across:
    """What's open at ``tenants``, which must be ones the reader is granted. Paused and archived ones are left out."""
    now = now or datetime.now(UTC)
    found: dict[str, Outage] = {}
    out = Across()
    for t in tenants:
        if not t["enabled"] or t["archived_at"]:
            continue
        read = _read(conn, t["id"], now)
        if read is None:
            out.unchecked.append(dict(t))
            continue
        for outage in read[0]:
            known = found.setdefault(outage.id, outage)
            if outage.updated and (known.updated is None or outage.updated > known.updated):
                outage.clients = known.clients  # this client was read since Microsoft wrote more about it
                known = found[outage.id] = outage
            known.clients.append(Client(dict(t), read[1]))
    out.outages = sorted(found.values(), key=lambda o: (-len(o.clients), _newest(o), o.id))
    return out


def at_client(conn, tenant, now: datetime | None = None) -> list[Outage]:
    """What's open at one client, the newest first."""
    return across(conn, [tenant], now).outages


def for_person(conn, tenant, user: dict, now: datetime | None = None) -> list[Outage]:
    """What's open at a person's client in something they use. ``user`` is their account as collected."""
    open_now = at_client(conn, tenant, now)
    if not open_now:
        return []
    snap = TenantSnapshot(conn, tenant)
    return [
        o for o in open_now if o.service.lower() in SERVICES and used_by(snap, user, SERVICES[o.service.lower()][1])
    ]


def used_by(snap: TenantSnapshot, user: dict, what: str) -> bool:
    """Whether someone has a service, by their licences, or for email by having a mailbox: a shared one needs no
    licence. Yes when their licences aren't known, since a line too many costs less than an hour's troubleshooting."""
    if what == EVERYONE:
        return True
    ids, skus = user.get("skuIds"), {s.get("skuId"): s for s in snap.objects("tenant_profile", "subscribed_sku") or []}
    if not isinstance(ids, list) or any(i not in skus for i in ids):
        return True
    plans = [_text(p.get("servicePlanName")) for i in ids for p in skus[i].get("servicePlans") or []]
    if what in PLANS:
        return any(PLANS[what].match(p) for p in plans)
    if any(capabilities.capability_of(p) == what for p in plans):
        return True
    names = {_text(user.get(k)).lower() for k in ("_id", "userPrincipalName", "mail")} - {""}
    return what == EXCHANGE and any(
        _text(box.get(k)).lower() in names
        for box in snap.objects("mailboxes", "mailbox") or []
        for k in ("ExternalDirectoryObjectId", "UserPrincipalName", "PrimarySmtpAddress")
    )
