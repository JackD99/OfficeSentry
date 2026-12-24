"""Watching for misuse of Office Sentry's own Microsoft apps: the one that reads every client, the audit log add-on's
and the Defender app.

Each night the ``own_app`` collector reads, in each client, what can sign in as the app and which sign-ins there
were. This module decides what in it isn't ours and keeps it (``own_app_signs``) until an Administrator says what it
is; ``portal_alerts`` tells them, and Settings → Something's wrong → Our app shows it.

* **Credentials.** Office Sentry only ever signs in with a certificate of its own, on the app registration. So any
  secret, federated credential or other certificate is a sign (``credential_signs``).
* **Sign-ins.** One with a secret, or with a certificate that isn't ours, wasn't us. One with our certificate from an
  address that isn't ours may be a copy of it (``judge``).

**Which address is ours** isn't asked of anyone outside, and may change. Microsoft gives each token an ID and
puts it in the client's sign-in log too, so the worker notes the IDs of the tokens it gets (``token_ids.py``): a
sign-in with one of those was ours, and so was its address. An Administrator can also say which address is the
server's. Until one is known, addresses are only listed (``unsettled``): nothing is guessed from them.

Anything Microsoft answers in a form this doesn't know is left as unknown, never taken for a sign or for its absence.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from . import clouds, entra, store, token_ids
from .db import iso
from .devices import parse_ts
from .text import plural

log = logging.getLogger(__name__)

ADDRESS_KEPT = timedelta(days=90)  # an address is ours for this long after it was last seen to be
SWITCHED = timedelta(hours=2)  # a run that began before a certificate was replaced may still use the old one

TOLD_APART = timedelta(hours=12)  # the same sign in another client, within this of an alert about it, isn't another
AGAIN = timedelta(days=7)  # a sign-in that hadn't been seen for this long is news again
# What a sign is about when Microsoft doesn't say which secret, service or credential it was. Another one would look the
# same, so what an Administrator says of it only covers what had been seen by then.
NAMELESS = ("secret", "federated", "unnamed")
NAMED = 3  # clients or addresses an alert names; the page has every one

CREDENTIALS = ("secret", "certificate", "federated")
ACCESS = ("permission", "role")
DEFENDERS = frozenset(entra.label(entra.DEFENDER_APP_ID, name) for name in entra.DEFENDER_PERMISSIONS)
USES = ("secret_used", "certificate_used", "federated_used", "address")
ANYWHERE = ("certificate_used", "address", "permission", "role")  # one of these can turn up in every client at once
STANDING = CREDENTIALS + ACCESS  # there until someone takes it away; ``USES`` happened
KINDS = STANDING + USES


# -- Our apps, and their certificates ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OurApp:
    """An app Office Sentry signs in to one client as."""

    client_id: str
    kind: str  # store.MAIN, store.AUDIT or store.DEFENDER
    certificates: dict = field(default_factory=dict)  # thumbprint -> when we stopped using it, or None

    def uses(self, thumbprint: str, at: datetime | None = None) -> bool:
        """Whether a certificate is one of ours, that we were still using ``at``."""
        if thumbprint not in self.certificates:
            return False
        stopped = self.certificates[thumbprint]
        return stopped is None or at is None or at <= stopped + SWITCHED


def _app(connection) -> OurApp:
    held = {}
    if connection["old_thumbprint"]:
        held[connection["old_thumbprint"].upper()] = parse_ts(connection["switched_at"])
    for column in ("next_thumbprint", "thumbprint"):
        if connection[column]:
            held[connection[column].upper()] = None
    return OurApp(connection["client_id"], connection["kind"], held)


def apps_for(conn, tenant) -> list[OurApp]:
    """The apps Office Sentry signs in to ``tenant`` as: its app connection, and the audit log add-on's and the
    Defender app once the client has approved them."""
    ids = [tenant["connection_id"]]
    for table in ("audit_feeds", "defender_approvals"):
        approved = conn.execute(
            f"SELECT connection_id FROM {table} WHERE tenant_id = ? AND consented_at IS NOT NULL", (tenant["id"],)
        ).fetchone()
        ids += [approved["connection_id"]] if approved else []
    found = [store.get_connection(conn, i) for i in ids if i]
    return [_app(c) for c in found if c and c["client_id"]]


# The apps kept in settings: (kind, its ID, the thumbprints of its certificates).
OTHER_APPS = (
    ("email", "graph_client_id", ("graph_thumbprint",)),
    ("sign-in", "sso_client_id", ("sso_thumbprint", "sso_next_thumbprint")),
)


def every_app(conn) -> list[OurApp]:
    """Every app this Office Sentry signs in as with a certificate, whichever clients use it: its app connections, the
    one it sends email as and the one staff sign in with. Their registrations are in the MSP's own directory."""
    found = [_app(c) for c in store.list_connections(conn, None) if c["client_id"]]
    names = [k for _, app_id, marks in OTHER_APPS for k in (app_id, *marks)]
    kept = {
        r["key"]: r["value"]
        for r in conn.execute(
            f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(names))})", names
        ).fetchall()
    }
    for kind, app_id, marks in OTHER_APPS:
        held = {kept[m].upper(): None for m in marks if kept.get(m)}
        if kept.get(app_id) and held:
            found.append(OurApp(kept[app_id], kind, held))
    return found


