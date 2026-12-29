"""Coming up: what will become a problem in the next 90 days, across tenants.

Built from stored data only (nothing here calls Microsoft), for the Coming up page
(``web/upcoming.py``, ``/upcoming``) and the weekly Coming up email (a digest
schedule whose ``reports`` is ``["upcoming"]``, see ``delivery.build_upcoming_email``).
Each item is sorted into a window by how long is left and by what happens if it's missed (``Item.window``): act now
(it has stopped working, or does by tomorrow), this week, this month or later. Every page, the office board and the
emails use those words, and only the first two are on Today.

* **Subscriptions**: renewals, trials ending, and subscriptions in their grace period, suspended or locked
  (``Item.lapsing``). One that people have been cut off from needs someone now; the others go by their date.
* **App secrets and certificates** on the client tenant's app registrations,
  including any that expired in the last 30 days.
* **Single sign-on certificates**: the one behind each app people sign in to through SAML, the same way.
* **Office Sentry's own certificates** (``cert_lifecycle``): each app connection's
  and the mail app's. Only for admins and the MSP team's email.
* **Text and voice codes ending** (``phone_codes``): people with no other second factor when Microsoft stops
  sending them, one item for each of its dates.
* **Microsoft deadlines** (``deadlines``): what Microsoft switches off, where something at the client depends on it or
  somebody has to look. The text and voice codes are the line above.
* **Apple certificates and tokens** in Intune: the push certificate, app purchase tokens and enrolment tokens.
* **Domain names** running out, or that need someone now (``domain_names``), while lookups are switched on. One whose
  registry gives no date isn't listed: the client's *Domain names* report says so.
* **Mailboxes near their quota**: at 90% of the send limit now, or forecast to
  reach it from their growth since a collection two to eight weeks earlier. A full one can't send, so it's for now;
  the others go by the day they're forecast to fill.
* **DMARC still at p=none**: no date of its own, so listed under "No date" with
  how long it has been monitor-only.
* **Accepted risks** whose review date comes up, after which they count again.
* **People leaving** (``leaving.py``), by the last day the team was told: what they leave behind, and from the day
  after, whether they can still sign in. Only for a caller that says who may see it (``leavers``).

What a finding says too is left out once somebody accepts that finding as a risk (``Item.finding``): it's one decision.

Paused and archived tenants are left out, as in the tenant digest. Callers pass
only the tenants the person may see (``access.visible_tenants``).
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta

from . import (
    cert_lifecycle,
    deadlines,
    dnscheck,
    domain_lookups,
    domain_names,
    enrolment,
    leaving,
    mailer,
    our_name,
    phone_codes,
    state_history,
    store,
)
from .app_access import sign_on_certificates
from .checks import PROBLEM_NAMES
from .devices import parse_ts
from .findings import name_of, said
from .licences import cut_off, is_free, lapsing_severity, sku_name
from .reports import auth_methods, precomputed, views
from .reports.data_reports import DataReport, Rows, Section, Tile, UserLink, user_path
from .reports.profile import leavers as leaver_checklist
from .reports.profile import left_behind
from .reports.subscriptions import WHAT_HAPPENS
from .snapshot import TenantSnapshot
from .text import day, listed, plural, verb

log = logging.getLogger(__name__)

KEY = "upcoming"
KIND = "upcoming"  # the summary_cache kind
TITLE = "Coming up"
DESCRIPTION = (
    "What will need doing in the next 90 days across your clients: renewals and trials, expiring app "
    "secrets and certificates, single sign-on certificates, domain names, Apple certificates and tokens in Intune, "
    "people whose text or voice codes end, what Microsoft is switching off, teams and groups about to expire, "
    "mailboxes filling up, DMARC still at p=none and accepted risks due for review."
)
HORIZON = 90  # days ahead
EXPIRED_DAYS = 30  # app credentials that expired this recently are still listed
QUOTA_NEAR = 0.9  # a mailbox at this share of its send limit is listed, whatever its growth
BASELINE_DAYS = (14, 56)  # the growth forecast compares with a collection this many days old

# Windows, in the order the page and email show them.
# ``views.RENAMED_VALUES`` keeps links and saved views from before 2.22 working, whose windows had other names.
NOW, DAYS_7, DAYS_30, LATER, NO_DATE = "Act now", "This week", "This month", "Later", "No date"
WINDOWS = (NOW, DAYS_7, DAYS_30, LATER, NO_DATE)
_UNTIL = ((1, NOW), (7, DAYS_7), (30, DAYS_30))  # the most days left for each. What stops tomorrow is done today

# Item types, as the Type column and the email show them.
SUBSCRIPTION = "Subscription"
TRIAL = "Trial"
APP_KEY_TYPE = "App secret"  # (named so the linter doesn't take the label for a password)
APP_CERTIFICATE = "App certificate"
SIGN_ON = "Single sign-on certificate"
OUR_CERTIFICATE = "Office Sentry certificate"
QUOTA = "Mailbox quota"
GROUP = "Team or group expiry"
DMARC = "DMARC"
RISK = "Accepted risk"
CODES = "Text and voice codes"
MICROSOFT = "Microsoft deadline"
APPLE = "Apple certificate or token"
DOMAIN = "Domain name"
LEAVER = leaving.KIND
APPLE_PART = "Apple certificates and tokens"
LEAVERS_PART = "People leaving"
TYPES = (
    OUR_CERTIFICATE,
    LEAVER,
    DOMAIN,
    SUBSCRIPTION,
    TRIAL,
    APP_KEY_TYPE,
    APP_CERTIFICATE,
    SIGN_ON,
    APPLE,
    CODES,
    MICROSOFT,
    GROUP,
    QUOTA,
    DMARC,
    RISK,
)

SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
TO_CHECK = "Check this one: "  # how a deadline only a person can check starts
NOT_CHECKED = "Not checked: "  # and one nobody could look for (change_plan.py)
LAPSING = {"Warning": "Grace period", "Suspended": "Suspended", "LockedOut": "Locked out"}
_ISO = "%Y-%m-%dT%H:%M:%SZ"


@dataclass
class Item:
    tenant: dict | None  # None for Office Sentry's own certificates
    type: str
    title: str
    detail: str  # what happens, or what to do, in words
    due: date | None
    days: int | None  # until due; negative once it has passed
    severity: str  # high, medium or low
    rush: str = ""  # the window it belongs in, when its date alone doesn't say (already stopped, no date)
    href: str = ""  # a path in the portal to see or fix it
    check: str = ""  # the check it's about, by key, so a client's copy can leave it out
    ref: str = ""  # Microsoft's id for it, or whatever else stays the same while its title and date move
    finding: str = ""  # the finding about the same thing (``findings.name_of``), open or not: one job (``jobs.py``)
    lapsing: bool = False  # a subscription in its grace period, suspended or locked out: a decision, not a renewal

    @property
    def key(self) -> str:
        """What a hand-off, a date or a snooze is kept under (``item_states.py``)."""
        return f"due:{self.type}:{self.ref or self.title}"

    @property
    def place(self) -> str:
        """Its client and key together; empty for Office Sentry's own certificates, which nobody is handed."""
        return f"{self.tenant['id']}|{self.key}" if self.tenant else ""

    @property
    def for_staff(self) -> bool:
        """Something for the MSP's staff to look at, which says nothing to the client yet."""
        return self.type == MICROSOFT and self.detail.startswith(TO_CHECK)

    @property
    def window(self) -> str:
        """How soon it needs someone. "Act now" is for what has stopped, or stops by tomorrow, so everything under it is
        worth doing today."""
        if self.rush:
            return self.rush
        if self.days is None:
            return NO_DATE
        by_date = next((window for most, window in _UNTIL if self.days <= most), LATER)
        return max(by_date, self._soonest, key=WINDOWS.index)

    @property
    def _soonest(self) -> str:
        """The most urgent it can be, by what happens if it's missed."""
        if self.severity == "low":
            return DAYS_30  # nothing stops: a secret that's been replaced, a trial nobody uses
        if self.type == RISK or self.detail.startswith((TO_CHECK, NOT_CHECKED)):
            return DAYS_7  # a risk counts as a finding again, and nobody knows that the other two matter here
        return NOW

    @property
    def when(self) -> str:
        """'in 12 days', 'today', 'tomorrow', '3 days ago', or '' without a date."""
        if self.days is None:
            return ""
        if self.days < 0:
            return f"{plural(-self.days, 'day')} ago"
        return {0: "today", 1: "tomorrow"}.get(self.days, f"in {plural(self.days, 'day')}")

    @property
    def tenant_name(self) -> str:
        return self.tenant["name"] if self.tenant else "Office Sentry"

    @property
    def sort_key(self) -> tuple:
        return (
            WINDOWS.index(self.window),
            self.due or date.max,
            SEVERITY_RANK.get(self.severity, 3),
            self.tenant_name.lower(),
            self.title.lower(),
        )


