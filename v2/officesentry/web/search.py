"""Find people and things in every tenant someone may see, for MSP staff.

People, licences (each opening on who has it), phone numbers, mailboxes (each opening its
own page), where mail is forwarded to, sign-in IP addresses, apps, devices and domains in
each tenant's latest snapshot, so a
responder can answer "which clients forward to this address?" or "who signed in
from this IP?" without opening every tenant. Tenants whose index
(``search_index.py``, kept by the worker) is current are searched through it;
the rest are scanned in Python, so a search never misses what the latest
snapshot holds. Tenants without data are skipped and the search stops at a cap.

The search page (``web/search_page.py``), the jump box (``web/jump.py``) and AI assistants (``web/mcp.py``) all
look here, so they find the same things. What's typed is taken as words (``typed.tokens_of``). Each has to be found
in the thing itself or, when at least one other word is, in the name of its client: "alfie marrowfield" is Alfie at
Marrowfield. When nothing matches, ``near`` offers names spelt almost like it, always apart from real matches.

Who's asking comes first. ``_scopes`` works out which kinds of thing they may open at each of their clients, and
nothing else is looked at, exactly or nearly, so neither an answer, a count nor the time taken hints at the rest.
Phone numbers are only looked for while they show in full (``phone_numbers.show_full``): finding a part-hidden one
by its digits would give the hidden ones away.

To make something searchable, add a ``Kind`` to ``search_index.KINDS`` (the
collector and object kind it reads, and the values to match in each object)
and how to show and link a match to ``SHOW`` here, under the kind's key. Links
open the person's or the device's page, or the detail report filtered to the row
(``f=<table>/<column>:<value>``, see ``reports/views.py``).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import cached_property
from urllib.parse import urlencode

from flask import url_for

from .. import devices, outsiders, phone_numbers, search_index, typed
from ..checks.apps import app_risks
from ..licences import is_free, sku_name
from ..reports import sign_in_reports, subscriptions
from ..reports.group_page import group_type
from ..reports.sharepoint import site_type, size
from ..reports.site_page import site_key
from ..reports.views import anchor, slug
from ..search_index import Ask, Match, Scope, looks_like_ip
from ..snapshot import TenantSnapshot
from ..text import plural
from ..values import as_text

__all__ = ["looks_like_ip", "near", "search", "search_tenant"]

MIN_LENGTH = 2
MAX_LENGTH = 200
PER_TENANT = 200  # stop scanning a tenant after this many
TOTAL = 1000  # stop scanning altogether after this many
NEAR = 6  # close names offered

# What a search hit from each collector needs: nobody finds what they couldn't open.
COLLECTOR_CAPABILITY = {
    "users": "reports.people",
    "groups": "reports.people",
    "mailboxes": "reports.email",
    "inbox_rules": "reports.email",
    "sharepoint_usage": "reports.files",
    "sign_ins": "reports.identity",
    "app_consents": "reports.devices",
    "devices": "reports.devices",
    "phone_numbers": "reports.tenant",
    "tenant_profile": "reports.email",  # a domain opens the Domains report, in the Email area
}
# A kind that opens a report in another area than the rest its collector holds.
KIND_CAPABILITY = {"licence": "reports.tenant"}  # Licences and subscriptions
CAPABILITIES = tuple(sorted({*COLLECTOR_CAPABILITY.values(), *KIND_CAPABILITY.values()}))


@dataclass
class Hit:
    label: str  # what was found: Person, Mailbox, Forwarding, ...
    title: str
    detail: str
    href: str
    account: bool = False  # links to a person's page: one result per person
    everywhere: str = ""  # for an app, the page listing every client that has it

    @property
    def key(self):
        return ("account", self.href) if self.account else (self.label, self.title.lower())


@dataclass
class Group:
    tenant: object
    hits: list[Hit] = field(default_factory=list)
    capped: bool = False  # stopped at PER_TENANT
    tokens: tuple[str, ...] = ()  # the words found in the things themselves; the rest name the client


class Tenant:
    """One tenant's latest snapshot, with lookups the link builders share."""

    def __init__(self, conn, tenant, allowed=None):
        self.snap = TenantSnapshot(conn, tenant)
        self.id = tenant["id"]
        self.allowed = allowed  # as in _shown

    @cached_property
    def users(self) -> dict[str, str]:
        """Sign-in name, address or object ID (lower case) -> object ID of every account."""
        out = {}
        for u in self.snap.objects("users", "user") or []:
            for key in (u.get("userPrincipalName"), u.get("mail"), u["_id"]):
                if key:
                    out.setdefault(str(key).lower(), u["_id"])
        return out

    @cached_property
    def accounts(self) -> dict[str, dict]:
        """Object ID (lower case) -> account."""
        return {u["_id"].lower(): u for u in self.snap.objects("users", "user") or []}

    def person(self, name) -> str | None:
        user_id = self.users.get(str(name or "").lower())
        return url_for("people.person", tenant_id=self.id, user_id=user_id) if user_id else None

    def report(self, key: str, table: str | None = None, column: str | None = None, value=None) -> str:
        href = url_for("reports.data_report", tenant_id=self.id, key=key)
        if table and value:
            href += "?" + urlencode({"f": f"{slug(table)}/{slug(column)}:{value}"})
        return href

    @cached_property
    def licences(self) -> dict[str, list[dict]]:
        """Each licence's name -> what the tenant holds under it: Microsoft sells some under two product codes."""
        out: dict[str, list[dict]] = {}
        for s in self.snap.objects("tenant_profile", "subscribed_sku") or []:
            out.setdefault(sku_name(s.get("skuPartNumber")), []).append(s)
        return out

    @cached_property
    def overview(self) -> str:
        return url_for("tenants.tenant", tenant_id=self.id)

    @cached_property
    def risky_apps(self) -> set[str]:
        """Names in the Apps report's third-party table (apps that hold permissions)."""
        return {a["name"] for a in app_risks(self.snap) or []}

    @cached_property
    def checked_domains(self) -> set[str]:
        return {d["_id"].lower() for d in self.snap.objects("domain_health", "domain") or []}