def thumbprint(value) -> str | None:
    """A certificate's SHA-1 thumbprint in our own form (upper-case hex), or None for anything else. Microsoft gives
    it as hex, or as base64 of the bytes or of the hex."""
    if not isinstance(value, str):
        return None
    if re.fullmatch(r"[0-9A-Fa-f]{40}", value):
        return value.upper()
    try:
        raw = base64.b64decode(value + "=" * (-len(value) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) == 20:
        return raw.hex().upper()
    text = raw.decode("ascii", "replace")
    return text.upper() if re.fullmatch(r"[0-9A-Fa-f]{40}", text) else None


def certificate_thumbprint(key) -> str | None:
    """The thumbprint of a certificate as Microsoft gives it (``key``: base64 of the certificate, or of a PEM file with
    one in it), worked out from the certificate. None when there isn't one that can be read."""
    if not isinstance(key, str) or not key:
        return None
    try:
        raw = base64.b64decode(key, validate=True)
        if raw.startswith(b"-----BEGIN"):
            pem = _PEM.fullmatch(raw)
            raw = base64.b64decode(b"".join(pem[1].split()), validate=True) if pem else b""
    except (binascii.Error, ValueError):
        return None
    return hashlib.sha1(raw, usedforsecurity=False).hexdigest().upper() if raw else None


_PEM = re.compile(rb"-----BEGIN CERTIFICATE-----\s([A-Za-z0-9+/=\s]+)-----END CERTIFICATE-----\s*")


def certificate_mark(credential: dict) -> str | None:
    """The thumbprint of the certificate a ``keyCredential`` holds, or the identifier beside it where Microsoft didn't
    give the certificate."""
    return certificate_thumbprint(credential.get("key")) or thumbprint(credential.get("customKeyIdentifier"))


def unread_certificates(app: OurApp, holder: dict) -> bool:
    """Whether a certificate on ``holder`` is listed as ours and Microsoft didn't give the certificate to tell by."""
    return any(_unread(app, c) for c in holder.get("keyCredentials") or [] if isinstance(c, dict))


def _unread(app: OurApp, credential: dict) -> bool:
    return (
        credential.get("key") is None
        and credential.get("type") in (None, "AsymmetricX509Cert")
        and thumbprint(credential.get("customKeyIdentifier")) in app.certificates
    )


# -- What isn't ours ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sign:
    kind: str
    subject: str
    detail: dict
    at: str = ""  # when it happened, for a sign-in


def _text(value, limit: int = 200) -> str:
    return value[:limit] if isinstance(value, str) else ""


def credential_signs(app: OurApp, holder: dict, place: str) -> list[Sign]:
    """What on ``holder`` can sign in as the app and isn't ours. ``holder`` is the app's service principal in a
    client (``place`` "client"), where we never put anything, or the app registration itself ("registration").
    A certificate is ours by what's in it. One that can't be read is a sign too, unless Microsoft gave no certificate
    for one listed as ours (``unread_certificates``), which is unknown."""
    found = []
    for kind, key in (("secret", "passwordCredentials"), ("certificate", "keyCredentials")):
        for c in holder.get(key) or []:
            if not isinstance(c, dict):
                continue
            mark = certificate_mark(c) if kind == "certificate" else None
            if kind == "certificate" and (certificate_thumbprint(c.get("key")) in app.certificates or _unread(app, c)):
                continue
            detail = {
                "place": place,
                "name": _text(c.get("displayName")),
                "added": _text(c.get("startDateTime"), 40),
                "expires": _text(c.get("endDateTime"), 40),
            }
            if mark:
                detail["thumbprint"] = mark
            found.append(Sign(kind, _text(c.get("keyId")) or mark or "unnamed", detail))
    return found


def federated_signs(credentials: list) -> list[Sign]:
    """Another identity provider the app registration trusts to sign in as it. Office Sentry never sets one up."""
    return [
        Sign(
            "federated",
            _text(c.get("id")) or "unnamed",
            {"place": "registration", "name": _text(c.get("name")), "issuer": _text(c.get("issuer"))},
        )
        for c in credentials
        if isinstance(c, dict)
    ]


def access_signs(permissions, roles) -> list[Sign]:
    """What the app may do in a client beyond what Office Sentry asks for. Someone can give a trusted app write access
    as easily as a secret."""
    return [Sign("permission", p, {"place": "granted"}) for p in permissions] + [
        Sign("role", r, {"place": "granted"}) for r in roles
    ]


def network(ip) -> str | None:
    """An address as they're compared: an IPv6 one is its /64, since a machine changes its own half."""
    try:
        parsed = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped:
            return str(parsed.ipv4_mapped)
        return str(ipaddress.ip_network((parsed, 64), strict=False))
    return str(parsed)


@dataclass
class Judged:
    signs: list[Sign] = field(default_factory=list)
    ours: int = 0  # sign-ins proven to be ours, by their token
    count: int = 0  # successful sign-ins by the app
    unsettled: dict[str, dict] = field(default_factory=dict)  # addresses seen while none is known to be ours


def _is_ours_to_read(row, app: OurApp) -> bool:
    status = row.get("status")
    return (
        _text(row.get("appId")).lower() == app.client_id.lower()
        and "servicePrincipal" in (row.get("signInEventTypes") or [])
        and isinstance(status, dict)
        and status.get("errorCode") == 0
    )


def judge(conn, app: OurApp, tenant_id: int, rows: list, now: datetime, waiting: dict | None = None) -> Judged:
    """Sort the app's sign-ins in one client into ours and not. Also learns our addresses from the ones that are.
    ``waiting`` is what the last look left ``unsettled``: judged now if one of our addresses is known, else kept.

    Failed sign-ins are left out: anyone can fail to sign in as an app whose ID they know."""
    done, waiting = Judged(), waiting or {}
    rows = [r for r in rows if isinstance(r, dict) and _is_ours_to_read(r, app)]
    done.count = len(rows)
    others = []
    for row in rows:
        ids = {token_ids.same_id(row.get(k)) for k in ("id", "uniqueTokenIdentifier")} - {None}
        marks = ",".join("?" * len(ids))
        proven = ids and conn.execute(f"SELECT 1 FROM own_app_tokens WHERE token_id IN ({marks})", (*ids,)).fetchone()
        if not proven:
            others.append(row)
            continue
        done.ours += 1
        if address := network(row.get("ipAddress")):
            _seen(conn, address, _text(row.get("createdDateTime"), 40) or iso(now), proven=True)
    known = our_addresses(conn, now)
    accepted = {
        r["subject"]
        for r in conn.execute(
            "SELECT subject FROM own_app_signs WHERE tenant_id = ? AND client_id = ? AND known_at IS NOT NULL",
            (tenant_id, app.client_id),
        )
    }
    for row in others:
        _judge_one(conn, app, row, done, known, accepted, waiting)
    for address, seen in waiting.items():
        if not known:
            _add(done.unsettled, address, seen)
        elif address not in known and address not in accepted:
            detail = {k: seen.get(k, "") for k in ("address", "city", "country", "resource")}
            done.signs.append(Sign("address", address, detail, seen.get("last") or iso(now)))
    return done


def _add(unsettled: dict, address: str, seen: dict) -> dict:
    """``seen`` ({"first", "last", "count"} and a sign's detail) added to what is known of ``address``."""
    total = unsettled.setdefault(address, {**seen, "count": 0})
    total["count"] += seen.get("count") or 0
    total["first"] = min(filter(None, (total.get("first"), seen.get("first"))), default="")
    total["last"] = max(filter(None, (total.get("last"), seen.get("last"))), default="")
    return total


def _judge_one(conn, app: OurApp, row: dict, done: Judged, known, accepted: set[str], waiting: dict) -> None:
    at = _text(row.get("createdDateTime"), 40)
    when = parse_ts(at)
    where = row.get("location") if isinstance(row.get("location"), dict) else {}
    detail = {
        "address": _text(row.get("ipAddress"), 64),
        "city": _text(where.get("city")),
        "country": _text(where.get("countryOrRegion")),
        "resource": _text(row.get("resourceDisplayName")),
    }
    key_id = _text(row.get("servicePrincipalCredentialKeyId"))
    if key_id and key_id in accepted:
        return  # with a credential an Administrator has said they know about
    how = _text(row.get("clientCredentialType")).lower()
    if how == "clientsecret":
        done.signs.append(Sign("secret_used", key_id or "secret", detail, at))
        return
    if how == "federatedidentitycredential":
        done.signs.append(Sign("federated_used", _text(row.get("federatedCredentialId")) or "federated", detail, at))
        return
    mark = thumbprint(row.get("servicePrincipalCredentialThumbprint"))
    if mark and mark not in accepted and not app.uses(mark, when):
        old = {"old": True} if mark in app.certificates else {}
        done.signs.append(Sign("certificate_used", mark, {**detail, "thumbprint": mark, **old}, at))
        return
    address = network(row.get("ipAddress"))
    if address is None:
        return
    if address in known:
        if known[address]:  # an Administrator's word is all there is for it, so its use keeps it
            _seen(conn, address, at, proven=False)
        return
    if not known:
        # A look starts some hours before the last one ended, so what that one counted isn't counted again.
        again = at <= ((waiting.get(address) or {}).get("last") or "")
        _add(done.unsettled, address, {**detail, "count": 0 if again else 1, "first": at, "last": at})
        return
    if address not in accepted:
        done.signs.append(Sign("address", address, detail, at))


# -- Our addresses ------------------------------------------------------------------------------------------------


def _seen(conn, address: str, at: str, *, proven: bool) -> None:
    conn.execute(
        "INSERT INTO own_app_addresses (address, first_seen, last_seen, proven_at) VALUES (?1, ?2, ?2, ?3)"
        " ON CONFLICT (address) DO UPDATE SET last_seen = MAX(last_seen, ?2),"
        " proven_at = NULLIF(MAX(COALESCE(proven_at, ''), COALESCE(?3, '')), '')",
        (address, at, at if proven else None),
    )


def our_addresses(conn, now: datetime) -> dict[str, bool]:
    """Address -> whether an Administrator said it's ours, for those seen in the last ``ADDRESS_KEPT``."""
    return {
        r["address"]: r["confirmed_at"] is not None
        for r in conn.execute("SELECT * FROM own_app_addresses WHERE last_seen >= ?", (iso(now - ADDRESS_KEPT),))
    }


def confirm_address(conn, address: str, by: str, now: datetime | None = None) -> None:
    """An Administrator says ``address`` (as ``network`` writes it) is the server's. What it raised is settled."""
    at = iso(now or datetime.now(UTC))
    conn.execute(
        "INSERT INTO own_app_addresses (address, first_seen, last_seen, confirmed_at, confirmed_by)"
        " VALUES (?1, ?2, ?2, ?2, ?3) ON CONFLICT (address) DO UPDATE SET last_seen = ?2, confirmed_at = ?2,"
        " confirmed_by = ?3",
        (address, at, by),
    )
    conn.execute(
        "UPDATE own_app_signs SET known_at = ?, known_by = ?, note = 'This server''s address'"
        " WHERE kind = 'address' AND subject = ? AND known_at IS NULL",
        (at, by, address),
    )


def forget_address(conn, address: str) -> bool:
    return conn.execute("DELETE FROM own_app_addresses WHERE address = ?", (address,)).rowcount > 0


def start_again(conn) -> None:
    """After a restore: forget which addresses and tokens are ours. The server a backup came from may be broken into and
    still running, and what it does mustn't pass for ours. This one's address is proven on the first nights. The
    database can be of any older version."""
    for table in ("own_app_addresses", "own_app_tokens"):
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
            conn.execute(f"DELETE FROM {table}")


# When a backup was last restored on the command line, which keeps nothing found since it was made: each client's next
# look reads every sign-in Microsoft still has.
RESTORED = "own_app.restored_at"


def restored_at(conn) -> datetime | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (RESTORED,)).fetchone()
    return parse_ts(row[0]) if row else None