@dataclass
class Upcoming:
    items: list[Item]
    generated_at: datetime
    tenants: int
    without: list[tuple[dict, str]] = field(default_factory=list)  # tenants a source couldn't be read for
    apple_waiting: int = 0  # tenants that haven't approved the permission Apple certificates and tokens need

    def counts(self) -> dict[str, int]:
        out = dict.fromkeys(WINDOWS, 0)
        for i in self.items:
            out[i.window] += 1
        return out

    def in_window(self, window: str) -> list[Item]:
        return [i for i in self.items if i.window == window]

    @property
    def dated(self) -> list[Item]:
        return [i for i in self.items if i.window != NO_DATE]

    @property
    def soonest(self) -> Item | None:
        """What to lead with: the first item to act on now, else the next one due."""
        return next(iter(self.dated), None)

    def by_type(self) -> list[tuple[str, int]]:
        return [(t, n) for t in TYPES if (n := sum(i.type == t for i in self.items))]


def mailboxes_full(n: int, window: str) -> str:
    """What several mailboxes are called together: only full ones are to act on now for certain."""
    return f"{plural(n, 'mailbox')} {'full or about to be' if window == NOW else 'nearly full'}"


def fold(items: list[Item]) -> list[Item]:
    """``items`` with the mailboxes nearly full as one, in the place of the first: they're one job wherever they are."""
    full = [i for i in items if i.type == QUOTA]
    if len(full) < 2:
        return items
    clients = Counter(i.tenant_name for i in full)
    first = full[0]
    together = replace(
        first,
        tenant=first.tenant if len(clients) == 1 else None,
        title=mailboxes_full(len(full), first.window),
        detail=listed([f"{name} ({n})" for name, n in clients.items()])
        if len(clients) > 1
        else listed([i.title for i in full]),
        href=first.href if len(clients) == 1 else f"/{KEY}",
        finding="",
    )
    return [together if i is first else i for i in items if i is first or i.type != QUOTA]


def _days(when: date, today: date) -> int:
    return (when - today).days


# -- Each kind of item ------------------------------------------------------------------------


