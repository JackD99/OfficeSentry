"""The Defender app: a second small app that reads Defender for Endpoint, for the clients that have it.

Why it isn't in the shared app: Microsoft's consent page asks for everything an app lists, across every API, and
refuses the lot (AADSTS650052) in a tenant that has never had one of them. There, Defender's four permissions would
stop a client without Defender for Endpoint approving anything, and stop new clients being connected at all.

The app is an ``app_connections`` row of kind ``defender`` per Microsoft cloud, made by the setup wizard (``app_setup``,
purpose "defender") or by hand, with a certificate of its own replaced like the shared app's (``cert_lifecycle``). It
asks for ``entra.DEFENDER_PERMISSIONS`` and nothing else, and no role in the client's tenant.

Each client (``defender_approvals``, a row once it's asked): an admin sends its link (``mark_sent``), its Global
Administrator approves and comes back (``client_approved``: noted, never believed), and a ``defender_check`` task signs
in as the app (``confirm``). Microsoft puts the permissions a tenant granted in the token, so that one sign-in says
which are approved and nothing in the client's data is read. Only it sets ``consented_at``. The ``defender_checks``
periodic job (``defender_jobs.py``) asks again while it waits, and once a week after that, to notice a client that
removed the app.

A client that never approves keeps every report it has: only the ones that need Defender say they're waiting.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta

import jwt

from . import clouds, store, tasks, tenant_keys
from .capabilities import working_sku
from .connection_check import explain
from .db import audit, transaction, utcnow
from .defender_api import DefenderAccessDenied, DefenderClient, DefenderError
from .devices import parse_ts
from .entra import DEFENDER_APP_ID, DEFENDER_PERMISSIONS, label
from .msauth import TokenError, certificate_token_provider, shared_certificate_token_provider

NAME = "Office Sentry for Defender (read-only)"  # the app's name in Entra
ACTOR = "Defender app"
COLLECTOR = "software_weaknesses"  # what reads it (collectors/software_weaknesses.py)
PERMISSIONS = {label(DEFENDER_APP_ID, name): name for name in DEFENDER_PERMISSIONS}

# Service plans that come with the vulnerability data, by Microsoft's documentation: Defender for Endpoint Plan 2,
# Defender for Business and Defender Vulnerability Management. Plan 1 (MDE_LITE) doesn't.
PLANS = frozenset({"WINDEFATP", "MDE_SMB", "TVM_PREMIUM_1"})

# How often a client is checked by signing in (``due``), as for the shared app's approval.
CHECK_SOON = timedelta(minutes=2)  # just after the client came back from the consent page...
SOON_FOR = timedelta(hours=1)  # ...for this long,
CHECK_APPROVED = timedelta(minutes=30)  # then this often...
APPROVED_FOR = timedelta(days=7)  # ...for this long.
CHECK_SENT = timedelta(hours=1)  # A sent link nobody has come back from yet...
SENT_FOR = timedelta(days=30)  # ...for this long.
CHECK_CONFIRMED = timedelta(days=7)  # Once approved: is it still?

# What the client is approving, in their words (its email and page).
CLIENT_WORDS = (
    "The computers and phones Defender for Endpoint protects.",
    "The software on each one, and when support for it ends.",
    "Known weaknesses in that software, and the updates Microsoft recommends.",
)
NEVER_READS = (
    "Files, emails, messages or browsing history.",
    "Anything it could change: it has no permission to write, and no role in your Microsoft 365.",
)


class DefenderAppError(Exception):
    """Something the admin asked for can't be done; the message says why, in words for people."""


# -- The app ---------------------------------------------------------------------------------------------------


def off_main_key(connection_id: int) -> str:
    """The setting that holds the client ID of the app they were taken off, for a main app connection. It's named by the
    connection because a support package has the names of settings in it, and leaves client IDs out."""
    return f"defender_off_main.{connection_id}"


def on_main(conn, connection) -> bool:
    """Whether the main app in the MSP's own tenant seems to ask for this app's permissions: a client has granted them
    to it, which it couldn't have unless the app asked, and nobody has had Office Sentry take them off since. What a
    client granted stays granted there, which does no harm: they only read, and the main app doesn't use them."""
    client_id = (connection["client_id"] or "").lower()
    if not client_id or shared_with_main(conn, client_id):
        return False
    done = conn.execute("SELECT value FROM settings WHERE key = ?", (off_main_key(connection["id"]),)).fetchone()
    if done and done["value"] == client_id:
        return False
    for t in conn.execute("SELECT id FROM tenants WHERE connection_id = ?", (connection["id"],)):
        run = store.latest_run(conn, t["id"], "connection")
        for result in store.run_objects(conn, run["id"], "connection") if run else []:
            if (result.get("client_id") or "").lower() == client_id and PERMISSIONS.keys() & {
                *(result.get("other") or [])
            }:
                return True
    return False


