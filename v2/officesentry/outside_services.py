"""Services the MSP connects Office Sentry to, that it sends client details to: what every one of them shares.

A PSA for tickets, or a documentation tool. An admin gives an address and a key, nothing goes there until they switch
it on, and each integration's own module (which calls ``register``) decides what. Here is what they have in common:

* **The key** (``service_keys``) is sealed to the worker, as the certificate keys and the cloud storage key are
  (``tenant_keys.py``), and bound to its service and address: the portal, which faces the internet, can replace it
  and never read it, and beside another address it doesn't open. Without a worker's key file it's under the portal's
  key. A new address drops the keys saved for the old one, and so does turning the connection off.
* **The work** that needs the key is the worker's. What somebody presses a button for is a ``service_task``: the
  portal queues it (``queue``), the function registered with ``@action`` does it, and the page shows how it went
  (``view``), to nobody else. One that writes has to look for what an earlier try made first, because a worker can stop
  halfway.
* **The address** is https, a host and perhaps a port (``tidy_address``). It's looked up for each request, refused when
  it's internal, and connected to at exactly the address that was checked. A service on the MSP's own network has to
  be named in ``OFFICESENTRY_PRIVATE_SERVICES`` on the server; this machine is refused even then. Redirects aren't
  followed, and nor are addresses in answers.
* **What goes there** is a fixed list (``Call``): the method, the path, its parameters and the names of the fields in
  the body. Anything else is refused before it's sent.
* **Limits.** One on the time a whole request takes, one on the size of its answer. A write that was cut off may have
  happened: ``ServiceError.unsure`` says so, for whoever has to look before trying again.
* **Every Administrator is told** when a service is connected, or its address or key changes (``notice``), before
  anything goes there: ``keys`` hands none out until they are. Nor does it during a lockdown, or the hold after a
  restore, so nothing at all goes out then, whatever asked for it. Work that already has a key stops at its next
  request (``Connection.stopped``).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import requests
from urllib3.util.ssl_match_hostname import CertificateError

from . import gate, outbound, tasks, tenant_keys
from .db import transaction, utcnow
from .schedule import iso, periodic
from .store import atomic
from .text import one_line, readable

log = logging.getLogger(__name__)

PRIVATE_ENV = "OFFICESENTRY_PRIVATE_SERVICES"
SECONDS = 30  # for one request, all of it
MAX_BYTES = 10 * 2**20  # of one answer
KIND = "service_task"
TOLD = "outside_services.told"  # {service: what every Administrator was last told about}
_HOST = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")
_NUMBER = "[0-9]{1,18}"
_OTHER_NAME = (62, 64)  # OpenSSL: the certificate is for another host name, or another IP address


class ServiceError(Exception):
    """Why a service couldn't be used, in words for people. Never holds a key, or the address of a request.

    ``retry``: it may work later. ``unsure``: it was a write, and it may have happened. ``brief``: the same without the
    service's own words and without names, when the message has either: they can repeat what was sent (``for_log``)."""

    def __init__(self, message: str, retry: bool = False, unsure: bool = False, brief: str = ""):
        super().__init__(message)
        self.retry, self.unsure, self.brief = retry, unsure, brief


def for_log(exc: ServiceError, name: str, address: str) -> str:
    """Why, for the activity log and a task's error. Both are in the support package, so this is ``exc.brief`` where
    there is one, and never has the service's address, which the package only leaves out while it's today's."""
    said, host = (exc.brief or str(exc))[:500], urlsplit(address).hostname
    return f"Couldn't connect to {name}. Its settings page says why." if host and host in said.lower() else said


@dataclass(frozen=True)
class Service:
    key: str  # "hudu": in the database, the activity log and page addresses
    name: str  # "Hudu"
    revoke: tuple[str, ...]  # how to replace the key there, for the checklist after a break-in
    page: str  # its settings page's endpoint
    held: str  # what a copied server gives away, "The Hudu API key"


SERVICES: dict[str, Service] = {}


def register(service: Service) -> Service:
    SERVICES[service.key] = service
    return service


# -- Addresses -----------------------------------------------------------------------------------------------------