# -- Keeping what was found ------------------------------------------------------------------------------------------


def record(conn, tenant_id: int, app: OurApp, signs: list[Sign], now: datetime, looked=frozenset()) -> None:
    """Keep ``signs``. ``looked``: the (kind, place) pairs that were read whole this time, so one kept from there that
    isn't in ``signs`` has gone. One that comes back, or a credential whose dates change, is new again: what an
    Administrator said of it was about the one before."""
    at = iso(now)
    held = {
        (r["kind"], r["subject"]): r
        for r in conn.execute(
            "SELECT * FROM own_app_signs WHERE tenant_id = ? AND client_id = ?", (tenant_id, app.client_id)
        )
    }
    for s in sorted(signs, key=lambda s: s.at):
        seen = s.at or at
        old = held.get((s.kind, s.subject))
        detail = json.dumps(s.detail, sort_keys=True)
        if old is None:
            conn.execute(
                "INSERT INTO own_app_signs (tenant_id, client_id, kind, subject, detail, first_seen, last_seen)"
                " VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?6) ON CONFLICT (tenant_id, client_id, kind, subject) DO UPDATE SET"
                " detail = ?5, last_seen = MAX(last_seen, ?6)",
                (tenant_id, app.client_id, s.kind, s.subject, detail, seen),
            )
            continue
        conn.execute(
            "UPDATE own_app_signs SET detail = CASE WHEN ?1 >= last_seen THEN ?2 ELSE detail END,"
            " last_seen = MAX(last_seen, ?1), gone_at = NULL WHERE id = ?3",
            (seen, detail, old["id"]),
        )
        if _new_again(old, s, seen):
            conn.execute(
                "UPDATE own_app_signs SET told_at = NULL, known_at = NULL, known_by = NULL, note = NULL WHERE id = ?",
                (old["id"],),
            )
    here = {(s.kind, s.subject) for s in signs}
    for key, row in held.items():
        place = json.loads(row["detail"]).get("place")
        if row["gone_at"] is None and (row["kind"], place) in looked and key not in here:
            conn.execute("UPDATE own_app_signs SET gone_at = ? WHERE id = ?", (at, row["id"]))