def shared_with_main(conn, client_id: str) -> bool:
    """Whether one app registration was set up as both, which isn't allowed any more: then it needs the permissions."""
    return any((c["client_id"] or "").lower() == client_id.lower() for c in connections(conn))


def taken_off_main(conn, connection) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        (off_main_key(connection["id"]), connection["client_id"].lower()),
    )


def connections(conn) -> list:
    return store.list_connections(conn, kind=store.DEFENDER)


def connection_for(conn, cloud: str):
    """The Defender app for ``cloud``: one with a client ID first, else one waiting for it, else None."""
    return conn.execute(
        "SELECT * FROM app_connections WHERE kind = 'defender' AND cloud = ? ORDER BY client_id IS NULL, id LIMIT 1",
        (cloud,),
    ).fetchone()


def ready_connection(conn, cloud: str):
    """The Defender app for ``cloud`` that has its client ID, or None."""
    found = connection_for(conn, cloud)
    return found if found is not None and found["client_id"] else None


def enabled(conn) -> bool:
    """Whether there's an app to ask clients to approve. Until there is, nothing about it shows on a client."""
    return any(c["client_id"] for c in connections(conn))


def app_changed(conn, connection_id: int, old_client_id: str, user: str) -> int:
    """The connection now names another app registration: approvals of the old one say nothing about it, and links
    already sent name the old one. Each client on it goes back to Not asked. Returns how many that was."""
    rows = conn.execute("SELECT tenant_id FROM defender_approvals WHERE connection_id = ?", (connection_id,)).fetchall()
    for r in rows:
        conn.execute("DELETE FROM defender_approvals WHERE tenant_id = ?", (r["tenant_id"],))
        audit(conn, user, "defender_consent_reset", r["tenant_id"], f"the app's client ID changed from {old_client_id}")
    return len(rows)


# -- Each client -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class State:
    key: str
    label: str
    tone: str  # pill tone
    detail: str  # one sentence: what's happening or what's next


def row_for(conn, tenant_id: int):
    return conn.execute("SELECT * FROM defender_approvals WHERE tenant_id = ?", (tenant_id,)).fetchone()


def granted(row) -> list[str]:
    """The permissions (``PERMISSIONS`` labels) the client has approved, as its last sign-in said."""
    if row is None or not row["consented_at"]:
        return []
    try:
        said = json.loads(row["granted"] or "[]")
    except ValueError:
        return []
    return [p for p, name in PERMISSIONS.items() if isinstance(said, list) and name in said]


def awaiting(conn, tenant_id: int, *permissions: str) -> list[str]:
    """Which of ``permissions`` the client is still to approve, in the order given."""
    have = granted(row_for(conn, tenant_id))
    return [p for p in permissions if p in PERMISSIONS and p not in have]


def state(row) -> State:
    """Where the client has got, from its ``defender_approvals`` row (or None)."""
    if row is not None and row["consented_at"]:
        if missing := [p for p in PERMISSIONS if p not in granted(row)]:
            names = ", ".join(PERMISSIONS[p] for p in missing)
            return State(
                "partly",
                "Partly approved",
                "warn",
                f"The client hasn't approved {names}. Send the link again: they may have approved an earlier version.",
            )
        return State("approved", "Approved", "ok", "Office Sentry reads Defender for Endpoint every night.")
    error = row["check_error"] if row is not None else None
    if row is not None and row["approved_at"]:  # someone came back saying so: not confirmed until a sign-in works
        detail = (
            f"The client says they approved, but Office Sentry can't sign in yet. {error}"
            if error and (row["checked_at"] or "") >= row["approved_at"]
            else "The client says they approved. Office Sentry is signing in to confirm."
        )
        return State("confirming", "Confirming", "accent", detail)
    if row is not None and row["sent_at"]:
        return State("sent", "Sent", "info", "Waiting for the client's Global Administrator to approve it.")
    if row is not None and error:  # it was approved, and isn't any more
        return State("removed", "Removed", "warn", error)
    return State("not_asked", "Not asked", "info", "Send the client its approval link.")


STATES = ("partly", "removed", "confirming", "sent", "approved", "not_asked")  # the order lists show them in


def licensed(skus: list[dict] | None) -> bool | None:
    """Whether a licence the client holds includes Defender's vulnerability data; None when its licences aren't known.
    A no isn't proof: Defender for Servers, bought through Azure, gives the same data and isn't a licence here."""
    if skus is None:
        return None
    return any(
        isinstance(plan, dict) and plan.get("servicePlanName") in PLANS
        for sku in skus
        if isinstance(sku, dict) and working_sku(sku)
        for plan in sku.get("servicePlans") or []
    )


def has_licence(conn, tenant_id: int) -> bool | None:
    run = store.latest_run(conn, tenant_id, "tenant_profile")
    return licensed(store.run_objects(conn, run["id"], "subscribed_sku") if run else None)