def _subscriptions(snap: TenantSnapshot, tenant, today: date) -> list[Item]:
    subs = snap.objects("tenant_profile", "company_subscription") or []
    skus = {
        s.get("skuId"): s
        for s in snap.objects("tenant_profile", "subscribed_sku") or []
        if isinstance(s.get("skuId"), str)
    }
    href = f"/tenants/{tenant['id']}/data/subscriptions"
    out = []
    for s in subs:
        status = s.get("status")
        when = parse_ts(s.get("nextLifecycleDateTime"))
        sku = skus.get(s.get("skuId")) or {}
        if when is None or status not in ("Enabled", *LAPSING) or (sku and is_free(sku)):
            continue
        due = when.date()
        days = _days(due, today)
        lapsing = LAPSING.get(status)
        finding = name_of("subscriptions_lapsing", str(s["_id"])) if s.get("_id") else ""
        if not lapsing and days > HORIZON:
            continue
        if not lapsing and days < 0:
            continue  # a renewal date Microsoft hasn't moved on yet; the next collection will
        name = sku_name(s.get("skuPartNumber") or sku.get("skuPartNumber"))
        ref = str(s.get("_id") or "")
        total = s.get("totalLicenses")
        used = sku.get("consumedUnits") if isinstance(sku.get("consumedUnits"), int) else 0
        licences = f"{plural(total, 'licence')}. " if isinstance(total, int) and total else ""
        if lapsing:
            out.append(
                Item(
                    tenant,
                    SUBSCRIPTION,
                    f"{name} ({lapsing.lower()})",
                    licences + WHAT_HAPPENS[lapsing],
                    due,
                    days,
                    lapsing_severity(status, sku),
                    rush=NOW if status != "Warning" and cut_off(sku) else "",
                    href=href,
                    ref=ref,
                    finding=finding,
                    lapsing=True,
                )
            )
        elif s.get("isTrial") is True:
            in_use = f"{plural(used, 'person', 'people')} {'uses' if used == 1 else 'use'} it. " if used else ""
            severity = ("high" if days <= 30 else "medium") if used else "low"
            out.append(
                Item(
                    tenant,
                    TRIAL,
                    f"{name} trial ends",
                    in_use + WHAT_HAPPENS["Trial"],
                    due,
                    days,
                    severity,
                    href=href,
                    ref=ref,
                    finding=finding,
                )
            )
        else:
            out.append(
                Item(
                    tenant,
                    SUBSCRIPTION,
                    f"{name} renews",
                    licences + WHAT_HAPPENS["Active"],
                    due,
                    days,
                    "medium" if days <= 30 else "low",
                    href=href,
                    ref=ref,
                    finding=finding,
                )
            )
    return out


def _app_credentials(snap: TenantSnapshot, tenant, today: date) -> list[Item]:
    href = f"/tenants/{tenant['id']}/data/apps"
    out = []
    for a in snap.objects("app_consents", "application") or []:
        if str(a.get("appId") or "").lower() in snap.own_app_ids:
            continue  # Office Sentry's own app; its certificate is listed once, as ours
        creds = [c for c in a.get("credentials") or [] if isinstance(c, dict)]
        ends = [e for c in creds if (e := parse_ts(c.get("endDateTime")))]
        # Its finding is about the app, once the last of them is near: while another lasts, each is a job of its own.
        near = bool(ends) and _days(max(ends).date(), today) <= HORIZON
        finding = name_of("app_credentials", str(a["_id"])) if near and a.get("_id") else ""
        for c in creds:
            end = parse_ts(c.get("endDateTime"))
            if end is None:
                continue
            days = _days(end.date(), today)
            if days > HORIZON or days < -EXPIRED_DAYS:
                continue
            kind = APP_KEY_TYPE if c.get("type") == "secret" else APP_CERTIFICATE
            # Another credential of the same kind that lasts beyond this one usually means it's been replaced.
            later = [
                o
                for o in creds
                if o is not c
                and o.get("type") == c.get("type")
                and (e := parse_ts(o.get("endDateTime")))
                and e > end
                and _days(e.date(), today) > HORIZON
            ]
            noun = "secret" if kind == APP_KEY_TYPE else "certificate"
            label = f"“{c['displayName']}” " if isinstance(c.get("displayName"), str) and c["displayName"] else ""
            app = a.get("displayName") or a.get("appId") or a.get("_id") or "An app"
            if later:
                detail = (
                    f"A newer {noun} lasts until {day(later[0]['endDateTime'])}, so this one has probably been "
                    f"replaced. Remove it from the app registration once nothing uses it."
                )
                severity = "low"
            elif days < 0:
                detail = (
                    f"Expired. Whatever signs in with it has stopped working, unless the app is no longer used. "
                    f"Add a new {noun} in Entra, or delete the app registration."
                )
                severity = "high"
            else:
                detail = (
                    f"Anything that signs in with it stops working then. Add a new {noun} to the app "
                    "registration in Entra and update whatever uses it."
                )
                severity = "high" if days <= 30 else "medium"
            # Microsoft's key ID isn't collected; the app, the name and the date tell one from its replacement.
            ref = f"{a.get('appId') or app}:{c.get('displayName') or ''}:{end.date().isoformat()}"
            title = f"{app}: {label}{noun}"
            out.append(
                Item(tenant, kind, title, detail, end.date(), days, severity, href=href, ref=ref, finding=finding)
            )
    return out