def tidy_address(typed: str) -> tuple[str, str | None]:
    """The address an admin typed as it's kept ("https://hudu.msp.example"), and why it can't be used. A name
    without https:// is fine; anything after the host isn't part of it."""
    wrong = "That address isn't valid. Enter it like https://service.yourmsp.example."
    text = typed.strip()
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return "", wrong
    if parts.scheme != "https":
        return "", "The address must start with https://."
    if parts.username is not None or parts.password is not None:
        return "", "Enter the address on its own, without a user name or password in it."
    host = (parts.hostname or "").rstrip(".")
    if not _HOST.fullmatch(host) or port == 0:
        return "", wrong
    if parts.path.strip("/") or parts.query or parts.fragment:
        return "", f"Enter only the start of the address: https://{host}."
    return f"https://{host}" + (f":{port}" if port not in (None, 443) else ""), None


def private_hosts() -> frozenset[str]:
    """The hosts the server's settings say may be on the MSP's own network."""
    return frozenset(h.lower().rstrip(".") for h in re.split(r"[,\s]+", os.environ.get(PRIVATE_ENV, "")) if h)


def _find(host: str, port: int) -> str:
    return outbound.service_address(host, port, private_hosts())


def _internal(exc: outbound.NotPublic) -> str:
    said = f"{exc.host} resolves to an internal address ({exc.address}), so it was not called. "
    if exc.host.lower() in private_hosts():
        return said + "Office Sentry never calls its own server, or an address that only a cloud's own services have."
    return said + f"If it's on your own network, name it in {PRIVATE_ENV} on the server."


# -- Requests ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Call:
    """A request Office Sentry may make: ``#`` in the path stands for a whole number."""

    method: str
    path: str  # without the first slash
    fields: tuple[str, ...] = ()  # every name the body may have, "company.id" for one inside another
    params: tuple[str, ...] = ()
    changes: bool = True  # False for a POST that changes nothing there: signing in, a search

    def fits(self, method: str, path: str) -> bool:
        pattern = _NUMBER.join(re.escape(p) for p in self.path.split("#"))
        return method == self.method and re.fullmatch(pattern, path) is not None


@dataclass(frozen=True)
class Answer:
    status: int
    data: object = None  # the JSON, or None when it wasn't JSON
    headers: dict = field(default_factory=dict)  # names in lower case


def _is_body(body) -> bool:
    """Whether it's an object, or a list of them: what has names to check."""
    return isinstance(body, dict) or (isinstance(body, list) and all(isinstance(item, dict) for item in body))


def _bad_certificate(exc: BaseException | None, address: str) -> str:
    """What was wrong with the certificate, to follow the service's name, when that's why TLS failed: before anything
    was sent. "" for any other reason. ``requests`` and ``urllib3`` keep it in their arguments."""
    while isinstance(exc, BaseException):
        if isinstance(exc, CertificateError) or getattr(exc, "verify_code", None) in _OTHER_NAME:
            host = urlsplit(address).hostname
            return f"'s certificate is for another name, not {host}. Enter the address that's on the certificate."
        if isinstance(exc, ssl.SSLCertVerificationError):
            return f" has no valid certificate for {address}."
        inner = getattr(exc, "reason", None)
        exc = inner if isinstance(inner, BaseException) else next(iter(exc.args), None)
    return ""


def _names(body, inside: str = "") -> set[str]:
    """Every field name in a body, however deep, "company.id" for one inside another. A list's items count as if
    they were there instead of it."""
    if isinstance(body, list | tuple) and body:
        return {n for item in body for n in _names(item, inside)}
    if isinstance(body, dict) and body:
        return {n for k, v in body.items() for n in _names(v, f"{inside}.{k}" if inside else str(k))}
    return {inside} if inside else set()


