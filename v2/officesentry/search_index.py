"""An index of what the sidebar search box finds, so a search reads one table instead of every snapshot.

``web/search.py`` finds people, licences, mailboxes, forwarding addresses, sign-in IP addresses, apps, devices
and domains in each tenant's latest snapshot. Scanning those objects in Python grows with every tenant
and every account: at 200 small tenants a search took most of a second, and a real estate of large
tenants would take many. So the worker keeps ``search_index``: one row per tenant, object and value
to match (``KINDS``, lower case), with the run the object came from, built by ``refresh`` in the
``precompute`` task after each tenant's collection. A search then asks SQLite for the rows that
match (``find``, and ``near`` for names spelt almost as typed) and loads only the matching objects.

What someone may find is decided before anything is looked for: a search is a list of ``Scope``s, each some
tenants, the kinds this person may see there and the words still to be found there, and every query reads those
tenants' rows and no others (through the index on the tenant, so how long it takes says nothing about the rest).

The index is used only while it is current: ``fingerprint`` is the runs it was built from, kept in
``summary_cache`` (kind ``search``), and ``current()`` says which tenants' rows match their latest
runs now. A tenant whose index is behind (its collection finished a moment ago, or the worker is
down) is scanned the old way, so a search never misses what the latest snapshot holds. Rows carry
the tenant and every query names the tenants the person may see, so the index never shows anyone a
tenant they couldn't open; ``lifecycle.delete_tenant`` removes a tenant's rows through the foreign key.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from . import phone_numbers, store, typed
from .codeversion import code_version as _code_version
from .db import transaction, utcnow
from .licences import sku_name
from .mailflow import inbox_rule_risk, mailbox_forwarding
from .snapshot import TenantSnapshot

log = logging.getLogger(__name__)

STATE = "search"  # the summary_cache kind holding each tenant's fingerprint
CHUNK = 500  # tenants per query
_IP = re.compile(r"^[0-9a-f:.]+$")


@dataclass(frozen=True)
class Kind:
    """One kind of thing a search finds: the collector and object kind it reads, and the values to match."""

    key: str  # names the kind in the index and picks how web/search.py shows a match
    collector: str
    kind: str
    values: Callable[[dict], Iterable]
    ip: bool = False  # values are IP addresses: matched by prefix, and only for an IP-like query
    phone: bool = False  # values are a phone number's digits: matched only for what could be a phone number
    each: bool = False  # each value is a thing of its own (an organisation's domains): a result per value matched


def _rule_targets(r: dict) -> list[str]:
    return inbox_rule_risk(r, set()).forwards_to


def _domain_names(org: dict) -> list[str]:
    return [d["name"] for d in org.get("verifiedDomains") or [] if d.get("name")]


def _licence_names(sku: dict) -> list[str]:
    """What a licence is called: its name on every page, and Microsoft's product code."""
    part = sku.get("skuPartNumber")
    return [sku_name(part), part] if isinstance(part, str) and part else []


def _phone(n: dict) -> list[str]:
    """A phone number's digits with its country code, and those with its extension after them. Whether anyone may look
    for them is ``web/search.py``'s to say: only while numbers show in full."""
    number = n.get("number")
    main, _, extension = number.lower().partition(";ext=") if isinstance(number, str) else ("", "", "")
    digits = re.sub(r"[^0-9]", "", main)
    return [digits, digits + re.sub(r"[^0-9]", "", extension)] if digits else []