def _sign_on(snap: TenantSnapshot, tenant, today: date) -> list[Item]:
    """The certificates apps rely on for single sign-on. Which of several is in use isn't collected, so where another
    lasts longer somebody has to look."""
    href = f"/tenants/{tenant['id']}/data/apps"
    out = []
    for sp, certificates in sign_on_certificates(snap) or []:
        if sp.get("accountEnabled") is False:
            continue  # nobody can sign in to it anyway
        app = sp.get("displayName") or sp.get("appId") or "An app"
        last = parse_ts(certificates[-1]["endDateTime"])
        for c in certificates:
            end = parse_ts(c["endDateTime"])
            days = _days(end.date(), today)
            if days > HORIZON or days < -EXPIRED_DAYS:
                continue
            if end < last:
                if days < 0:
                    continue  # replaced, and long enough ago that people would have said
                detail = (
                    f"A newer certificate lasts until {day(last.isoformat())}. Check in Entra that it has been made "
                    "active and that the app has it, or people may not be able to sign in after this date."
                )
                severity = "low"
            elif days < 0:
                detail = (
                    "Expired. Some apps refuse sign-ins from then and others carry on. Make a new certificate in "
                    "Entra and give it to the app."
                )
                severity = "medium"
            else:
                detail = (
                    "People may not be able to sign in to it after that. Make a new certificate in Entra, give it to "
                    "the app, then make it active."
                )
                severity = "high" if days <= 30 else "medium"
            ref = f"{sp.get('appId') or sp.get('_id')}:{c.get('keyId') or end.date().isoformat()}"
            title = f"{app}: single sign-on certificate"
            out.append(Item(tenant, SIGN_ON, title, detail, end.date(), days, severity, href=href, ref=ref))
    return out


def _apple(snap: TenantSnapshot, tenant, today: date) -> list[Item]:
    """Intune's links to Apple. Each lasts a year, and is only renewed when someone remembers."""
    href = f"/tenants/{tenant['id']}/data/autopilot"
    out = []
    for link in enrolment.apple_links(snap):
        end = parse_ts(link.get("expires"))
        if end is None:
            continue
        days = _days(end.date(), today)
        if days > HORIZON or days < -EXPIRED_DAYS:
            continue
        what = enrolment.APPLE[link["kind"]] + (f" “{link['name']}”" if link.get("name") else "")
        detail = f"{enrolment.APPLE_ENDS[link['kind']]}. {enrolment.renew(link)}"
        severity = "high" if days <= 30 else "medium"
        ref = str(link.get("_id") or "")
        out.append(Item(tenant, APPLE, what, detail, end.date(), days, severity, href=href, ref=ref))
    return out


def _domains(snap: TenantSnapshot, tenant, today: date) -> list[Item]:
    """Names that run out within the horizon, and those that already need someone whatever their date."""
    if not domain_lookups.shown(snap.conn, tenant):
        return []
    href = f"/tenants/{tenant['id']}/data/domain-names"
    out = []
    for row in snap.objects(domain_names.COLLECTOR, domain_names.KIND) or []:
        r = domain_names.renewal(row, today)
        if r.flag is None:
            continue
        title = {
            domain_names.ENDS: f"{row['_id']} runs out",
            domain_names.RAN_OUT: f"{row['_id']} ran out",
            domain_names.EXTENDED: f"{row['_id']} may not be paid for",
            domain_names.HELD: f"{row['_id']} is on hold",
            domain_names.NO_RECORD: f"{row['_id']} isn't registered",
            domain_names.UNKNOWN: f"{row['_id']} may have run out",
        }[r.state]
        # Only a date that's the problem is shown: the one the registry added by itself is a year away.
        dated = r.state == domain_names.ENDS or (r.days is not None and r.days < 0)
        out.append(
            Item(
                tenant,
                DOMAIN,
                title,
                r.detail,
                r.due if dated else None,
                r.days if dated else None,
                r.flag,
                # What ran out, or is on hold, has stopped or can at any time. One the registry extended still works.
                rush={domain_names.ENDS: "", domain_names.EXTENDED: DAYS_7}.get(r.state, NOW),
                href=href,
                ref=str(row["_id"]),
            )
        )
    return out


def _group_expiry(snap: TenantSnapshot, tenant, today: date) -> list[Item]:
    """Teams and Microsoft 365 groups the expiration policy deletes within the horizon. One that's used renews
    itself, so what's listed is what nobody has touched; the owners are emailed to renew it."""
    href = f"/tenants/{tenant['id']}/data/group-structure"
    out = []
    for g in snap.objects("groups", "group") or []:
        when = parse_ts(g.get("expirationDateTime"))
        if when is None:
            continue
        due = when.date()
        days = _days(due, today)
        if days > HORIZON:
            continue
        kind = "Team" if g.get("isTeam") else "Microsoft 365 group"
        count = g.get("memberCount")
        size = f" with {plural(count, 'member')}" if isinstance(count, int) else ""
        owners = [
            o.get("name") or o.get("upn") for o in g.get("owners") or [] if isinstance(o, dict) and o.get("enabled")
        ]
        owners = [o for o in owners if o]
        if owners:
            who = f"{', '.join(owners[:3])}{' and others' if len(owners) > 3 else ''} can renew it"
            severity = "medium" if days <= 30 else "low"
        elif g.get("examined"):
            who = "No owner can sign in to renew it"
            severity = "high" if days <= 30 else "medium"
        else:
            who = "Its owners are emailed to renew it"
            severity = "medium" if days <= 30 else "low"
        detail = f"{kind}{size}. {who}; otherwise it's deleted, and can be restored for 30 days."
        name = g.get("displayName") or str(g.get("_id"))
        ref = str(g.get("_id") or "")
        out.append(Item(tenant, GROUP, f"{name} expires", detail, due, days, severity, href=href, ref=ref))
    return out