def _new_again(old, s: Sign, seen: str) -> bool:
    if s.subject in NAMELESS and old["known_at"] is not None:
        return s.kind in STANDING or seen > old["last_seen"]
    if s.kind in STANDING:
        was = json.loads(old["detail"])
        return old["gone_at"] is not None or any(
            was.get(k) != s.detail.get(k) for k in ("added", "expires", "thumbprint", "issuer")
        )
    before = parse_ts(old["last_seen"])
    now = parse_ts(seen)
    return old["known_at"] is None and before is not None and now is not None and now - before > AGAIN


def know(conn, sign_id: int, by: str, note: str, now: datetime | None = None) -> None:
    """An Administrator says what a sign is. It covers that one, in that client."""
    conn.execute(
        "UPDATE own_app_signs SET known_at = ?, known_by = ?, note = ? WHERE id = ?",
        (iso(now or datetime.now(UTC)), by, note, sign_id),
    )


OPEN = "s.known_at IS NULL AND s.gone_at IS NULL"


def open_signs(conn) -> list:
    """What nobody has explained yet, worst first, with each client's name."""
    rows = conn.execute(
        f"SELECT s.*, t.name AS client FROM own_app_signs s JOIN tenants t ON t.id = s.tenant_id WHERE {OPEN}"
        " ORDER BY s.last_seen DESC, s.id DESC"
    ).fetchall()
    return sorted(rows, key=lambda r: severity(r["kind"], r["subject"]) != "critical")