# In the order results are listed within a tenant.
KINDS: tuple[Kind, ...] = (
    Kind("person", "users", "user", lambda u: (u.get("displayName"), u.get("userPrincipalName"), u.get("mail"))),
    Kind("licence", "tenant_profile", "subscribed_sku", _licence_names),
    Kind("phone", phone_numbers.COLLECTOR, "phone_number", _phone, phone=True),
    Kind("group", "groups", "group", lambda g: (g.get("displayName"), g.get("mail"))),
    Kind(
        "mailbox",
        "mailboxes",
        "mailbox",
        lambda m: (
            m.get("DisplayName"),
            m.get("PrimarySmtpAddress"),
            m.get("UserPrincipalName"),
            m.get("Alias"),
            m.get("Name"),
        ),
    ),
    Kind("forwarding", "mailboxes", "mailbox", lambda m: (mailbox_forwarding(m),)),
    Kind(
        "site",
        "sharepoint_usage",
        "site",
        lambda s: (s["url"],) if isinstance(s.get("url"), str) and s["url"] and not s.get("deleted") else (),
    ),
    Kind("rule", "inbox_rules", "inbox_rule", _rule_targets),
    Kind("failure_ip", "sign_ins", "sign_in_failure_ip", lambda i: (i.get("ip"),), ip=True),
    Kind("risky", "sign_ins", "risky_sign_in", lambda r: (r.get("ip"),), ip=True),
    Kind("location", "sign_ins", "sign_in_location", lambda loc: loc.get("ips") or (), ip=True),
    Kind("app", "app_consents", "service_principal", lambda sp: (sp.get("displayName"), sp.get("appId"))),
    Kind("registration", "app_consents", "application", lambda a: (a.get("displayName"), a.get("appId"))),
    Kind("managed_device", "devices", "managed_device", lambda d: (d.get("deviceName"),)),
    Kind("entra_device", "devices", "entra_device", lambda d: (d.get("displayName"),)),
    Kind("domain", "tenant_profile", "organization", _domain_names, each=True),
)
BY_KEY = {k.key: k for k in KINDS}
ORDER = {k.key: i for i, k in enumerate(KINDS)}
# What "Did you mean" suggests: things with a name of their own, not where mail goes or where someone signed in from.
NEAR_KINDS = frozenset(k.key for k in KINDS if not (k.ip or k.phone or k.key in ("forwarding", "rule")))
PEOPLE = ("person", "mailbox")  # found by a short name too: "liz" is Elizabeth
COLLECTORS = tuple(dict.fromkeys(k.collector for k in KINDS))


def _text(value) -> str:
    return typed.fold(value) if isinstance(value, str) and value else ""


def fingerprint(snap: TenantSnapshot) -> str:
    """The runs the tenant's index is built from: the latest run of each collector searched, and the code."""
    runs = [[c, snap.runs[c]["id"]] for c in COLLECTORS if c in snap.runs]
    return json.dumps([_code_version(), runs])


def rows(snap: TenantSnapshot) -> list[tuple[str, int, str, str]]:
    """(kind key, run id, object id, value) for everything searchable in the snapshot, in result order."""
    out = []
    for kind in KINDS:
        run = snap.runs.get(kind.collector)
        if run is None:
            continue
        for obj in snap.objects(kind.collector, kind.kind) or []:
            seen: set[str] = set()
            for value in kind.values(obj):
                text = _text(value)
                if text and text not in seen:
                    seen.add(text)
                    out.append((kind.key, run["id"], obj["_id"], text))
    return out


def refresh(conn, tenant, snap: TenantSnapshot | None = None, rebuild: bool = False) -> bool:
    """Bring the tenant's index up to its latest runs. Returns whether anything was written.

    A busy database only means the next search scans this tenant, as it would without an index."""
    snap = snap or TenantSnapshot(conn, tenant)
    want = fingerprint(snap)
    if not rebuild:
        have = conn.execute(
            "SELECT fingerprint FROM summary_cache WHERE tenant_id = ? AND kind = ?", (tenant["id"], STATE)
        ).fetchone()
        if have and have["fingerprint"] == want:
            return False
    try:
        with transaction(conn, immediate=True):
            conn.execute("DELETE FROM search_index WHERE tenant_id = ?", (tenant["id"],))
            entries = rows(snap)
            conn.executemany(
                "INSERT INTO search_index (tenant_id, kind, run_id, object_id, value) VALUES (?, ?, ?, ?, ?)",
                [(tenant["id"], *row) for row in entries],
            )
            conn.execute(
                "INSERT INTO summary_cache (tenant_id, kind, fingerprint, data, built_at) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(tenant_id, kind) DO UPDATE SET fingerprint = excluded.fingerprint,"
                " data = excluded.data, built_at = excluded.built_at",
                (tenant["id"], STATE, want, json.dumps({"rows": len(entries)}), utcnow()),
            )
    except sqlite3.OperationalError:
        log.warning("Couldn't update the search index for tenant %s", tenant["id"], exc_info=True)
        return False
    return True