def _phone_codes(snap: TenantSnapshot, tenant, today: date) -> list[Item]:
    """People who can only use a text or call when Microsoft stops sending them. Listed for a month after the
    date too: whoever is left is stopped at sign-in."""
    out = []
    found = phone_codes.people(snap) or []
    for when in phone_codes.DATES:
        n = sum(p.ends == when for p in found)
        days = _days(when, today)
        if not n or days > HORIZON or days < -EXPIRED_DAYS:
            continue
        detail = (
            f"Microsoft {'stopped' if days < 0 else 'stops'} sending these codes on {day(when.isoformat())}. From then "
            "they have to register a passkey before they can sign in, so set up a passkey or the Authenticator app "
            f"first. {phone_codes.PROVIDER}"
        )
        title = f"{plural(n, 'person', 'people')} with only a text or voice code"
        view = views.View({(views.slug(auth_methods.CODES), views.slug(auth_methods.CODES_END)): [when.isoformat()]})
        href = views.link(  # the report's own table, on the same people
            f"/tenants/{tenant['id']}/data/auth-methods", view, views.anchor(views.slug(auth_methods.CODES))
        )
        severity = "high" if days <= 30 else "medium"
        out.append(Item(tenant, CODES, title, detail, when, days, severity, href=href, ref=when.isoformat()))
    return out


def _deadlines(snap: TenantSnapshot, tenant, now: datetime, today: date) -> list[Item]:
    """What Microsoft switches off that something here depends on, or that somebody has to check. One that couldn't be
    checked isn't listed: the Microsoft deadlines report says which and why. Text and voice codes have their own."""
    href = f"/tenants/{tenant['id']}/data/microsoft-deadlines"
    out = []
    for r in deadlines.check(snap, now, without=("text-codes", "text-codes-later")):
        ends, days = r.deadline, _days(r.deadline.when, today)
        if r.state not in (deadlines.AFFECTED, deadlines.CHECK) or days > HORIZON or days < -EXPIRED_DAYS:
            continue
        here = r.match.summary if r.state == deadlines.AFFECTED else f"{TO_CHECK}{r.match.summary}"
        said = f" Microsoft's date: {ends.said}." if ends.said else ""
        detail = f"{here}. {ends.stops}{said}"
        severity = deadlines.severity(r.state, days)
        out.append(Item(tenant, MICROSOFT, ends.title, detail, ends.when, days, severity, href=href, ref=ends.ref))
    return out


def _gb(n: float) -> str:
    return f"{n / 1024**3:.1f} GB"


def _baseline(conn, tenant_id: int, latest: datetime) -> tuple[dict[str, int], datetime] | None:
    """Mailbox sizes from a collection two to eight weeks before the ``latest`` one (the oldest such), for the
    growth forecast."""
    newest, oldest = ((latest - timedelta(days=d)).strftime(_ISO) for d in BASELINE_DAYS)
    run = conn.execute(
        "SELECT id, finished_at FROM runs WHERE tenant_id = ? AND collector = 'mailbox_usage'"
        " AND status IN ('succeeded', 'partial') AND finished_at BETWEEN ? AND ?"
        " ORDER BY finished_at, id LIMIT 1",
        (tenant_id, oldest, newest),
    ).fetchone()
    when = parse_ts(run["finished_at"]) if run else None
    if when is None:
        return None
    sizes = {
        m["_id"]: m["totalBytes"]
        for m in store.run_objects(conn, run["id"], "mailbox_size")
        if isinstance(m.get("totalBytes"), int)
    }
    return (sizes, when) if sizes else None


def _mailboxes(snap: TenantSnapshot, tenant, today: date) -> list[Item]:
    rows = snap.objects("mailbox_usage", "mailbox_size") or []
    if not rows:
        return []
    latest = parse_ts(snap.runs["mailbox_usage"]["finished_at"])
    base = _baseline(snap.conn, tenant["id"], latest) if latest else None
    href = f"/tenants/{tenant['id']}/data/mailbox-size"
    out = []
    for m in rows:
        used, quota = m.get("totalBytes"), m.get("sendQuotaBytes")
        if not isinstance(used, int) or not isinstance(quota, int) or quota <= 0:
            continue  # unlimited, or not read
        name = m.get("mailbox") if isinstance(m.get("mailbox"), str) and m.get("mailbox") else m["_id"]
        finding = name_of("mailbox_quota", str(m.get("mailboxId") or m["_id"]))
        share = used / quota
        sizes = f"{_gb(used)} of {_gb(quota)} ({share:.0%})"
        if share >= 1:
            out.append(
                Item(
                    tenant,
                    QUOTA,
                    f"{name} is full",
                    f"{sizes}. It can't send mail until it's cleaned up "
                    "or given more room (an archive, or a bigger licence).",
                    None,
                    None,
                    "high",
                    rush=NOW,
                    href=href,
                    ref=str(m["_id"]),
                    finding=finding,
                )
            )
            continue
        rate = None
        if base:
            before, then = base
            elapsed = (latest - then).total_seconds() / 86400
            grown = used - before.get(m["_id"], used)
            if grown > 0 and elapsed >= 1:
                rate = grown / elapsed
        full = int((quota - used) / rate) if rate else None
        if share >= QUOTA_NEAR:
            due = today + timedelta(days=full) if full is not None and full <= HORIZON else None
            out.append(
                Item(
                    tenant,
                    QUOTA,
                    f"{name} is nearly full",
                    f"{sizes}."
                    + (f" At its current growth it's full around {day(due.isoformat())}." if due else "")
                    + " It stops sending mail when it's full: turn on its archive or clean it up.",
                    due,
                    _days(due, today) if due else None,
                    "high" if due and full <= 30 else "medium",
                    # Without a day it fills up: it's hardly growing, or nobody knows yet, which is worth a look.
                    rush="" if due else LATER if base and m["_id"] in base[0] else DAYS_30,
                    href=href,
                    ref=str(m["_id"]),
                    finding=finding,
                )
            )
        elif full is not None and full <= HORIZON:
            due = today + timedelta(days=full)
            out.append(
                Item(
                    tenant,
                    QUOTA,
                    f"{name} fills up",
                    f"{sizes}, growing about {_gb(rate * 30)} a month. It stops sending mail when it's "
                    "full: turn on its archive or clean it up before then.",
                    due,
                    full,
                    "medium" if full <= 30 else "low",
                    href=href,
                    ref=str(m["_id"]),
                    finding=finding,
                )
            )
    return out