def _person(t: Tenant, u: dict, _v: str) -> Hit:
    words = [as_text(u.get("userPrincipalName"))]
    if outsiders.from_outside(u):
        words.append(outsiders.kind(u).lower())
    if u.get("accountEnabled") is False:
        words.append("sign-in blocked")
    return Hit(
        "Person",
        as_text(u.get("displayName")) or as_text(u.get("userPrincipalName")) or u["_id"],
        ", ".join(w for w in words if w),
        t.person(u["_id"]) or t.overview,
        account=True,
    )


def _licence(t: Tenant, s: dict, _v: str) -> Hit:
    """A licence opens on the people who have it, or on its own row when nobody has."""
    name = sku_name(s.get("skuPartNumber"))
    held = [x for x in t.licences.get(name) or [s] if x.get("appliesTo") != "Company"]
    used, bought = sum(map(subscriptions._consumed, held)), sum(subscriptions._units(x, "enabled") for x in held)
    if not held:
        words = "for the whole organisation"
    elif any(is_free(x) for x in held) or not bought:  # a free one's total means nothing, and an ended one has none
        words = f"{used:,} assigned"
    else:
        words = f"{used:,} of {bought:,} assigned"
    table = subscriptions.WHO if used else subscriptions.SUBSCRIPTIONS
    codes = dict.fromkeys(as_text(x.get("skuPartNumber")) for x in held or [s])
    return Hit(
        "Licence",
        name,
        ", ".join([words, *(c for c in codes if c and c != name)]),
        f"{t.report('subscriptions', table, 'Licence', name)}#{anchor(slug(table))}",
    )


def _phone(t: Tenant, n: dict, _v: str) -> Hit:
    """A phone number opens the page of the person who has it, or its row in Teams phone numbers. Only made while
    numbers show in full (``_kinds``)."""
    row = phone_numbers.Number(n["_id"], n, t.accounts.get(as_text(n.get("target")).lower()))
    number = phone_numbers.shown(n.get("number"), True)
    whose = as_text((row.user or {}).get("displayName"))
    page = None
    if row.row.get("use") == phone_numbers.PERSON and row.user and (t.allowed is None or t.allowed("reports.people")):
        page = t.person(row.user["_id"])
    return Hit(
        "Phone number",
        number,
        ", ".join(dict.fromkeys(w for w in (whose, row.holder) if w)) or row.use,
        page or t.report("phone-numbers", "Phone numbers", "Number", number),
    )


