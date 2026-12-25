"""Azure, for the clients it's switched on for.

Off for every client until a member of staff switches it on for one (``azure_access``, one row per client). It needs
no new permission on the app and no new approval link. The client gives Office Sentry's app Azure's own **Reader**
role, once, on the management group above its subscriptions or on a single subscription, and can take it away again
there. ``web/azure_client.py`` writes the steps out.

A client goes through ``state``: Off, then Waiting (switched on, role not seen yet), then On. A sign-in that lists at
least one of the client's own subscriptions is the only thing that confirms it (:func:`confirm`), so nothing is
collected, and no run fails, before the role is there. An empty list is never read as "this client has no Azure":
Azure answers the same to an app with no role. If access goes away later the state is a problem that says so, and the
last good data stays.

Only the client's own subscriptions count. A client that manages other organisations' Azure (through Azure
Lighthouse) could show theirs too, so a subscription whose directory isn't the client's is left out
(:func:`subscriptions`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from . import arm, clouds, discovery, store, tasks
from .connection_check import explain
from .db import audit, transaction, utcnow
from .devices import parse_ts
from .text import plural

COLLECTORS = ("azure_estate", "azure_security")
CHECKS = ("azure_server_backup", "azure_open_to_internet")
ACTOR = "Azure"
READER = "acdd72a7-3385-48ef-bd42-f606fba81ae7"  # the Reader role's ID, the same in every Azure
CHECK_EVERY = timedelta(hours=1)  # a client whose role hasn't been seen yet...
CHECK_FOR = timedelta(days=30)  # ...for this long after it was switched on
NO_ROLE = "Azure shows Office Sentry no subscriptions, so the Reader role isn't there yet."
JUST_GIVEN = "A role given a moment ago can take a few minutes to work."


class AzureProblem(Exception):
    """Azure can't be read for this client; the message says why, in words for people."""


@dataclass(frozen=True)
class State:
    key: str  # off, waiting, on, problem
    label: str
    tone: str
    detail: str


def row_for(conn, tenant_id: int):
    return conn.execute("SELECT * FROM azure_access WHERE tenant_id = ?", (tenant_id,)).fetchone()


def wanted(row) -> bool:
    """Switched on for this client, and not off since."""
    return row is not None and bool(row["on_at"]) and not row["off_at"]


def state(row) -> State:
    if not wanted(row):
        return State("off", "Off", "info", "Nothing is read from this client's Azure.")
    if not row["confirmed_at"]:
        return State("waiting", "Waiting", "info", row["check_error"] or "Waiting for the client to give the role.")
    if row["check_error"]:
        return State("problem", "Can't read", "warn", row["check_error"])
    seen = plural(row["subscriptions"] or 0, "subscription")
    return State("on", "On", "ok", f"{seen} read every night with everything else.")


def state_for(conn, tenant_id: int) -> State:
    return state(row_for(conn, tenant_id))


def active(conn, tenant) -> bool:
    """Whether Azure is collected for this client now."""
    row = row_for(conn, tenant["id"])
    return bool(tenant["enabled"]) and not tenant["archived_at"] and wanted(row) and bool(row["confirmed_at"])


def shown(conn, tenant) -> bool:
    """Whether the Azure reports are there: for a client it has been confirmed on, and (without one: every client's
    rows together) while there's any such client."""
    if tenant is None:
        found = "SELECT 1 FROM azure_access WHERE on_at IS NOT NULL AND off_at IS NULL AND confirmed_at IS NOT NULL"
        return conn.execute(found + " LIMIT 1").fetchone() is not None
    row = row_for(conn, tenant["id"])
    return wanted(row) and bool(row["confirmed_at"])


def problem(tenant) -> str | None:
    """Why Azure can't be switched on for this client yet, or None."""
    if not tenant["consented_at"]:
        return "Connect the client first: Office Sentry signs in to Azure as the app the client approves then."
    return None


def switch_on(conn, tenant, user: str) -> None:
    if why := problem(tenant):
        raise AzureProblem(why)
    now = utcnow()
    with transaction(conn, immediate=True):
        conn.execute(
            "INSERT INTO azure_access (tenant_id, on_at, on_by, created_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (tenant_id) DO UPDATE SET on_at = excluded.on_at, on_by = excluded.on_by, off_at = NULL,"
            " off_by = NULL, confirmed_at = NULL, checked_at = NULL, check_error = NULL, subscriptions = NULL",
            (tenant["id"], now, user, now),
        )
        audit(conn, user, "azure_switched_on", tenant["id"])
    queue_check(conn, tenant["id"], user=user, priority=tasks.PRIORITY_WAITING)