def _monitor_only_since(conn, tenant_id: int, domain: str) -> tuple[str | None, bool]:
    """When Office Sentry first saw the domain's DMARC policy as none, going back without a break, and whether it
    saw a different one, or no record, before that. False means it was already monitor-only at the first look, so
    the real date is earlier. The finding's own date won't do: it opens when the domain has no record at all."""
    since = None
    for at, row in reversed(state_history.object_copies(conn, tenant_id, "domain_health", "domain", domain)):
        h = dnscheck.DomainHealth.from_dict(row)
        if h.dmarc_policy == "none":
            since = at
        elif "DMARC" not in h.failed:  # a lookup that failed says nothing either way
            return since, True
    return since, False


def _monitor_only(snap: TenantSnapshot, tenant) -> list[tuple[str, str | None, bool]]:
    """Each domain that sends mail with DMARC at none, and since when (``_monitor_only_since``)."""
    found = [dnscheck.DomainHealth.from_dict(row) for row in snap.objects("domain_health", "domain") or []]
    return [
        (h.domain, *_monitor_only_since(snap.conn, tenant["id"], h.domain))
        for h in found
        if h.sends_mail and h.dmarc_policy == "none"
    ]


def _dmarc(tenant, now: datetime, domains) -> list[Item]:
    """What to say of the domains ``_monitor_only`` found."""
    href = f"/tenants/{tenant['id']}/data/domains"
    out = []
    for domain, seen, changed in domains:
        start = parse_ts(seen)
        detail = "Monitor-only: spoofed mail from the domain is still delivered."
        if start:
            detail = (
                f"Monitor-only since {'' if changed else 'at least '}{day(seen)} "
                f"({plural((now.date() - start.date()).days, 'day')}): "
                "spoofed mail from the domain is still delivered."
            )
        out.append(
            Item(
                tenant,
                DMARC,
                f"{domain} DMARC is p=none",
                detail + " Check the DMARC reports, then move to p=quarantine and later p=reject.",
                None,
                None,
                "medium",
                href=href,
                ref=domain,
                finding=name_of("dmarc_policy", f"{domain}:DMARC"),
            )
        )
    return out


def risks_to_review(conn, tenant_ids: Iterable[int], now: datetime) -> list:
    """The accepted risks whose review is listed: those still accepted, with a date in the next 90 days."""
    ids = tuple(tenant_ids)
    return conn.execute(
        f"SELECT * FROM findings WHERE tenant_id IN ({','.join('?' * len(ids))}) AND resolved_at IS NULL"
        " AND accepted_at IS NOT NULL AND accepted_until > ? AND accepted_until < ? ORDER BY accepted_until",
        (*ids, now.strftime(_ISO), (now + timedelta(days=HORIZON + 1)).strftime(_ISO)),
    ).fetchall()


def _accepted_risks(conn, tenant, now: datetime, today: date) -> list[Item]:
    href = f"/tenants/{tenant['id']}/findings"
    out, who = [], our_name.ours(conn)  # reviews have this too
    for f in risks_to_review(conn, [tenant["id"]], now):
        due = parse_ts(f["accepted_until"])
        if due is None:
            continue
        days = _days(due.date(), today)
        out.append(
            Item(
                tenant,
                RISK,
                # What was found is for who opens findings, and not everyone who sees this list does.
                f"{said(f['rule_key'], f['subject'], None)} (check: {PROBLEM_NAMES.get(f['rule_key'], f['rule_key'])})",
                f"Accepted by {who}. Review it by then: after that it counts as an open finding again.",
                due.date(),
                days,
                "medium" if days <= 30 else "low",
                href=href,
                check=f["rule_key"],
                ref=str(f["id"]),
            )
        )
    return out


def _our_certificates(conn, now: datetime, today: date) -> list[Item]:
    found = [
        cert_lifecycle.connection_expiry(c, now) for c in store.list_connections(conn, kind=None) if c["client_id"]
    ]
    found.append(cert_lifecycle.mail_expiry(mailer.mail_settings(conn), now))
    out = []
    for e in found:
        if e is None or e.days > HORIZON:
            continue
        end = parse_ts(e.not_after)
        due = end.date() if end else today + timedelta(days=e.days)
        what = "The mail app's certificate" if e.kind == "mail" else f"The {e.name} certificate"
        href = "/admin/email" if e.kind == "mail" else f"/admin/connections#conn-{e.id}"
        out.append(
            Item(
                None,
                OUR_CERTIFICATE,
                what,
                f"{e.consequence} {cert_lifecycle.fix_steps(e)}",
                due,
                _days(due, today),
                "high" if e.days <= 30 else "medium",
                href=href,
            )
        )
    return out


def _accounts_leaving(snap: TenantSnapshot, now: datetime) -> dict[str, list]:
    """For each person with a leaving date whose account is there: their name, whether they can sign in, and what they'd
    leave behind if they can."""
    rows = leaving.of_client(snap.conn, snap.tenant["id"])
    people = {u["_id"]: u for u in snap.objects("users", "user") or []} if rows else {}
    stored = leaver_checklist.Stored(snap, now)
    out = {}
    for user in filter(None, (people.get(w.user_id) for w in rows)):
        enabled = user.get("accountEnabled")
        name = user.get("displayName") or user.get("userPrincipalName") or "Somebody with no name"
        behind = left_behind.summary(user, stored, now) if enabled is not False else ""
        out[user["_id"]] = [name, enabled, behind]
    return out