class Connection:
    """One service at one address, and the only ``calls`` that may be made there. ``stopped`` says why nothing may be
    sent just now, or "": it's asked before every request, so work that's under way stops too."""

    def __init__(
        self,
        name: str,
        address: str,
        calls: tuple[Call, ...],
        error: type[ServiceError] = ServiceError,
        stopped: Callable[[], str] = lambda: "",
    ):
        self.name, self.address, self.calls, self.error, self.stopped = name, address, calls, error, stopped

    def call(
        self,
        method: str,
        path: str,
        *,
        headers: dict | None = None,
        params: dict | None = None,
        body: dict | list | None = None,
        form: bool = False,
        seconds: float = SECONDS,
    ) -> Answer:
        """Make one request. Raises ``error`` when there's no usable answer; the caller judges the status.
        ``form`` sends the body as a form instead of JSON."""
        allowed = next((c for c in self.calls if c.fits(method, path)), None)
        fits = allowed and (body is None or (allowed.fields and _is_body(body) and _names(body) <= {*allowed.fields}))
        if not fits or set(params or {}) - set(allowed.params):
            log.error("Refused to send a request to %s that isn't one of its calls: %s", self.name, method)
            raise self.error(f"Office Sentry doesn't send that to {self.name}.")
        if why := self.stopped():
            raise self.error(why, retry=True)
        writes = method != "GET" and allowed.changes
        perhaps = " It may still have got what was sent." if writes else ""
        try:
            got = outbound.request(
                method,
                f"{self.address}/{path}",
                seconds=seconds,
                max_bytes=MAX_BYTES,
                headers={"Accept": "application/json", "User-Agent": "OfficeSentry", **(headers or {})},
                params=params,
                json=None if form else body,
                data=body if form else None,
                find=_find,
            )
        except outbound.LookupFailed:
            raise self.error(f"Couldn't look up {urlsplit(self.address).hostname}.", retry=True) from None
        except outbound.NotPublic as exc:
            raise self.error(_internal(exc)) from None
        except (outbound.TooSlow, requests.Timeout):
            message = f"{self.name} didn't answer within {seconds:g} seconds.{perhaps}"
            raise self.error(message, retry=True, unsure=writes) from None
        except outbound.TooLarge:
            message = f"{self.name}'s answer was too long, so it wasn't read.{perhaps}"
            raise self.error(message, unsure=writes) from None
        except (requests.RequestException, OSError) as exc:  # its text can name the request: keep only the type
            if wrong := _bad_certificate(exc, self.address):
                raise self.error(f"{self.name}{wrong}", retry=True) from None
            message = f"The connection to {self.name} failed ({type(exc).__name__}).{perhaps}"
            raise self.error(message, retry=True, unsure=writes) from None
        except UnicodeEncodeError:  # a key or a parameter that can't go in a request
            raise self.error(f"Something saved for {self.name} has characters that can't be sent.") from None
        except ValueError:  # a redirect to what isn't an address
            message = f"{self.name}'s answer couldn't be read. Check its address.{perhaps}"
            raise self.error(message, unsure=writes) from None
        if 300 <= got.status < 400:
            message = f"{self.name} answered with a redirect (HTTP {got.status}), which isn't followed. "
            raise self.error(f"{message}Check its address.{perhaps}", unsure=writes)
        try:
            return Answer(got.status, json.loads(got.body), got.headers)
        except (ValueError, RecursionError):
            return Answer(got.status, None, got.headers)


# -- Keys ----------------------------------------------------------------------------------------------------------


def _bound_to(service: str, name: str, address: str) -> str:
    return f"service_keys:{service}:{name}:{address}"


def save_key(conn, vault, service: str, name: str, address: str, secret: str) -> None:
    """Store a key for the service at ``address``, and drop what was kept for it at any other. Raises ``ServiceError``
    for one that can't be a key."""
    if not re.fullmatch("[!-~]+", secret):
        raise ServiceError(
            "That key has a space, a curly quote or another character that keys don't have. Copy it again."
        )
    public = tenant_keys.published(conn)
    kept = tenant_keys.seal(public, secret, _bound_to(service, name, address)) if public else vault.encrypt(secret)
    with atomic(conn):
        moved(conn, service, address)
        conn.execute(
            "INSERT INTO service_keys (service, name, address, value_enc, change, changed_at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (service, name) DO UPDATE SET value_enc = excluded.value_enc, change = excluded.change,"
            " changed_at = excluded.changed_at",
            (service, name, address, kept, secrets.token_hex(8), utcnow()),
        )


def moved(conn, service: str, address: str) -> int:
    """Drop the keys saved for the service at any other address. Returns how many there were."""
    return conn.execute("DELETE FROM service_keys WHERE service = ? AND address <> ?", (service, address)).rowcount


def forget(conn, service: str) -> None:
    """Drop every key of the service: the connection was turned off."""
    conn.execute("DELETE FROM service_keys WHERE service = ?", (service,))


def saved(conn, service: str, address: str) -> frozenset[str]:
    """The names of the keys there are for the service at ``address``."""
    rows = conn.execute("SELECT name FROM service_keys WHERE service = ? AND address = ?", (service, address))
    return frozenset(r["name"] for r in rows)


def _stopped(conn) -> str:
    return f"{gate.why_quiet(conn)}." if gate.quiet(conn) else ""