# -- In words -----------------------------------------------------------------------------------------------


def only_reads(permission: str) -> bool:
    return re.search(r"\.Read(Basic)?(\.|$)", permission) is not None


# Built-in admin roles that can't change anything (Microsoft's "Entra built-in roles"). Any other is taken for one that
# can: a new one, one a client made (``connection.roles_held`` says so in its name) and one whose name wasn't given.
READING_ROLES = frozenset(
    {
        "Attribute Assignment Reader",
        "Attribute Definition Reader",
        "Attribute Log Reader",
        "Directory Readers",
        "Global Reader",
        "Message Center Privacy Reader",
        "Message Center Reader",
        "Reports Reader",
        "Security Reader",
        "Teams Reader",
        "Usage Summary Reports Reader",
    }
)


def severity(kind: str, subject: str) -> str:
    reads = kind == "address" or (kind == "permission" and only_reads(subject)) or subject in READING_ROLES
    return "high" if reads else "critical"


def what(row) -> str:
    """A sign (an ``own_app_signs`` row) in a few words, without the client's name."""
    detail = json.loads(row["detail"])
    named = f" called {detail['name']}" if detail.get("name") else ""
    where = " on the app registration itself" if detail.get("place") == "registration" else ""
    return {
        "secret": f"A client secret{named} was added to Office Sentry's app{where}",
        "certificate": f"A certificate{named} that isn't Office Sentry's was added to its app{where}",
        "federated": f"Another service{named} is trusted to sign in as Office Sentry's app",
        "permission": f"Office Sentry's app has a permission it never asked for: {row['subject']}"
        + (", which belongs only on its separate Defender app" if row["subject"] in DEFENDERS else ""),
        "role": f"Office Sentry's app has an admin role it never asked for: {row['subject']}",
        "secret_used": "Someone signed in as Office Sentry's app with a client secret",
        "federated_used": "Another service signed in as Office Sentry's app",
        "certificate_used": "Someone signed in as Office Sentry's app with its old certificate"
        if detail.get("old")
        else "Someone signed in as Office Sentry's app with a certificate that isn't its own",
        "address": f"Office Sentry's app was signed in to from {row['subject']}, which isn't this server",
    }[row["kind"]]