def _mailbox(t: Tenant, m: dict, _v: str) -> Hit:
    href = t.person(m.get("ExternalDirectoryObjectId"))
    page = href or url_for("mailboxes.mailbox", tenant_id=t.id, mailbox_id=m["_id"])
    kind = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", as_text(m.get("RecipientTypeDetails"))).lower() or "mailbox"
    alias = as_text(m.get("Alias"))
    return Hit(
        "Mailbox",
        as_text(m.get("DisplayName")) or as_text(m.get("PrimarySmtpAddress")),
        ", ".join(w for w in (as_text(m.get("PrimarySmtpAddress")), kind, f"alias {alias}" if alias else "") if w),
        page,
        account=bool(href),
    )


def _forwarding(t: Tenant, m: dict, target: str) -> Hit:
    return Hit(
        "Forwarding",
        f"{as_text(m.get('PrimarySmtpAddress'))} forwards to {target}",
        "Set by an admin on the mailbox",
        t.report("mailboxes", "Forwarding", "Forwards to", target),
    )


def _rule(t: Tenant, r: dict, target: str) -> Hit:
    state = "" if r.get("isEnabled", True) else " (turned off)"
    return Hit(
        "Inbox rule",
        f"{as_text(r.get('mailbox'))} sends mail to {target}",
        f'Inbox rule "{as_text(r.get("displayName"))}"{state}',
        t.report("mailboxes", "Forwarding", "Forwards to", target),
    )


def _location(t: Tenant, loc: dict, ip: str) -> Hit:
    user = as_text(loc.get("user"))
    href = t.person(user)
    return Hit(
        "Sign-in address",
        f"{user} signed in from {ip}",
        ", ".join(w for w in (as_text(loc.get("country")), ", ".join(loc.get("cities") or [])) if w) + " (last 7 days)",
        href or t.report("sign-ins"),
    )


def _failure_ip(t: Tenant, i: dict, ip: str) -> Hit:
    failures, tried = int(i.get("failures") or 0), int(i.get("accounts") or 0)
    listed = tried >= 2 or failures >= sign_in_reports.REPEATED_FAILURES  # the report's own threshold
    return Hit(
        "Failed sign-ins",
        f"{ip}: {plural(failures, 'failed sign-in')} against {plural(tried, 'account')}",
        ", ".join(i.get("users") or []),
        t.report("sign-ins", sign_in_reports.ADDRESSES, "IP address", ip) if listed else t.report("sign-ins"),
    )


def _risky(t: Tenant, r: dict, ip: str) -> Hit:
    return Hit(
        "Risky sign-in",
        f"{as_text(r.get('user'))} from {ip}",
        ", ".join(w for w in (as_text(r.get("level")).capitalize(), as_text(r.get("time"))[:10]) if w),
        t.report("sign-ins", sign_in_reports.RISKY, "IP address", ip),
    )


def _app(t: Tenant, sp: dict, _v: str) -> Hit:
    name = as_text(sp.get("displayName")) or sp["_id"]
    publisher = (
        "Microsoft"
        if sp.get("microsoft")
        else (as_text(sp.get("verifiedPublisher")) or as_text(sp.get("publisherName")) or "Unverified publisher")
    )
    href = t.report("apps", "Third-party apps with access", "App", name) if name in t.risky_apps else t.report("apps")
    return Hit("App", name, f"{publisher}, app ID {as_text(sp.get('appId'))}", href, everywhere=_everywhere(sp))


def _everywhere(app: dict) -> str:
    app_id = as_text(app.get("appId")).lower()
    return url_for("across.one_app_page", app=app_id) if app_id else ""


def _registration(t: Tenant, a: dict, _v: str) -> Hit:
    name = as_text(a.get("displayName")) or a["_id"]
    return Hit(
        "App registration",
        name,
        f"Registered in this tenant, app ID {as_text(a.get('appId'))}",
        t.report("apps", "App registrations and their credentials", "App", name),
        everywhere=_everywhere(a),
    )


def _managed_device(t: Tenant, d: dict, _v: str) -> Hit:
    name = as_text(d.get("deviceName"))
    return Hit(
        "Device",
        name,
        ", ".join(w for w in (as_text(d.get("operatingSystem")), as_text(d.get("userPrincipalName"))) if w),
        devices.page_path(t.id, d["_id"]),
    )