def keys(conn, vault, service: str, address: str) -> dict[str, str]:
    """The keys for the service at ``address``, by name. In the worker: the portal can't open a sealed one. Raises
    ``ServiceError`` while nothing may be sent, or before every Administrator was told of the connection (``notice``).
    ``open_connection`` gives them with the only place they may go."""
    if why := _stopped(conn):
        raise ServiceError(why, retry=True)
    now = next((c for c in connected(conn) if c["service"].key == service), None)
    if now and _told(conn).get(service) != [now["address"], now["change"]]:
        first = "Every Administrator is told about this connection first. Try again in a minute."
        raise ServiceError(first, retry=True)
    found = {}
    for row in conn.execute("SELECT * FROM service_keys WHERE service = ? AND address = ?", (service, address)):
        try:
            found[row["name"]] = _open(vault, row)
        except Exception as exc:  # another server's key after a restore, or a row somebody changed
            name = SERVICES[service].name if service in SERVICES else service
            raise ServiceError(f"The saved {name} key can't be opened on this server. Enter it again.") from exc
    return found


def open_connection(
    conn, vault, service: str, address: str, calls: tuple[Call, ...], error: type[ServiceError] = ServiceError
) -> tuple[Connection, dict[str, str]]:
    """The service at ``address`` and the keys for it, together, so that they can't go anywhere else."""
    try:
        found = keys(conn, vault, service, address)
    except ServiceError as exc:
        raise error(str(exc), retry=exc.retry) from exc
    return Connection(SERVICES[service].name, address, calls, error, lambda: _stopped(conn)), found


def _open(vault, row) -> str:
    if not tenant_keys.is_sealed(row["value_enc"]):
        return vault.decrypt(row["value_enc"])
    if vault.tenant_keys is None:
        raise tenant_keys.TenantKeyError("only the worker can open it")
    return vault.tenant_keys.open(row["value_enc"], _bound_to(row["service"], row["name"], row["address"]))


def reseal(conn, vault, look: bool = False) -> bool:
    """Seal every key to the worker's current one, as ``tenant_keys.reseal`` does the certificate keys. Returns
    whether any changed, or with ``look`` whether any would. One that can't be opened is left, and said when it's
    next needed."""
    held, changed = vault.tenant_keys, False
    if held is None:
        return False
    for row in conn.execute("SELECT * FROM service_keys ORDER BY id").fetchall():
        value = row["value_enc"]
        if tenant_keys.is_sealed(value) and tenant_keys.sealed_to(value) == held.ids[0]:
            continue
        try:
            secret = _open(vault, row)
        except Exception:
            log.debug("Couldn't open the key %s of %s", row["name"], row["service"])
            continue
        changed = True
        if not look:
            sealed = held.seal(secret, _bound_to(row["service"], row["name"], row["address"]))
            conn.execute(
                "UPDATE service_keys SET value_enc = ? WHERE id = ? AND value_enc = ? AND address = ?",
                (sealed, row["id"], value, row["address"]),
            )
    return changed


def connected(conn) -> list[dict]:
    """The services with a key saved: ``{"service": Service, "address", "change"}``. ``change`` is another one each
    time any of its keys is saved."""
    found: dict[str, dict] = {}
    for r in conn.execute("SELECT service, address, change FROM service_keys ORDER BY service, name"):
        if r["service"] in SERVICES:
            one = found.setdefault(r["service"], {"service": SERVICES[r["service"]], "address": "", "change": ""})
            one["address"], one["change"] = r["address"], one["change"] + r["change"]
    return list(found.values())


# -- Work for the worker -------------------------------------------------------------------------------------------

ACTIONS: dict[tuple[str, str], Callable[[tasks.TaskContext], str]] = {}


def action(service: str, what: str):
    """Register what the worker does for a button on the service's page. It returns a sentence for the page, or raises
    ``ServiceError``. ``ctx.payload`` has what ``queue`` was given."""

    def decorator(fn):
        ACTIONS[service, what] = fn
        return fn

    return decorator


def queue(conn, service: str, what: str, user: str, **payload) -> int:
    """Have the worker do ``what``. Pressed again by the same person while it waits or runs, it's the same task,
    unless the payload is another. That's kept in the database for a month: never a key. Raises ``ServiceError`` while
    nothing may be sent."""
    if (service, what) not in ACTIONS:
        raise ValueError(f"no action {what!r} for {service!r}")
    if gate.quiet(conn):
        raise ServiceError(f"{gate.why_quiet(conn)}.")
    payload |= {"service": service, "what": what}
    same = hashlib.sha256(json.dumps([user, payload], sort_keys=True).encode()).hexdigest()[:32]
    return tasks.enqueue(
        conn,
        KIND,
        key=f"{KIND}:{service}:{what}:{same}",
        payload=payload,
        priority=tasks.PRIORITY_WAITING,
        user=user,
    )