@dataclass(frozen=True)
class Told:
    severity: str
    subject: str
    detail: str
    key: str


def to_tell(conn, now: datetime) -> tuple[list[Told], list[int]]:
    """The alerts for what nobody has been told of, and what to mark told (``told``). A client's new addresses are one
    alert, however many there are. The same sign in a second client soon after isn't another: whoever has the app's
    certificate can sign in to every client in one night."""
    new = conn.execute(
        f"SELECT s.*, t.name AS client FROM own_app_signs s JOIN tenants t ON t.id = s.tenant_id WHERE {OPEN}"
        " AND s.told_at IS NULL ORDER BY s.id"
    ).fetchall()
    if not new:
        return [], []
    recent = {
        (r["kind"], r["subject"])
        for r in conn.execute("SELECT kind, subject FROM own_app_signs WHERE told_at >= ?", (iso(now - TOLD_APART),))
        if r["kind"] in ANYWHERE
    }
    groups: dict[tuple, list] = {}
    for row in new:
        if (row["kind"], row["subject"]) in recent:
            continue
        one = row["subject"] if row["kind"] in ANYWHERE and row["kind"] != "address" else row["tenant_id"]
        groups.setdefault((row["kind"], one), []).append(row)
    return [_told(rows) for rows in groups.values()], [r["id"] for r in new]