def _leavers(snap: TenantSnapshot, tenant, now: datetime, accounts: dict[str, list]) -> list[Item]:
    """People who are leaving, until their account is closed. ``accounts`` is what ``_accounts_leaving`` found."""
    rows = leaving.of_client(snap.conn, tenant["id"])
    if not rows:
        return []
    run, began, today = snap.runs.get("users"), leaving.read_began(snap), leaving.local_day(now)
    whole = run is not None and run["status"] == "succeeded"
    out = []
    for w in rows:
        name, enabled, behind = accounts.get(w.user_id) or ["Somebody", None, ""]
        stands = leaving.state(w.last_day, enabled, w.user_id in accounts, began, whole, now)
        days = _days(w.last_day, today)
        if stands in (leaving.CLOSED, leaving.GONE) or days > HORIZON:
            continue
        severity = "medium" if days <= 7 else "low"
        if stands == leaving.LEAVING:
            title, detail = f"{name} leaves", behind
        elif stands == leaving.OPEN:
            title, severity = f"{name} has left and can still sign in", "high"
            detail = f"Block sign-in in the Microsoft 365 admin centre. {behind}"
        else:
            title = f"{name} has left"
            detail = f"Whether they can still sign in isn't known until the client's accounts are read again. {behind}"
        href = f"{user_path(tenant['id'], w.user_id)}#leaving"
        out.append(Item(tenant, LEAVER, title, detail.strip(), w.last_day, days, severity, href=href, ref=w.user_id))
    return out


# What each client's collections say, for the day it is: kept with the other precomputed rows, since the people
# with only a text or voice code are found by reading every account.
COLLECTED = (
    ("Subscriptions", lambda snap, t, now, today: _subscriptions(snap, t, today)),
    ("App secrets and certificates", lambda snap, t, now, today: _app_credentials(snap, t, today)),
    ("Single sign-on certificates", lambda snap, t, now, today: _sign_on(snap, t, today)),
    (APPLE_PART, lambda snap, t, now, today: _apple(snap, t, today)),
    ("Domain names", lambda snap, t, now, today: _domains(snap, t, today)),
    ("Teams and groups expiring", lambda snap, t, now, today: _group_expiry(snap, t, today)),
    ("Text and voice codes", lambda snap, t, now, today: _phone_codes(snap, t, today)),
    ("Microsoft deadlines", lambda snap, t, now, today: _deadlines(snap, t, now, today)),
    ("Mailbox quotas", lambda snap, t, now, today: _mailboxes(snap, t, today)),
)
# Kept with them, not shown as it is: finding when a domain's policy was first seen as none reads its whole history.
MONITOR_ONLY = ((DMARC, lambda snap, t, now, today: _monitor_only(snap, t)),)
# What also reads the findings, which people accept and the worker syncs at any time. ``domains`` is what
# ``MONITOR_ONLY`` found.
LIVE = (
    (DMARC, lambda conn, t, now, today, domains: _dmarc(t, now, domains)),
    ("Accepted risks", lambda conn, t, now, today, domains: _accepted_risks(conn, t, now, today)),
)


def _stored(items: list[Item]) -> list[list]:
    """``items`` as ``summary_cache`` keeps them: without the client, whose row it is."""
    return [
        [i.type, i.title, i.detail, i.due and i.due.isoformat(), i.days, i.severity, i.rush, i.href]
        + [i.ref, i.finding, i.lapsing]
        for i in items
    ]


def _restored(tenant: dict, rows: list[list]) -> list[Item]:
    return [
        Item(
            tenant, kind, title, detail, due and date.fromisoformat(due), *rest, ref=ref, finding=same, lapsing=lapsing
        )
        for kind, title, detail, due, *rest, ref, same, lapsing in rows
    ]


def _read_leaving(snap: TenantSnapshot, now: datetime) -> dict[str, list] | None:
    """``_accounts_leaving``, or None when it can't be worked out."""
    try:
        return _accounts_leaving(snap, now)
    except Exception:
        log.exception("Coming up: who is leaving tenant %s couldn't be read", snap.tenant["id"])
        return None


def _undecided(conn, tenant, items: list[Item], now: datetime) -> list[Item]:
    """``items`` without those whose finding somebody accepted as it is: its review date, if any, is listed instead."""
    if not any(i.finding for i in items):
        return items
    accepted = {
        name_of(r["rule_key"], r["object_id"])
        for r in conn.execute(
            "SELECT rule_key, object_id FROM findings WHERE tenant_id = ? AND resolved_at IS NULL"
            " AND accepted_at IS NOT NULL AND (accepted_until IS NULL OR accepted_until > ?)",
            (tenant["id"], now.strftime(_ISO)),
        )
    }
    return [i for i in items if i.finding not in accepted]


