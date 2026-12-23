"""Signing in to Microsoft to check an app connection, for the person who pressed the button.

The portal never signs in as an app itself: it queues a ``signin_check`` task, the worker signs in, and the
page shows the task's progress and then its result (``view``). Three checks:

* ``client``: sign in to a client's tenant, as its Test sign-in button does. A success records the consent and
  queues the first collection (``onboarding.confirm``).
* ``client_id``: sign in to the tenant an app was created in, after its client ID was saved, which proves the
  certificate is on the app.
* ``replacement``: sign in with a replacement certificate before collection switches to it
  (``cert_lifecycle.test``).

The task carries ids and the tenant to sign in to, and its result a sentence for people. Neither ever has a
key, a token or a signed request in it.
"""

from __future__ import annotations

import json

from . import cert_lifecycle, clouds, connection_check, onboarding, store, tasks, tenant_keys
from .db import audit
from .tasks import TaskFailed

KIND = "signin_check"
CLIENT, CLIENT_ID, REPLACEMENT = "client", "client_id", "replacement"


def client_scope(tenant_id: int) -> str:
    return f"{KIND}:client:{tenant_id}:"


def connection_scope(connection_id: int) -> str:
    return f"{KIND}:connection:{connection_id}:"


def _queue(conn, what: str, scope: str, about: str, payload: dict, user: str, tenant_id: int | None = None) -> int:
    # ``about`` is what is being tested: a second press while it runs joins it, a changed ID starts another.
    return tasks.enqueue(
        conn,
        KIND,
        key=f"{scope}{what}:{about}",
        tenant_id=tenant_id,
        payload={"what": what, **payload},
        priority=tasks.PRIORITY_WAITING,
        user=user,
    )


def queue_client(conn, tenant, connection, user: str) -> int:
    about = f"{tenant['tenant_ref']}:{connection['id']}:{connection['client_id']}"
    return _queue(conn, CLIENT, client_scope(tenant["id"]), about, {}, user, tenant["id"])


def queue_client_id(conn, connection_id: int, client_id: str, tenant_ref: str, user: str) -> int:
    payload = {"connection_id": connection_id, "tenant_ref": tenant_ref}
    return _queue(conn, CLIENT_ID, connection_scope(connection_id), f"{client_id}:{tenant_ref}", payload, user)


def queue_replacement(conn, connection_id: int, tenant_ref: str, user: str) -> int:
    """Raises ``RolloverError`` when there's no replacement certificate to test."""
    connection = cert_lifecycle.testable(conn, connection_id)
    payload = {"connection_id": connection_id, "tenant_ref": tenant_ref}
    about = f"{connection['client_id']}:{connection['next_thumbprint']}:{tenant_ref}"
    return _queue(conn, REPLACEMENT, connection_scope(connection_id), about, payload, user)


def view(conn, task_id: int | None, scope: str) -> dict | None:
    """What the page says about a check, or None when it isn't one of ``scope``'s (a client's or a connection's)."""
    task = conn.execute("SELECT * FROM tasks WHERE id = ? AND kind = ?", (task_id or 0, KIND)).fetchone()
    if task is None or not (task["key"] or "").startswith(scope):
        return None
    pending = task["status"] in tasks.PENDING
    if pending:
        text = "Waiting for the background worker…" if task["status"] == "queued" else "Signing in to Microsoft…"
        return {"id": task["id"], "pending": True, "ok": None, "text": text}
    result = json.loads(task["result"] or "{}")
    return {
        "id": task["id"],
        "pending": False,
        "ok": bool(result.get("ok")),
        "text": result.get("text") or task["error"] or "The check didn't finish. Try again.",
    }


# -- In the worker ---------------------------------------------------------------------------------


@tasks.handler(KIND)
def _run(ctx) -> dict:
    user = ctx.task["requested_by"] or "Sign-in check"
    ref = ctx.tenant["tenant_ref"] if ctx.payload["what"] == CLIENT and ctx.tenant else ctx.payload.get("tenant_ref")
    if ref is not None and not (onboarding.GUID_RE.fullmatch(ref) or onboarding.DOMAIN_RE.fullmatch(ref)):
        raise TaskFailed("That isn't a tenant ID or a domain.")  # the portal checks too, but the worker signs in
    ok, text = {CLIENT: _client, CLIENT_ID: _client_id, REPLACEMENT: _replacement}[ctx.payload["what"]](ctx, user)
    return {"ok": ok, "text": text}


def _client(ctx, user: str) -> tuple[bool, str]:
    tenant = ctx.tenant
    if tenant is None:
        raise TaskFailed("The client was deleted.")
    outcome = onboarding.confirm(ctx.conn, ctx.vault, tenant, actor=user)
    audit(ctx.conn, user, "connection_tested", tenant["id"], "ok" if outcome.ok else "failed")
    if not outcome.ok:
        return False, outcome.message
    first = " The first collection has been queued." if outcome.queued else ""
    return True, f"{outcome.message} Office Sentry can sign in and read this tenant.{first}"


def _client_id(ctx, user: str) -> tuple[bool, str]:
    connection = store.get_connection(ctx.conn, ctx.payload["connection_id"])
    if connection is None or not connection["client_id"]:
        raise TaskFailed("That app connection doesn't exist any more.")
    # The add-on's app has no Graph permission, so for it a sign-in is the whole check.
    check = connection_check.sign_in_check if connection["kind"] == store.AUDIT else connection_check.check
    result = check(
        ctx.payload["tenant_ref"],
        connection["client_id"],
        tenant_keys.private_key(ctx.vault, connection),
        connection["thumbprint"],
        clouds.of(connection).key,
    )
    if result.ok:
        return True, f"{result.title} The certificate works."
    return False, f"The client ID is saved, but the check failed. {result.title} {result.fix}"


def _replacement(ctx, user: str) -> tuple[bool, str]:
    try:
        result = cert_lifecycle.test(ctx.conn, ctx.vault, ctx.payload["connection_id"], ctx.payload["tenant_ref"], user)
    except cert_lifecycle.RolloverError as exc:
        raise TaskFailed(str(exc)) from exc
    if result.ok:
        return True, f"The new certificate works: {result.title} You can switch to it now."
    return False, f"The new certificate didn't work yet. {result.title} {result.fix}"