def _entra_device(t: Tenant, d: dict, _v: str) -> Hit:
    name = as_text(d.get("displayName"))
    return Hit(
        "Device",
        name,
        as_text(d.get("operatingSystem")),
        devices.page_path(t.id, d["_id"]),
    )


def _domain(t: Tenant, _org: dict, name: str) -> Hit:
    checked = name.lower() in t.checked_domains
    return Hit(
        "Domain",
        name,
        "Verified domain" + ("" if checked else ", not checked in DNS"),
        t.report("domains", "Domains", "Domain", name) if checked else t.overview,
    )


def _group_hit(t: Tenant, g: dict, _v: str) -> Hit:
    words = [group_type(g).lower()]
    if g.get("examined") and isinstance(g.get("memberCount"), int):
        words.append(plural(g["memberCount"], "member"))
    if g.get("guestCount"):
        words.append(plural(g["guestCount"], "guest"))
    return Hit(
        "Group",
        as_text(g.get("displayName")) or g["_id"],
        ", ".join(w for w in (as_text(g.get("mail")), *words) if w),
        url_for("group_pages.group", tenant_id=t.id, gid=g["_id"]),
    )


def _site(t: Tenant, s: dict, _v: str) -> Hit:
    words = [site_type(s).lower(), *([size(s["storageUsed"])] if s.get("storageUsed") is not None else [])]
    if s.get("anyoneLinks"):
        words.append(plural(s["anyoneLinks"], "anyone link"))
    return Hit("Site", s["url"], ", ".join(words), url_for("site_pages.site", tenant_id=t.id, site_id=site_key(s)))


# How a match of each kind in ``search_index.KINDS`` is shown: (tenant, object, the value that matched).
SHOW: dict[str, Callable[[Tenant, dict, str], Hit]] = {
    "person": _person,
    "licence": _licence,
    "phone": _phone,
    "group": _group_hit,
    "mailbox": _mailbox,
    "forwarding": _forwarding,
    "site": _site,
    "rule": _rule,
    "failure_ip": _failure_ip,
    "risky": _risky,
    "location": _location,
    "app": _app,
    "registration": _registration,
    "managed_device": _managed_device,
    "entra_device": _entra_device,
    "domain": _domain,
}


def _shown(kind, allowed) -> bool:
    """Whether ``allowed(capability)`` lets this person see the kind's results (everything when None)."""
    return allowed is None or allowed(KIND_CAPABILITY.get(kind.key) or COLLECTOR_CAPABILITY[kind.collector])


# -- What to look for, and where --------------------------------------------------------------------------


def client_words(tenant) -> list[str]:
    """What people call a client: the words of its name, what kind of business it is, and its domain whole or up to the
    first dot."""
    ref = typed.fold(tenant["tenant_ref"] or "")
    return list(
        dict.fromkeys(
            [
                *typed.words_of(tenant["name"]),
                *typed.trades(tenant["name"]),
                *(w for w in (ref, ref.partition(".")[0]) if w),
            ]
        )
    )


def _names_client(token: str, words: list[str]) -> bool:
    """Whether a word typed is one of the client's, or the start of one ("marrow"). A letter or two starts too many."""
    return any(token == w or (len(token) >= 3 and typed.word_score(token, w) >= 2) for w in words)