def switch_off(conn, tenant, user: str, delete: bool = False) -> None:
    """Nothing more is read from now on, and the Azure reports go. With ``delete`` a task takes out what was read."""
    if not wanted(row_for(conn, tenant["id"])):
        return
    with transaction(conn, immediate=True):
        conn.execute(
            "UPDATE azure_access SET off_at = ?, off_by = ? WHERE tenant_id = ?", (utcnow(), user, tenant["id"])
        )
        marks = ", ".join("?" * len(COLLECTORS))
        conn.execute(
            f"DELETE FROM runs WHERE tenant_id = ? AND status = 'queued' AND collector IN ({marks})",
            (tenant["id"], *COLLECTORS),
        )
        audit(conn, user, "azure_switched_off", tenant["id"], "and what was collected is deleted" if delete else "")
        if delete:
            tasks.enqueue(conn, "azure_delete", key=f"azure_delete:{tenant['id']}", tenant_id=tenant["id"], user=user)


def queue_check(conn, tenant_id: int, *, user: str | None = None, priority: int = tasks.PRIORITY_BACKGROUND) -> int:
    return tasks.enqueue(
        conn, "azure_check", key=f"azure_check:{tenant_id}", tenant_id=tenant_id, user=user, priority=priority
    )


# -- Reading the subscriptions ----------------------------------------------------------------------------------


def own_directory(conn, tenant, session=None) -> str | None:
    """The client's directory (tenant) ID: its own reference when that's one, what its last profile says, or what
    Microsoft publishes for its domain."""
    ref = (tenant["tenant_ref"] or "").lower()
    if arm.GUID.match(ref):
        return ref
    run = store.latest_run(conn, tenant["id"], "tenant_profile")
    for org in store.run_objects(conn, run["id"], "organization") if run else []:
        if isinstance(org.get("_id"), str) and arm.GUID.match(org["_id"]):
            return org["_id"].lower()
    found = discovery.tenant_id_for_domain(ref, session=session, cloud=clouds.of(tenant).key)
    return found.lower() if found else None


@dataclass(frozen=True)
class Seen:
    ours: list[dict]  # the client's own subscriptions, as Azure answers them
    others: int  # ones that belong to another organisation


def subscriptions(client: arm.ArmClient, directory: str | None) -> Seen:
    """The client's subscriptions the app can read. Raises ``AzureProblem`` when there are none: with no role Azure
    answers with an empty list, so an empty list says nothing about what the client has."""
    if not directory:
        raise AzureProblem("Microsoft didn't say which directory this client's domain belongs to. Enter its tenant ID.")
    found = client.get_all("/subscriptions").items
    found = [s for s in found if isinstance(s.get("subscriptionId"), str) and arm.GUID.match(s["subscriptionId"])]
    ours = [s for s in found if str(s.get("tenantId") or "").lower() == directory]
    if not ours:
        if found:
            raise AzureProblem(
                "Azure only shows Office Sentry subscriptions that belong to another organisation, so they were left "
                "alone. The Reader role has to be given on this client's own."
            )
        raise AzureProblem(NO_ROLE)
    return Seen(ours, len(found) - len(ours))


def why(exc: arm.ArmError) -> str:
    """Why Azure couldn't be read, in words for people."""
    if exc.status == 0:
        return "Office Sentry couldn't reach Azure. It tries again by itself."
    if known := explain(exc.message, exc.code):
        if known.code == "AADSTS500011":  # Microsoft adds its Azure app to a directory with its first subscription
            return "Microsoft says this client's directory has never used Azure."
        return str(known)
    if isinstance(exc, arm.ArmAccessDenied):
        return "Azure refused Office Sentry. The client may have taken its Reader role away."
    return f"Azure couldn't answer: {exc.message[:200] or exc.code}"


def client_for(conn, vault, tenant) -> arm.ArmClient:
    """An Azure client for this tenant, signed in as the shared app it uses. Raises ``AzureProblem``."""
    from .worker import NotConnected, default_graph_factory

    connection = store.get_connection(conn, tenant["connection_id"]) if tenant["connection_id"] else None
    try:
        graph = default_graph_factory(vault)(dict(tenant), dict(connection) if connection else None)
    except NotConnected as exc:
        raise AzureProblem(str(exc)) from exc
    client = arm.beside(graph)
    if client is None:
        raise AzureProblem("This client's app connection can't sign in to Azure.")
    return client


def note(conn, tenant_id: int, error: str | None, seen: int | None = None) -> None:
    """What the last look at a client's Azure found. A look that worked confirms the role."""
    conn.execute(
        "UPDATE azure_access SET checked_at = ?, check_error = ?, subscriptions = COALESCE(?, subscriptions),"
        " confirmed_at = CASE WHEN ? IS NULL THEN COALESCE(confirmed_at, ?) ELSE confirmed_at END WHERE tenant_id = ?",
        (utcnow(), error[:500] if error else None, seen, error, utcnow(), tenant_id),
    )