def problem(conn, tenant) -> str | None:
    """Why the client can't be asked yet, or None when its link can be sent."""
    cloud = clouds.of(tenant)
    if not cloud.defender:
        return f"Microsoft doesn't offer Defender for Endpoint's data in {cloud.label}."
    if ready_connection(conn, cloud.key) is None:
        return f"No Defender app is set up for {cloud.label} yet (Settings, Defender for Endpoint)."
    if not tenant["consented_at"]:
        return "Connect the client first: this adds to the reports Office Sentry already makes for it."
    return None


def _upsert(conn, tenant_id: int, **values) -> None:
    columns = ", ".join(values)
    marks = ", ".join("?" * len(values))
    updates = ", ".join(f"{k} = excluded.{k}" for k in values)
    conn.execute(
        f"INSERT INTO defender_approvals (tenant_id, created_at, {columns}) VALUES (?, ?, {marks})"
        f" ON CONFLICT (tenant_id) DO UPDATE SET {updates}",
        (tenant_id, utcnow(), *values.values()),
    )


def mark_sent(conn, tenant, user: str, sent: bool = True) -> None:
    """Record that the client was sent its link, or take that back."""
    with transaction(conn, immediate=True):
        found = connection_for(conn, clouds.of(tenant).key)
        _upsert(
            conn,
            tenant["id"],
            sent_at=utcnow() if sent else None,
            sent_by=user if sent else None,
            connection_id=found["id"] if found else None,
        )
        audit(conn, user, "defender_link_sent" if sent else "defender_link_unsent", tenant["id"])


def client_approved(conn, tenant) -> None:
    """Someone came back from the client's link saying they approved. Not proof: note it, and queue the sign-in that
    is."""
    found = connection_for(conn, clouds.of(tenant).key)
    _upsert(conn, tenant["id"], approved_at=utcnow(), connection_id=found["id"] if found else None)
    queue_check(conn, tenant["id"], priority=tasks.PRIORITY_WAITING)


# -- Signing in ------------------------------------------------------------------------------------------------


def _sign_in(vault, tenant, connection, provider=certificate_token_provider):
    """A sign-in as the app to the client's own tenant, for Defender for Endpoint and nothing else."""
    cloud = clouds.of(tenant)
    return provider(
        tenant["tenant_ref"],
        connection["client_id"],
        tenant_keys.private_key(vault, connection),
        connection["thumbprint"],
        cloud.defender_resource,
        cloud.key,
    )


def client_for(conn, vault, tenant, session=None, limiter=None) -> DefenderClient:
    """Defender's API for a client that has approved the app (``worker.default_defender_factory``). Refused before
    Microsoft is asked for one that hasn't."""
    cloud = clouds.of(tenant)
    connection = ready_connection(conn, cloud.key) if cloud.defender else None
    if connection is None or not granted(row_for(conn, tenant["id"])):
        raise DefenderAccessDenied(401, "not_approved", "the client hasn't approved the Defender app")
    provider = _sign_in(vault, tenant, connection, shared_certificate_token_provider)

    def token() -> str:
        try:
            return provider()
        except TokenError as exc:
            if exc.code == "network_error":
                raise DefenderError(0, exc.code, exc.message) from exc
            raise DefenderAccessDenied(401, exc.code, exc.message) from exc

    return DefenderClient(
        token,
        session=session,
        cloud=cloud.key,
        limiter=limiter,
        app=connection["client_id"],
        tenant=tenant["tenant_ref"],
    )


def _roles(token: str) -> list[str]:
    """The permissions Microsoft put in the token: those the tenant has granted. It came straight from Microsoft over
    TLS and only says what to show, so its signature isn't checked; Defender checks it on every call."""
    try:
        roles = jwt.decode(token, options={"verify_signature": False}).get("roles")
    except jwt.InvalidTokenError:
        return []
    return [r for r in DEFENDER_PERMISSIONS if isinstance(roles, list) and r in roles]


# Sign-in refusals that mean the app isn't in the client's tenant, or can't be used there. Anything else (an expired
# certificate, say) is the MSP's to fix, and says nothing about the client's approval.
NOT_IN_TENANT = {"AADSTS700016", "AADSTS7000229", "AADSTS65001", "AADSTS7000112"}
NO_SERVICE = {"AADSTS650052", "AADSTS500011"}  # Defender for Endpoint itself isn't in the tenant
NO_DEFENDER = "Microsoft says this client has never had Defender for Endpoint, so there's nothing there to read."
NOT_APPROVED = "The client hasn't approved the Defender app yet."
REMOVED = "The client has removed or disabled the Defender app in their Microsoft 365. Send them the link again."


@dataclass
class Outcome:
    ok: bool
    message: str