class Lookup:
    """One search by one person: what was typed, and the kinds of thing they may find at each of ``tenants``."""

    def __init__(self, conn, tenants, q: str, allowed=None):
        self.conn, self.tenants = conn, list(tenants)
        self.tokens = tuple(dict.fromkeys(typed.tokens_of(q)))
        self.ask = Ask(" ".join(typed.fold(q).split()), typed.phone_digits(q))
        self._numbers = phone_numbers.in_full(conn, [t["id"] for t in self.tenants]) if self.ask.phone else set()
        self._allowed = allowed
        self._by_caps: dict[tuple, frozenset[str]] = {}
        self._entries: dict[int, list[Match]] = {}
        self._words = {t["id"]: client_words(t) for t in self.tenants}
        self.current = search_index.current(conn, self.tenants)

    def allowed(self, tenant_id: int):
        """``allowed(capability)`` at this tenant, or None when everything is."""
        return None if self._allowed is None else (lambda cap: self._allowed(cap, tenant_id))

    def kinds(self, tenant_id: int) -> frozenset[str]:
        allowed = self.allowed(tenant_id)
        caps = tuple(c for c in CAPABILITIES if allowed is None or allowed(c))
        numbers = tenant_id in self._numbers
        if (caps, numbers) not in self._by_caps:
            self._by_caps[caps, numbers] = frozenset(
                k.key for k in search_index.KINDS if _shown(k, caps.__contains__) and (not k.phone or numbers)
            )
        return self._by_caps[caps, numbers]

    def tokens_at(self, tenant_id: int) -> tuple[str, ...]:
        """The words to find in the tenant's things: those that don't name the tenant, or all of them when every one
        does ("marrowfield" alone still finds people by their address)."""
        rest = tuple(t for t in self.tokens if not _names_client(t, self._words[tenant_id]))
        return rest or self.tokens

    def named(self, tenant_id: int) -> bool:
        """Whether part of what was typed names this tenant, and the rest something in it."""
        return len(self.tokens_at(tenant_id)) < len(self.tokens)

    def scope(self, tenant_id: int) -> Scope:
        return Scope((tenant_id,), self.kinds(tenant_id), self.tokens_at(tenant_id))

    def entries(self, tenant) -> list[Match]:
        """Everything searchable at a tenant whose index is behind, read from its latest snapshot once a search."""
        if tenant["id"] not in self._entries:
            self._entries[tenant["id"]] = search_index.rows(TenantSnapshot(self.conn, tenant))
        return self._entries[tenant["id"]]

    def near_scope(self, tenant_id: int) -> Scope | None:
        """As ``scope``, for close names: a word may be almost one of the tenant's own as well. None when all of them
        are, since the client is then what's suggested."""
        rest, out = [], 0
        for token in self.tokens:
            slips = None if _names_client(token, self._words[tenant_id]) else _nearly(token, self._words[tenant_id])
            if slips is None and not _names_client(token, self._words[tenant_id]):
                rest.append(token)
            out += slips or 0
        return Scope((tenant_id,), self.kinds(tenant_id), tuple(rest), out) if rest else None


def _nearly(token: str, words: list[str]) -> int | None:
    most = typed.slips_allowed(token)
    return min((s for w in words if most and (s := typed.slips(token, w, most)) is not None), default=None)


def _together(scopes: Iterable[Scope]) -> list[Scope]:
    """Tenants to look in for the same words and kinds, as one scope each, so the database is asked once."""
    by: dict[tuple, list[int]] = {}
    for s in scopes:
        by.setdefault((s.kinds, s.tokens, s.slips), []).extend(s.tenant_ids)
    return [Scope(tuple(ids), *key) for key, ids in by.items()]


# -- What was found ---------------------------------------------------------------------------------------


def _hit(t: Tenant, match: Match) -> Hit | None:
    """How a match is shown, loading only the object behind it."""
    key, run_id, object_id, value = match
    kind = search_index.BY_KEY[key]
    if not _shown(kind, t.allowed):  # its scope left it out already
        return None
    obj = search_index.load(t.snap.conn, run_id, kind, object_id)
    if obj is None:
        return None
    matched = next((v for v in kind.values(obj) if typed.fold(as_text(v)) == value), None)
    if matched is None:  # the object changed under the index: the fingerprint catches this, but be safe
        return None
    return SHOW[key](t, obj, matched)


def _group(look: Lookup, tenant, matches: list[Match], limit: int) -> Group:
    t = Tenant(look.conn, tenant, look.allowed(tenant["id"]))
    group = Group(tenant, tokens=look.tokens_at(tenant["id"]))
    seen: set = set()
    for match in matches:
        hit = _hit(t, match)
        if hit is None or hit.key in seen:
            continue
        seen.add(hit.key)
        group.hits.append(hit)
        if len(group.hits) >= limit:
            group.capped = True
            break
    return group


@dataclass
class Found:
    groups: list[Group] = field(default_factory=list)  # tenants with hits, those named in the search first
    truncated: bool = False  # stopped before the last tenant: enough was found
    partial: bool = False  # some tenants weren't looked in: their index is behind and time ran out