def view(conn, task_id: int | None, service: str, user: str) -> dict | None:
    """What the page says about a task ``user`` queued, as ``signin_checks.view`` does, or None when it isn't one of
    theirs for the service."""
    task = conn.execute(
        "SELECT * FROM tasks WHERE id = ? AND kind = ? AND requested_by = ?", (task_id or 0, KIND, user)
    ).fetchone()
    if task is None or not (task["key"] or "").startswith(f"{KIND}:{service}:"):
        return None
    what = json.loads(task["payload"] or "{}").get("what")
    shown = {"id": task["id"], "what": what, "pending": task["status"] in tasks.PENDING, "ok": None}
    if shown["pending"]:
        waiting = f"{gate.why_quiet(conn)}." if gate.quiet(conn) else "Waiting for the background worker…"
        return shown | {"text": waiting if task["status"] == "queued" else task["progress"] or "Working on it…"}
    result = json.loads(task["result"] or "{}")
    text = result.get("text") or task["error"] or "It didn't finish. Try again."
    return shown | {"ok": bool(result.get("ok")), "text": text}


@tasks.handler(KIND)
def _run(ctx) -> dict:
    fn = ACTIONS.get((ctx.payload.get("service"), ctx.payload.get("what")))
    if fn is None:
        raise tasks.TaskFailed("Office Sentry can't do that any more.")
    try:
        notice(ctx.conn, ctx.cfg)  # not up to a minute later: it could be disconnected by then
        return {"ok": True, "text": fn(ctx)}
    except ServiceError as exc:
        tasks._rollback(ctx.conn)
        return {"ok": False, "text": str(exc)}


# -- Telling every Administrator -----------------------------------------------------------------------------------


def _told(conn) -> dict:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (TOLD,)).fetchone()
    try:
        found = json.loads(row[0]) if row else {}
    except ValueError:
        found = {}
    return found if isinstance(found, dict) else {}


def _by(conn, service: str) -> str:
    """Who the activity log says last changed the service's settings, in words: its "<key>_settings_..." entries."""
    row = conn.execute(
        "SELECT CAST(username AS BLOB) AS username, CAST(ip AS BLOB) AS ip FROM audit_log"
        " WHERE ts >= ? AND substr(action, 1, ?) = ? ORDER BY id DESC LIMIT 1",
        (iso(datetime.now(UTC) - timedelta(minutes=15)), len(f"{service}_settings_"), f"{service}_settings_"),
    ).fetchone()
    if row is None:
        return "the activity log doesn't say who did it"
    who = f"by {readable(row['username'], 256)}"
    return f"{who}, from {readable(row['ip'], 64)}" if row["ip"] else who


def notice(conn, cfg) -> int:
    """Tell every Administrator about each service whose address or key isn't the one they were last told about.
    Returns how many. The worker looks for itself, so a change that isn't in the activity log is told too."""
    now = {c["service"].key: [c["address"], c["change"]] for c in connected(conn)}
    if now == _told(conn):
        return 0
    from . import portal_alerts  # it reaches this module through the key checklist

    with transaction(conn, immediate=True):
        now, was, told = {c["service"].key: c for c in connected(conn)}, _told(conn), 0
        for key, c in now.items():
            before, name, address = was.get(key), c["service"].name, one_line(c["address"])
            if before == [c["address"], c["change"]]:
                continue
            if not isinstance(before, list) or len(before) != 2:
                what = f"{name} was connected, at {address}. Office Sentry can send it client details"
            elif before[0] != c["address"]:
                what = f"{name} is now at another address: {address}. Office Sentry can send it client details"
            else:
                what = f"The {name} key was changed, so another account may get what's sent to {address}"
            changed = f"service:{key}:{c['change']}"
            portal_alerts.tell(conn, cfg, "services", "high", what, _by(conn, key), changed)
            told += 1
        value = json.dumps({k: [c["address"], c["change"]] for k, c in now.items()})
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (TOLD, value),
        )
    return told


@periodic("outside_services")
def _job(ctx) -> None:
    """Registered with the worker through ``worker.JOB_MODULES``."""
    notice(ctx.conn, ctx.cfg)