def collect(
    conn,
    tenants,
    now: datetime | None = None,
    *,
    ours: bool = False,
    rebuild: bool = False,
    snap: TenantSnapshot | None = None,
    leavers: Callable[[int], bool] | None = None,
) -> Upcoming:
    """Everything coming up for ``tenants`` (paused and archived ones are left out), soonest first.

    ``ours`` adds Office Sentry's own certificates (admins and the MSP team only). A part that fails on one
    tenant's data is left out for that tenant and named in ``without``, so one bad snapshot never hides the rest.

    Without ``now`` (the pages), what a client's collections say (``COLLECTED``) comes from its stored row
    (``precomputed``) while that's current, and is built and stored when it isn't (always, with ``rebuild``).
    ``snap`` is the one client's snapshot, when the caller has read it. ``leavers`` says on which clients, by ID,
    whoever it's for may see that somebody is leaving (``leaving.NEEDS``): without it nobody is listed, so an email, a
    wall screen or a client's report never names one.
    """
    stored = precomputed.stored_rows(conn, KIND, tenants, now, rebuild)
    now = now or datetime.now(UTC)
    today = now.date()
    items: list[Item] = []
    without: list[tuple[dict, str]] = []
    waiting = 0
    active = [t for t in tenants if t["enabled"] and not t["archived_at"]]
    for t in active:
        tenant = dict(t)
        data = snap or TenantSnapshot(conn, t)

        def build(parts, source, *more, tenant=tenant) -> tuple[list, bool]:
            found, whole = [], True
            for title, part in parts:
                try:
                    found += part(source, tenant, now, today, *more)
                except Exception:
                    log.exception("Coming up: %s for tenant %s failed", title, tenant["id"])
                    without.append((tenant, title))
                    whole = False
            return found, whole

        fingerprint = stored.fingerprint(t) if stored else ""
        kept = stored.get(t, fingerprint) if stored else None
        if kept is not None:
            mine = _restored(tenant, kept["items"])
            apple, domains, accounts = kept["apple"], kept["monitor_only"], kept["leaving"]
        else:
            found, whole = build(COLLECTED, data)
            mine = found
            apple = sorted(set((enrolment.apple_status(data) or {}).values()))
            domains, read = build(MONITOR_ONLY, data)
            accounts = _read_leaving(data, now)
            if stored and whole and read and accounts is not None:
                kept = {"items": _stored(found), "apple": apple, "monitor_only": domains, "leaving": accounts}
                stored.save(t, fingerprint, kept)
        waiting += "waiting" in apple
        if "failed" in apple:
            without.append((tenant, APPLE_PART))
        items += _undecided(conn, tenant, mine + build(LIVE, conn, domains)[0], now)
        if leavers is not None and leavers(tenant["id"]):
            if accounts is None:
                without.append((tenant, LEAVERS_PART))
            else:
                items += _leavers(data, tenant, now, accounts)
    if ours:
        items += _our_certificates(conn, now, today)
    items.sort(key=lambda i: i.sort_key)
    return Upcoming(items, now, len(active), without, waiting)


# -- As a table ---------------------------------------------------------------------------------

WHEN = "When"
DUE = "Due"
WHO = "With"  # who's dealing with it
NOBODY = "Nobody"
TABLE = "Coming up"


def report(up: Upcoming, held: dict[str, str] | None = None, scope: str = "All clients") -> DataReport:
    """The items as one table for the page (``_report_table``, filters and sort) and the downloads. ``held`` says who
    is dealing with each, by ``Item.place``, on the staff page and its downloads only. ``scope`` says
    which clients these are."""
    data = DataReport(
        KEY,
        TITLE,
        DESCRIPTION,
        {"id": 0, "name": scope, "tenant_ref": plural(up.tenants, "client"), "clients": up.tenants},
        up.generated_at,
    )
    section = Section(
        TABLE,
        [WHEN, DUE, "In", "Client", "Type", "What", "Details", *([WHO] if held is not None else [])],
        intro="Everything due in the next 90 days, soonest first, then what has no date.",
        empty="Nothing is due in the next 90 days.",
        compare=False,
        flag_name="Priority",
        group=WHEN,
        ask="Type",
        filter_columns=(WHEN, "Client", "Type", *([WHO] if held is not None else [])),
        review=False,
    )
    for i in up.items:
        tenant = UserLink(i.tenant["name"], f"/tenants/{i.tenant['id']}") if i.tenant else "Office Sentry"
        what = UserLink(i.title, i.href) if i.href else i.title
        row = [i.window, i.due.isoformat() if i.due else "", i.when, tenant, i.type, what, i.detail]
        if held is not None:
            row.append(held.get(i.place, NOBODY) if i.place else "")
        section.add(row, i.severity, key=None if held is None else i.place)
    data.sections = [section]
    counts = up.counts()
    data.tiles = [
        Tile(
            NOW,
            counts[NOW],
            "Stopped working, or stops by tomorrow",
            "bad" if counts[NOW] else "ok",
            Rows(TABLE, {WHEN: NOW}),
        ),
        Tile(
            DAYS_7,
            counts[DAYS_7],
            "Due in the next 7 days",
            "warn" if counts[DAYS_7] else "ok",
            Rows(TABLE, {WHEN: DAYS_7}),
        ),
        Tile(DAYS_30, counts[DAYS_30], "Due in the next 30 days", None, Rows(TABLE, {WHEN: DAYS_30})),
        Tile(LATER, counts[LATER], "Due after that, in the next 90 days", None, Rows(TABLE, {WHEN: LATER})),
    ]
    if counts[NO_DATE]:
        data.tiles.append(Tile(NO_DATE, counts[NO_DATE], "DMARC still at p=none", "warn", Rows(TABLE, {WHEN: NO_DATE})))
    data.notes = [f"{t['name']}: {part} couldn't be read from the latest data." for t, part in up.without]
    if up.apple_waiting:
        approved = verb(up.apple_waiting, "hasn't", "haven't")
        data.notes.append(
            f"{APPLE_PART} aren't listed for {plural(up.apple_waiting, 'client')} that "
            f"{approved} approved Office Sentry's newer permissions yet."
        )
    return data