def told(conn, now: datetime, ids: list[int]) -> None:
    conn.executemany("UPDATE own_app_signs SET told_at = ? WHERE id = ?", [(iso(now), i) for i in ids])


def _told(rows: list) -> Told:
    first = rows[0]
    subject = what(first)
    detail = f"in {_some([r['client'] for r in rows])}"
    if first["kind"] == "address" and len(rows) > 1:
        subject = f"Office Sentry's app was signed in to from {plural(len(rows), 'address', 'addresses')} that aren't "
        subject += "this server's"
        detail = f"in {first['client']}: {_some([r['subject'] for r in rows])}"
    elif len(rows) > 1 and first["kind"] not in ANYWHERE:
        detail = f"in {first['client']}, and {plural(len(rows) - 1, 'more')} like it"
    return Told(severity(first["kind"], first["subject"]), subject, detail, f"own_app:{first['id']}:{len(rows)}")


def _some(names: list[str]) -> str:
    names = list(dict.fromkeys(names))
    more = len(names) - NAMED
    return ", ".join(names[:NAMED]) + (f" and {more} more" if more > 0 else "")


# -- How each client stands ----------------------------------------------------------------------------------------

COLLECTOR, STATUS = "own_app", "own_app_status"
READ, PARTLY, UNLICENSED, REFUSED, FAILED, ABSENT = "read", "partly", "unlicensed", "refused", "failed", "absent"
STALE = timedelta(hours=36)

ATTENTION, CLEAR, LIMITED, UNKNOWN = "attention", "clear", "limited", "unknown"


@dataclass
class Client:
    tenant: object
    state: str
    open: int = 0  # signs nobody has explained
    looked_at: str | None = None
    who: str = "Not looked at yet"  # can sign in as the app
    sign_ins: str = "Not looked at yet"
    through: str | None = None  # the sign-in log was read up to here


@dataclass
class Overview:
    clients: list[Client]
    signs: list
    registrations: list[dict]  # the app registrations we can see: {"client_id", "name", "locked", "owners", "client"}
    unseen: list[dict]  # and those we can't: {"client_id", "name", "admin_centre"}
    addresses: list  # ours, as rows
    unsettled: list[dict]  # where the app was signed in to from while no address was known to be ours

    def count(self, state: str) -> int:
        return sum(c.state == state for c in self.clients)

    @property
    def sentence(self) -> str:
        if self.signs:
            clients = len({s["tenant_id"] for s in self.signs})
            many = len(self.signs) != 1
            return (
                f"{plural(len(self.signs), 'thing')} in {plural(clients, 'client')} "
                f"{'need' if many else 'needs'} explaining."
            )
        if not self.clients:
            return "There are no clients to look at yet."
        if self.count(CLEAR) == len(self.clients):
            return f"Nothing unexpected in {_all(len(self.clients))}."
        if self.count(UNKNOWN) == len(self.clients):
            return "No client has been checked yet."
        return (
            f"Nothing unexpected in what could be checked: {self.count(CLEAR)} of "
            f"{plural(len(self.clients), 'client')} in full."
        )