def current(conn, tenants) -> set[int]:
    """The tenants whose index was built from their latest runs, so a search may read it."""
    ids = [t["id"] for t in tenants]
    stored: dict[int, str] = {}
    for start in range(0, len(ids), CHUNK):
        chunk = ids[start : start + CHUNK]
        stored.update(
            (r["tenant_id"], r["fingerprint"])
            for r in conn.execute(
                f"SELECT tenant_id, fingerprint FROM summary_cache WHERE kind = ? AND tenant_id IN"
                f" ({','.join('?' * len(chunk))})",
                (STATE, *chunk),
            )
        )
    by_id = {t["id"]: t for t in tenants}
    return {tid for tid, fp in stored.items() if fp == fingerprint(TenantSnapshot(conn, by_id[tid]))}


Match = tuple[str, int, str, str]  # kind key, run id, object id, the value that matched


@dataclass(frozen=True)
class Scope:
    """Some tenants, and what to look for in them: the kinds this person may see there, and the words an object must
    hold between its values (without those that name the tenant itself)."""

    tenant_ids: tuple[int, ...]
    kinds: frozenset[str]
    tokens: tuple[str, ...]  # each once
    slips: int = 0  # letters out in the words that were taken for the tenant's own name (``near`` only)


@dataclass(frozen=True)
class Ask:
    """What was typed, folded: the whole of it, and its digits when it could be a phone number."""

    phrase: str
    phone: str | None = None


def looks_like_ip(q: str) -> bool:
    """An IPv4 or IPv6 address, or the start of one: matched as a prefix against sign-in addresses."""
    return bool(_IP.match(q)) and ("." in q or ":" in q)


def _kinds(scope: Scope, token: str) -> tuple[list[str], list[str]]:
    """The scope's kinds a word is looked for anywhere in, and those it has to start (IP addresses)."""
    named = [k.key for k in KINDS if k.key in scope.kinds and not k.ip and not k.phone]
    return named, [k.key for k in KINDS if k.key in scope.kinds and k.ip] if looks_like_ip(token) else []


def _holds(kind: Kind, value: str, token: str) -> bool:
    """What ``_condition`` asks of SQLite, for a tenant scanned in Python."""
    if kind.phone:
        return False
    if kind.ip:
        return looks_like_ip(token) and value.startswith(token)
    return token in value or (kind.key in PEOPLE and typed.called(token, value))


def _condition(scope: Scope, token: str) -> tuple[str, list]:
    named, ips = _kinds(scope, token)
    parts, args = [], []
    if named:
        parts.append(f"(kind IN ({','.join('?' * len(named))}) AND instr(value, ?) > 0)")
        args += [*named, token]
    if (full := typed.FULL_NAMES.get(token)) and (people := [k for k in named if k in PEOPLE]):  # typed.called
        starts = " OR ".join(["instr(' ' || value, ?) > 0"] * len(full))
        parts.append(f"(kind IN ({','.join('?' * len(people))}) AND ({starts}))")
        args += [*people, *(f" {name}" for name in full)]
    if ips:
        parts.append(f"(kind IN ({','.join('?' * len(ips))}) AND substr(value, 1, ?) = ?)")
        args += [*ips, len(token), token]
    return " OR ".join(parts) or "0", args


def _select(conn, tenant_ids, condition: str, args: list) -> Iterable:
    """Rows of these tenants that meet the condition. It names the index on the tenant, so the rows of a tenant that
    isn't among them are never read, whatever SQLite thinks would be quicker."""
    ids = sorted(tenant_ids)
    for start in range(0, len(ids), CHUNK):
        chunk = ids[start : start + CHUNK]
        yield from conn.execute(
            "SELECT rowid, tenant_id, kind, run_id, object_id, value FROM search_index"
            f" INDEXED BY idx_search_index_tenant WHERE tenant_id IN ({','.join('?' * len(chunk))}) AND ({condition})",
            (*chunk, *args),
        )