def confirm(conn, vault, tenant, client: arm.ArmClient | None = None) -> bool:
    """Sign in and list the subscriptions (one GET). The first time that works, Azure is on for the client and its
    first collection is queued."""
    row = row_for(conn, tenant["id"])
    if not wanted(row):
        return False
    try:
        client = client or client_for(conn, vault, tenant)
        seen = subscriptions(client, own_directory(conn, tenant))
    except AzureProblem as exc:
        note(conn, tenant["id"], str(exc))
        return False
    except arm.ArmError as exc:
        note(conn, tenant["id"], why(exc))
        return False
    with transaction(conn, immediate=True):
        if not wanted(row_for(conn, tenant["id"])):
            return False  # switched off while Azure was answering
        note(conn, tenant["id"], None, len(seen.ours))
        if not row["confirmed_at"]:
            audit(conn, ACTOR, "azure_confirmed", tenant["id"], plural(len(seen.ours), "subscription"))
    if not row["confirmed_at"]:
        for collector in COLLECTORS:
            store.enqueue_run(conn, tenant["id"], collector, requested_by=row["on_by"] or ACTOR)
    return True


@tasks.handler("azure_check")
def _check_task(ctx: tasks.TaskContext) -> dict:
    tenant = ctx.tenant
    if tenant is None or not tenant["enabled"] or tenant["archived_at"]:
        return {"skipped": "gone, paused or archived"}
    return {"ok": confirm(ctx.conn, ctx.vault, tenant)}


@tasks.handler("azure_delete")
def _delete_task(ctx: tasks.TaskContext) -> dict:
    tenant = ctx.tenant
    if tenant is None or wanted(row_for(ctx.conn, tenant["id"])):
        return {"skipped": "gone, or switched on again"}
    from .reports import precomputed  # it builds the reports, which import this module

    runs = forget(ctx.conn, tenant["id"])
    if tenant["archived_at"] is None:
        # A rebuild even when one is running now: that one may have read what has just gone.
        precomputed.queue(ctx.conn, tenant["id"], rebuild=True)
    return {"runs": runs}


def forget(conn, tenant_id: int) -> int:
    """Take out everything read from a client's Azure, with its history and the findings about it. Returns how many
    runs that was. The client's stored rows (``precomputed``) go too, whatever they're of, since several name what's in
    Azure: they're built again from what's left. Its peer comparison stays: that's about the other clients, with nothing
    of Azure in it, and is only worked out once a month."""
    from . import own_checks
    from .reports import benchmark, kept_rows

    marks = ", ".join("?" * len(COLLECTORS))
    with transaction(conn, immediate=True):
        runs = conn.execute(
            f"DELETE FROM runs WHERE tenant_id = ? AND collector IN ({marks})", (tenant_id, *COLLECTORS)
        ).rowcount
        conn.execute(
            f"DELETE FROM state_series WHERE tenant_id = ? AND collector IN ({marks})", (tenant_id, *COLLECTORS)
        )
        conn.execute(
            "DELETE FROM state_packs WHERE tenant_id = ? AND id NOT IN (SELECT v.pack_id FROM state_versions v"
            " JOIN state_series s ON s.id = v.series_id WHERE s.tenant_id = ?)",
            (tenant_id, tenant_id),
        )
        conn.execute("DELETE FROM metrics WHERE tenant_id = ? AND key LIKE 'azure.%'", (tenant_id,))
        # They name servers and addresses, those fixed long ago too.
        for table in ("findings", "finding_notes", "check_revisions"):
            conn.execute(f"DELETE FROM {table} WHERE tenant_id = ? AND rule_key IN (?, ?)", (tenant_id, *CHECKS))
        own_checks.forget_read(conn, tenant_id, COLLECTORS)
        conn.execute("DELETE FROM summary_cache WHERE tenant_id = ? AND kind != ?", (tenant_id, benchmark.KIND))
        kept_rows.forget(conn, tenant_id)
    return runs


def due(conn, now: datetime) -> list[int]:
    """Clients still waiting for their role whose next look is due."""
    out = []
    for r in conn.execute(
        "SELECT a.* FROM azure_access a JOIN tenants t ON t.id = a.tenant_id WHERE a.on_at IS NOT NULL"
        " AND a.off_at IS NULL AND a.confirmed_at IS NULL AND t.enabled = 1 AND t.archived_at IS NULL"
    ):
        asked, checked = parse_ts(r["on_at"]), parse_ts(r["checked_at"])
        if asked and now - asked <= CHECK_FOR and (checked is None or now - checked >= CHECK_EVERY):
            out.append(r["tenant_id"])
    return out