def _all(n: int) -> str:
    return "your client" if n == 1 else f"any of your {n} clients"


_WHO = {
    READ: "Only Office Sentry",
    ABSENT: "The app isn't in this tenant",
    REFUSED: "Microsoft refused to say",
    FAILED: "Couldn't be read",
}
_SIGN_INS = {
    PARTLY: "Only partly read: too many to list",
    UNLICENSED: "Can't be read without Entra ID P1",
    REFUSED: "Microsoft refused to show them",
    FAILED: "Couldn't be read",
}


def _client(conn, tenant, signs: list, now: datetime) -> tuple[Client, list[dict]]:
    run = store.latest_run(conn, tenant["id"], COLLECTOR)
    done = store.run_objects(conn, run["id"], STATUS) if run else []
    c = Client(tenant, UNKNOWN, open=len(signs), looked_at=run["finished_at"] if run else None)
    if done:
        who = next((s["credentials"] for s in done if s.get("credentials") != READ), READ)
        how = next((s["sign_ins"] for s in done if s.get("sign_ins") != READ), READ)
        c.who = f"{plural(len(signs), 'thing')} to explain" if signs else _WHO.get(who, _WHO[FAILED])
        count = sum(s.get("count") or 0 for s in done)
        c.sign_ins = _SIGN_INS.get(how) or (f"{plural(count, 'sign-in')} since the look before" if count else "None")
        c.through = min((s["through"] for s in done if s.get("through")), default=None)
        fresh = (parse_ts(c.looked_at) or now) >= now - STALE
        if fresh and who == READ:
            c.state = CLEAR if how == READ else LIMITED
    if signs:
        c.state = ATTENTION
    return c, done


def overview(conn, tenants, now: datetime | None = None) -> Overview:
    """How each of ``tenants`` stands, from the last look at it. Nothing here asks Microsoft."""
    now = now or datetime.now(UTC)
    signs = open_signs(conn)
    by_client: dict[int, list] = {}
    for s in signs:
        by_client.setdefault(s["tenant_id"], []).append(s)
    clients, seen, unsettled = [], {}, {}
    known = our_addresses(conn, now)
    for t in tenants:
        c, done = _client(conn, t, by_client.get(t["id"], []), now)
        clients.append(c)
        for s in done:
            if s.get("registration") == READ:
                seen[s["_id"].lower()] = {"locked": s.get("locked"), "owners": s.get("owners") or [], "client": t}
            for address, a in (s.get("unsettled") or {}).items():
                if address not in known:
                    total = _add(unsettled, address, {**a, "address": address})
                    total["clients"] = total.get("clients", 0) + 1
    order = {ATTENTION: 0, UNKNOWN: 1, LIMITED: 2, CLEAR: 3}
    clients.sort(key=lambda c: (order[c.state], c.tenant["name"].casefold()))
    registrations, unseen = [], []
    for c in store.list_connections(conn, None):
        if not c["client_id"]:
            continue
        about = {"client_id": c["client_id"], "name": c["name"], "admin_centre": clouds.get(c["cloud"]).admin_centre}
        if found := seen.get(c["client_id"].lower()):
            registrations.append(about | found)
        else:
            unseen.append(about)
    return Overview(
        clients,
        signs,
        registrations,
        unseen,
        conn.execute("SELECT * FROM own_app_addresses ORDER BY last_seen DESC").fetchall(),
        sorted(unsettled.values(), key=lambda a: a["address"]),
    )