def _thing(kind: str, run_id: int, object_id: str, value: str) -> tuple:
    """What has to hold every word: the object, or the value alone when each is a thing of its own."""
    return kind, run_id, object_id, value if BY_KEY[kind].each else None


def _in_order(found: dict[tuple, list[tuple[int, str]]], phrase: str) -> list[Match]:
    """One match per thing, in result order: phone numbers (which only match when one was typed) and what
    has that whole name, then by kind, those
    holding the words as typed first, then as stored. ``found`` is each thing's matching values with their place."""
    out = []
    for (kind, run_id, object_id, _), values in found.items():
        apart, place, value = min((phrase not in v, at, v) for at, v in values)
        first = BY_KEY[kind].phone or value == phrase
        out.append((-1 if first else ORDER[kind], apart, place, (kind, run_id, object_id, value)))
    return [m for *_, m in sorted(out)]


def find(conn, scopes: Iterable[Scope], ask: Ask) -> dict[int, list[Match]]:
    """What matches in the index: tenant id -> its matches, in result order. An object matches when its values hold
    every one of its scope's words between them, anywhere in them, or its phone number holds the digits typed; a word
    like an IP address is also looked for at the start of sign-in addresses."""
    out: dict[int, list[Match]] = {}
    for scope in scopes:
        # The longest word first: it's the rarest, and only the tenants and things it leaves are asked about the next.
        held: dict[int, dict[tuple, list]] | None = None
        for token in sorted(scope.tokens, key=len, reverse=True):
            condition, args = _condition(scope, token)
            rows: dict[int, dict[tuple, list]] = {}
            for r in _select(conn, scope.tenant_ids if held is None else held, condition, args):
                thing = _thing(r["kind"], r["run_id"], r["object_id"], r["value"])
                if held is None or thing in held[r["tenant_id"]]:
                    rows.setdefault(r["tenant_id"], {}).setdefault(thing, []).append((r["rowid"], r["value"]))
            held = rows
            if not held:
                break
        held = held or {}
        if ask.phone and "phone" in scope.kinds:
            for r in _select(conn, scope.tenant_ids, "kind = 'phone' AND instr(value, ?) > 0", [ask.phone]):
                thing = _thing(r["kind"], r["run_id"], r["object_id"], r["value"])
                held.setdefault(r["tenant_id"], {}).setdefault(thing, []).append((r["rowid"], r["value"]))
        out.update((tid, _in_order(found, ask.phrase)) for tid, found in held.items())
    return out


APPS = ("app", "registration")  # the kinds an app is found under, by its name or Microsoft's ID for it


def apps_with_id(conn, tenant_ids: list[int], app_id: str) -> set[int]:
    """The tenants whose rows hold ``app_id`` (lower case). An app can be named like another's ID, so check the app."""
    found: set[int] = set()
    for start in range(0, len(tenant_ids), CHUNK):
        chunk = tenant_ids[start : start + CHUNK]
        found.update(
            r["tenant_id"]
            for r in conn.execute(
                "SELECT DISTINCT tenant_id FROM search_index WHERE value = ? AND kind IN (?, ?)"
                f" AND tenant_id IN ({','.join('?' * len(chunk))})",
                (app_id, *APPS, *chunk),
            )
        )
    return found


def apps_named(conn, tenant_ids: list[int], q: str) -> list[tuple[int, str, int, str, str]]:
    """(tenant id, kind key, run id, object id, app ID in lower case) of each app whose name or ID holds ``q``
    (``typed.fold``). An app's rows are its name then its ID, or the ID alone, so the ID is the last of them."""
    out = []
    for start in range(0, len(tenant_ids), CHUNK):
        chunk = tenant_ids[start : start + CHUNK]
        args = (*APPS, *chunk)
        where = f"kind IN (?, ?) AND tenant_id IN ({','.join('?' * len(chunk))})"
        found: dict[tuple, str] = {}
        for r in conn.execute(
            f"SELECT tenant_id, kind, run_id, object_id, value FROM search_index WHERE {where}"
            " AND (tenant_id, kind, object_id) IN"
            f" (SELECT tenant_id, kind, object_id FROM search_index WHERE instr(value, ?) > 0 AND {where})"
            " ORDER BY rowid",
            (*args, q, *args),
        ):
            found[r["tenant_id"], r["kind"], r["run_id"], r["object_id"]] = r["value"]
        out += [(*key, app_id) for key, app_id in found.items()]
    return out