def look_in(look: Lookup, limit=PER_TENANT, total=TOTAL, budget: float | None = None, first=None) -> Found:
    """Every tenant's matches, at most ``limit`` each, stopping once there are ``total``. Tenants named in the search
    come first, after ``first`` (the client whose page is open). With a ``budget`` (seconds), tenants that would
    have to be scanned once it's spent are left out."""
    if not look.tokens:
        return Found()
    scopes = {t["id"]: look.scope(t["id"]) for t in look.tenants}
    indexed = search_index.find(look.conn, _together(scopes[tid] for tid in look.current), look.ask)

    def later(t) -> tuple:
        """Where people were found comes before where only things were, so stopping early never leaves them out."""
        people = [f" {value}" for kind, _, _, value in indexed.get(t["id"], ()) if kind == "person"]
        by_name = any(f"{before}{look.ask.phrase}" in value for value in people for before in " .")
        return first is None or t["id"] != first["id"], not look.named(t["id"]), not by_name, not people

    order = sorted(look.tenants, key=later)
    deadline = None if budget is None else time.monotonic() + budget
    found, count = Found(), 0
    for i, tenant in enumerate(order):
        tid = tenant["id"]
        if tid in look.current:
            matches = indexed.get(tid, [])
        elif deadline is None or time.monotonic() < deadline:
            matches = search_index.scan(look.entries(tenant), scopes[tid], look.ask)
        else:
            found.partial = True
            continue
        if not matches:
            continue
        group = _group(look, tenant, matches, limit)
        if group.hits:
            found.groups.append(group)
            count += len(group.hits)
        if count >= total:
            found.truncated = i < len(order) - 1
            break
    return found


def near(look: Lookup, limit: int = NEAR) -> list[tuple[object, Hit, int]]:
    """(tenant, hit, letters out) for the names spelt most like what was typed, closest first. For a search that found
    nothing: they're suggestions, never results."""
    if not any(typed.slips_allowed(t) for t in look.tokens):
        return []
    scopes = [s for t in look.tenants if (s := look.near_scope(t["id"])) is not None]
    by_id = {t["id"]: t for t in look.tenants}
    behind = {tid: look.entries(t) for tid, t in by_id.items() if tid not in look.current}
    out, seen, open_tenants = [], set(), {}
    for n in search_index.near(look.conn, _together(scopes), behind):
        t = open_tenants.get(n.tenant_id)
        if t is None:
            t = open_tenants[n.tenant_id] = Tenant(look.conn, by_id[n.tenant_id], look.allowed(n.tenant_id))
        hit = _hit(t, n.match)
        if hit is None or (n.tenant_id, hit.key) in seen:
            continue
        seen.add((n.tenant_id, hit.key))
        out.append((by_id[n.tenant_id], hit, n.slips))
        if len(out) >= limit:
            break
    return out


def search_tenant(conn, tenant, q: str, limit: int = PER_TENANT, allowed=None) -> Group:
    """Matches for ``q`` in one tenant's latest snapshot, scanned in Python, at most ``limit``, of the kinds
    ``allowed(capability)`` lets this person see (everything when None)."""
    look = Lookup(conn, [tenant], q, None if allowed is None else (lambda cap, _tid: allowed(cap)))
    if not look.tokens:
        return Group(tenant)
    return _group(look, tenant, search_index.scan(look.entries(tenant), look.scope(tenant["id"]), look.ask), limit)


def search(conn, tenants, q: str, allowed=None) -> tuple[list[Group], bool]:
    """Every tenant's matches for ``q``, through the index where it's current and by scanning where it isn't, of the
    kinds ``allowed(capability, tenant_id)`` lets this person see there (everything when None). Returns (groups
    with hits, whether the search stopped before the last tenant)."""
    found = look_in(Lookup(conn, tenants, q, allowed))
    return found.groups, found.truncated


def matching_clients(tenants, q: str) -> list:
    """The clients among ``tenants`` (the ones this person sees) whose name, domain or kind of business holds every word
    of ``q``, names starting with it first, then by name."""
    tokens, whole = typed.tokens_of(q), " ".join(typed.fold(q).split())
    named = [(t, typed.fold(t["name"]), typed.fold(t["tenant_ref"] or "")) for t in tenants]
    found = [
        (t, name)
        for t, name, ref in named
        if tokens and all(w in name or w in ref or w in typed.trades(name) for w in tokens)
    ]
    return [t for t, name in sorted(found, key=lambda f: (not f[1].startswith(whole), f[1]))]