def confirm(conn, vault, tenant) -> Outcome:
    """Sign in to the client as the Defender app and read, from the token, which permissions it granted. Records the
    approval, and queues a first collection, when that's new; forgets it when the client has removed the app."""
    row = row_for(conn, tenant["id"])
    if row is None:
        return Outcome(False, "The client hasn't been asked to approve the Defender app.")
    if why := problem(conn, tenant):
        _upsert(conn, tenant["id"], checked_at=utcnow(), check_error=why)
        return Outcome(False, why)
    connection = ready_connection(conn, clouds.of(tenant).key)
    try:
        roles = _roles(_sign_in(vault, tenant, connection)())
    except TokenError as exc:
        if exc.code == "network_error":
            return _refused(conn, tenant, "Office Sentry couldn't reach Microsoft. It tries again shortly.")
        known = explain(exc.message, exc.code)
        if known is not None and known.code in NO_SERVICE:
            return _refused(conn, tenant, NO_DEFENDER, gone=True)
        if known is not None and known.code not in NOT_IN_TENANT:
            return _refused(conn, tenant, str(known))
        return _refused(conn, tenant, gone=True)
    if not roles:
        return _refused(conn, tenant, gone=True)
    with transaction(conn, immediate=True):
        before = row_for(conn, tenant["id"])
        if before is None:  # taken back, or the client deleted, meanwhile
            return Outcome(False, "The client is no longer asked to approve the Defender app.")
        now = utcnow()
        _upsert(
            conn,
            tenant["id"],
            connection_id=connection["id"],
            consented_at=before["consented_at"] or now,
            granted=json.dumps(roles),
            checked_at=now,
            check_error=None,
        )
        new = set(roles) - {PERMISSIONS[p] for p in granted(before)}
        if new:
            audit(conn, ACTOR, "defender_app_approved", tenant["id"], ", ".join(roles))
    if new:
        _collect(conn, tenant)
    return Outcome(True, "The client approved the Defender app.")


def _refused(conn, tenant, why: str = "", gone: bool = False) -> Outcome:
    """The sign-in said nothing was approved. ``gone``: Microsoft says the client hasn't approved the app, so an
    approval recorded earlier isn't there any more; otherwise it may be, and is kept."""
    with transaction(conn, immediate=True):
        row = row_for(conn, tenant["id"])
        if row is None:
            return Outcome(False, NOT_APPROVED)
        gone = gone and bool(row["consented_at"])
        message = why or (REMOVED if gone else NOT_APPROVED)
        _upsert(conn, tenant["id"], checked_at=utcnow(), check_error=message[:500])
        if gone:
            conn.execute(
                "UPDATE defender_approvals SET sent_at = NULL, sent_by = NULL, approved_at = NULL, consented_at = NULL,"
                " granted = NULL WHERE tenant_id = ?",
                (tenant["id"],),
            )
            audit(conn, ACTOR, "defender_app_removed", tenant["id"], message)
    return Outcome(False, message)


def _collect(conn, tenant) -> None:
    from .collectors import REGISTRY

    if COLLECTOR in REGISTRY and tenant["enabled"] and not tenant["archived_at"]:
        store.enqueue_run(conn, tenant["id"], COLLECTOR, requested_by=ACTOR)


def queue_check(conn, tenant_id: int, priority: int = tasks.PRIORITY_BACKGROUND, user: str | None = None) -> int:
    return tasks.enqueue(
        conn, "defender_check", key=f"defender_check:{tenant_id}", tenant_id=tenant_id, priority=priority, user=user
    )


@tasks.handler("defender_check")
def _check_task(ctx: tasks.TaskContext) -> dict:
    tenant = ctx.tenant
    if tenant is None or not tenant["enabled"] or tenant["archived_at"]:
        return {"skipped": "gone, paused or archived"}
    return {"ok": confirm(ctx.conn, ctx.vault, tenant).ok}


def due(conn, now: datetime) -> list[int]:
    """Active clients to sign in to now: waiting for their approval to be confirmed, or confirmed a while ago."""
    if not enabled(conn):
        return []
    out = []
    for r in conn.execute(
        "SELECT d.* FROM defender_approvals d JOIN tenants t ON t.id = d.tenant_id"
        " WHERE t.enabled = 1 AND t.archived_at IS NULL"
    ):
        approved, sent, checked = parse_ts(r["approved_at"]), parse_ts(r["sent_at"]), parse_ts(r["checked_at"])
        if r["consented_at"]:
            every = CHECK_CONFIRMED
        elif approved and now - approved <= APPROVED_FOR:
            every = CHECK_SOON if now - approved <= SOON_FOR else CHECK_APPROVED
        elif sent and now - sent <= SENT_FOR:
            every = CHECK_SENT
        else:
            continue
        if checked is None or now - checked >= every:
            out.append(r["tenant_id"])
    return out