def scan(entries: list[Match], scope: Scope, ask: Ask) -> list[Match]:
    """What ``find`` would answer for one tenant, from its ``rows`` rather than the index."""
    held: dict[tuple, dict[str, list]] = {}
    for at, (key, run_id, object_id, value) in enumerate(entries):
        kind = BY_KEY[key]
        if key not in scope.kinds:
            continue
        thing = _thing(key, run_id, object_id, value)
        if kind.phone:
            if ask.phone and ask.phone in value:
                for token in scope.tokens:
                    held.setdefault(thing, {}).setdefault(token, []).append((at, value))
            continue
        for token in scope.tokens:
            if _holds(kind, value, token):
                held.setdefault(thing, {}).setdefault(token, []).append((at, value))
    last = sorted(scope.tokens, key=len, reverse=True)[-1] if scope.tokens else None  # the one find ends on
    return _in_order({t: by[last] for t, by in held.items() if len(by) == len(set(scope.tokens))}, ask.phrase)


# -- Close spellings --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Near:
    """Something whose name is almost what was typed: how many letters are out, and the match."""

    slips: int
    tenant_id: int
    match: Match


def _distance(value: str, tokens: Iterable[str], seen: dict) -> int | None:
    """How many letters are out between the words typed and a value that holds all of them or something close to
    each, or None. ``seen`` remembers a word's answer for the rest of this search."""
    words, total = None, 0
    for token in tokens:
        if token in value:
            continue
        if words is None:
            words = typed.words_of(value)
        best = None
        for word in words:
            key = (token, word)
            if key not in seen:
                seen[key] = typed.closeness(token, (word,))
            if seen[key] is not None and (best is None or seen[key] < best):
                best = seen[key]
        if best is None:
            return None
        total += best
    return total


def near(conn, scopes: Iterable[Scope], entries: dict[int, list[Match]] | None = None) -> list[Near]:
    """Named things one or two letters away from the words typed (``typed.slips_allowed``), the closest first: every
    word has to be in the same value, as it is or nearly. Tenants in ``entries`` are read from those rows, not the
    index. Both are narrowed down first to the names holding a part of each word, which is quick; then the letters are
    counted."""
    entries = entries or {}
    seen: dict = {}
    out = []
    for scope in scopes:
        kinds = sorted(NEAR_KINDS & scope.kinds)
        if not kinds or not scope.tokens:
            continue
        best: dict[tuple, Near] = {}

        def weigh(tenant_id: int, m: Match, scope=scope, best=best) -> None:
            slips = _distance(m[3], scope.tokens, seen)
            if slips is None:
                return
            slips += scope.slips
            thing = (tenant_id, *_thing(*m))
            if slips and (thing not in best or slips < best[thing].slips):
                best[thing] = Near(slips, tenant_id, m)

        condition, args = f"kind IN ({','.join('?' * len(kinds))})", [*kinds]
        every = [typed.pieces(token) for token in scope.tokens]
        for parts in every:
            condition += f" AND ({' OR '.join(['instr(value, ?) > 0'] * len(parts))})"
            args += parts
        indexed = [t for t in scope.tenant_ids if t not in entries]
        for r in _select(conn, indexed, condition, args):
            weigh(r["tenant_id"], (r["kind"], r["run_id"], r["object_id"], r["value"]))
        for tid in scope.tenant_ids:
            for m in entries.get(tid, ()):
                if m[0] in kinds and all(any(part in m[3] for part in parts) for parts in every):
                    weigh(tid, m)
        out += best.values()
    return sorted(out, key=lambda n: (n.slips, ORDER[n.match[0]], n.match[3], n.tenant_id, n.match[2]))


def load(conn, run_id: int, kind: Kind, object_id: str) -> dict | None:
    """The indexed object itself, as ``TenantSnapshot.objects`` would give it."""
    data = store.find_object(conn, run_id, kind.kind, object_id)
    return dict(data, _kind=kind.kind, _id=object_id) if data is not None else None
