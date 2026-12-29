"""Our own app in the client: what can sign in as it, and which sign-ins there were.

Office Sentry reads every client as one app, so a secret somebody added to it, or a copy of its certificate, would
open them without anyone signing in to Office Sentry. This reads what a client can show of that (all GET, with
Application.Read.All and AuditLog.Read.All, which the app has); ``officesentry.own_app`` decides what isn't ours.

* The credentials on the app's service principal in the client, where we never put any.
* What it may do beyond what Office Sentry asks for: permissions and directory roles somebody else gave it, itself or
  through a group. Roles inside Exchange, Azure or another service aren't looked at.
* The app registration's own credentials, the identity providers it trusts, who owns it, and whether it's locked
  against credentials being added in clients. Only the organisation that owns the app has it, so this needs the MSP's
  own Microsoft 365 to be a client.
* The app's successful sign-ins since the last look, from the sign-in log (Entra ID P1).

Secrets are never asked for. Where the app has a certificate, the certificate itself (its public part) is read to tell
whether it's ours, and only the ID, name, thumbprint and dates of each are kept. What couldn't be read is said
(``own_app_status``), so no page takes it for "nothing found".
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .. import entra, own_app, permission_batch, store
from ..db import iso, transaction
from ..devices import parse_ts
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..own_app import ABSENT, FAILED, PARTLY, READ, REFUSED, STATUS, UNLICENSED
from ..text import plural
from .base import Collector, RunContext, register
from .connection import GLOBAL_READER, KNOWN_ROLES, last_result, permissions_held, roles_by_group, roles_held

LOOK_BACK = timedelta(days=7)  # at most, and the first time
KEPT_THERE = timedelta(days=30)  # how long Microsoft keeps sign-ins
OVERLAP = timedelta(hours=12)  # Microsoft can take hours to put a sign-in in the log
MAX_PAGES = 10
CREDENTIAL_FIELDS = "id,appId,displayName,keyCredentials,passwordCredentials"
SIGNIN_FIELDS = ",".join(
    (
        "id",
        "createdDateTime",
        "appId",
        "ipAddress",
        "location",
        "status",
        "signInEventTypes",
        "resourceDisplayName",
        "clientCredentialType",
        "federatedCredentialId",
        "servicePrincipalCredentialKeyId",
        "servicePrincipalCredentialThumbprint",
        "uniqueTokenIdentifier",
    )
)
# The smaller apps: what a warning calls each, and what it asks for, as ``permissions_held`` names it.
ASKED = {
    store.AUDIT: ("the audit log app", set(entra.AUDIT_PERMISSIONS)),
    store.DEFENDER: ("the Defender app", {entra.label(entra.DEFENDER_APP_ID, p) for p in entra.DEFENDER_PERMISSIONS}),
}


def _why(exc: GraphError) -> str:
    if isinstance(exc, LicenseRequired):
        return UNLICENSED
    return REFUSED if isinstance(exc, PermissionMissing) else FAILED


@register
class OwnApp(Collector):
    key = own_app.COLLECTOR
    title = "Office Sentry's own app"
    description = (
        "Whether anyone else can sign in as Office Sentry's app, and whether every sign-in by it was Office Sentry's "
        "(sign-ins need Entra ID P1)."
    )
    permissions = ("Application.Read.All", "AuditLog.Read.All", "RoleManagement.Read.Directory")
    more_with = ("entra_p1",)

    def collect(self, ctx: RunContext) -> None:
        now = datetime.now(UTC)
        apps = own_app.apps_for(ctx.conn, ctx.tenant)
        if not apps:
            ctx.log("This client has no app connection, so there's nothing to look at")
        before = self._last(ctx)
        found = [(app.client_id, self._look(ctx, app, before.get(app.client_id, {}), now)) for app in apps]
        ctx.objects(STATUS, found)

    @staticmethod
    def _last(ctx: RunContext) -> dict:
        run = store.latest_run(ctx.conn, ctx.tenant["id"], own_app.COLLECTOR)
        return {o["_id"]: o for o in store.run_objects(ctx.conn, run["id"], STATUS)} if run else {}

    def _look(self, ctx: RunContext, app: own_app.OurApp, before: dict, now: datetime) -> dict:
        signs, looked = [], set()
        status = {"kind": app.kind}
        status["credentials"] = self._principal(ctx, app, signs, looked)
        self._registration(ctx, app, signs, looked, status)
        rows = self._sign_ins(ctx, app, before, now, status)
        with transaction(ctx.conn, immediate=True):
            judged = own_app.judge(ctx.conn, app, ctx.tenant["id"], rows, now, before.get("unsettled"))
            own_app.record(ctx.conn, ctx.tenant["id"], app, signs + judged.signs, now, looked)
        status |= {"count": judged.count, "ours": judged.ours, "unsettled": judged.unsettled}
        if signs or judged.signs:
            ctx.log(f"{plural(len(signs) + len(judged.signs), 'thing')} that didn't come from this Office Sentry")
        return status

    def _one(self, ctx: RunContext, path: str, app: own_app.OurApp, more: str = "") -> dict | None:
        found = ctx.graph.get(
            path, params={"$filter": f"appId eq '{app.client_id}'", "$select": CREDENTIAL_FIELDS + more}
        ).get("value")
        rows = [r for r in found or [] if isinstance(r, dict)]
        one = next((r for r in rows if str(r.get("appId") or "").lower() == app.client_id.lower()), None)
        if one and one.get("keyCredentials"):  # Microsoft gives the certificates only when asked for one app by its ID
            try:
                whole = ctx.graph.get(f"{path}/{one['id']}", params={"$select": "id,keyCredentials"})
            except GraphError as exc:
                ctx.warn(f"Couldn't read the certificates on Office Sentry's app: {exc.message}")
                return one
            if isinstance(whole.get("keyCredentials"), list):
                one["keyCredentials"] = whole["keyCredentials"]
        return one

    def _principal(self, ctx: RunContext, app: own_app.OurApp, signs: list, looked: set) -> str:
        try:
            principal = self._one(ctx, "/servicePrincipals", app)
        except GraphError as exc:
            ctx.warn(f"Couldn't read who can sign in as Office Sentry's app here: {exc.message}")
            return _why(exc)
        if principal is None:
            return ABSENT
        if not _both_listed(principal):
            ctx.warn("Microsoft didn't say who can sign in as Office Sentry's app here")
            return FAILED
        whole = self._credentials(ctx, app, principal, "client", signs, looked)
        self._access(ctx, app, principal["id"], signs, looked)
        return READ if whole else FAILED

    @staticmethod
    def _credentials(ctx: RunContext, app: own_app.OurApp, holder: dict, place: str, signs: list, looked: set) -> bool:
        """What on ``holder`` isn't ours, and whether every credential there could be told."""
        signs += own_app.credential_signs(app, holder, place)
        looked.add(("secret", place))
        if own_app.unread_certificates(app, holder):
            ctx.warn("Microsoft didn't give a certificate on Office Sentry's app, so whose it is isn't known")
            return False
        looked.add(("certificate", place))
        return True

    def _access(self, ctx: RunContext, app: own_app.OurApp, sp_id: str, signs: list, looked: set) -> None:
        """What the app was given that Office Sentry never asked for. The connection check has just read it for the
        app that reads clients, and warns itself about what it couldn't."""
        permissions, roles = None, None
        if app.kind == store.MAIN:
            result = permission_batch.normalised(last_result(ctx))
            if (result.get("client_id") or "").lower() == app.client_id.lower():
                # Defender's own four only read, and are named on the client's page (``tenant_health``): no sign of a
                # break-in, and no reason for an alert.
                permissions = {*result["other"]} - own_app.DEFENDERS if result.get("permissions_checked") else None
                roles = result["roles"] if result.get("roles_checked") else None
            allowed = {KNOWN_ROLES[GLOBAL_READER]}
        else:
            allowed = set()
            name, asked = ASKED[app.kind]
            try:
                permissions = permissions_held(ctx, sp_id) - asked
                roles = roles_held(ctx, sp_id)
            except PermissionMissing as exc:
                ctx.warn(f"Couldn't read what {name} may do here: {exc.message}")
        if roles is not None:
            try:
                roles = {*roles, *roles_by_group(ctx, sp_id)}
            except GraphError as exc:
                ctx.warn(f"Couldn't read which admin roles the app has through a group here: {exc.message}")
                signs += own_app.access_signs((), sorted({*roles} - allowed))
                roles = None  # what was found still counts, but not as all there is
        permissions = None if permissions is None else {*permissions} - entra.NO_LONGER_ASKED
        signs += own_app.access_signs(sorted(permissions or ()), sorted({*(roles or ())} - allowed))
        looked |= {
            (kind, "granted") for kind, read in (("permission", permissions), ("role", roles)) if read is not None
        }

    def _registration(self, ctx: RunContext, app: own_app.OurApp, signs: list, looked: set, status: dict) -> None:
        """The app registration, when this client is the organisation that owns it."""
        try:
            registration = self._one(ctx, "/applications", app, ",servicePrincipalLockConfiguration")
            if registration is None:
                status["registration"] = ABSENT
                return
            if not _both_listed(registration):
                ctx.warn("Microsoft didn't list the credentials on Office Sentry's app registration")
                status["registration"] = FAILED
                return
            whole = self._credentials(ctx, app, registration, "registration", signs, looked)
            trusted = ctx.paged(ctx.graph.get_all(f"/applications/{registration['id']}/federatedIdentityCredentials"))
            signs += own_app.federated_signs(trusted)
            looked.add(("federated", "registration"))
            owners = ctx.paged(
                ctx.graph.get_all(
                    f"/applications/{registration['id']}/owners", params={"$select": "id,displayName,userPrincipalName"}
                )
            )
        except GraphError as exc:
            ctx.warn(f"Couldn't read all of Office Sentry's app registration: {exc.message}")
            status["registration"] = _why(exc)
            return
        status["registration"] = READ if whole else FAILED
        marks = [own_app.certificate_mark(c) for c in registration["keyCredentials"] if isinstance(c, dict)]
        # Public, and None when one can't be read: the key checklist looks here for the old one.
        status["certificates"] = marks if all(marks) else None
        status["locked"] = _locked(registration.get("servicePrincipalLockConfiguration"))
        status["owners"] = [
            str(o.get("userPrincipalName") or o.get("displayName") or o.get("id") or "Someone")
            for o in owners
            if isinstance(o, dict)
        ]

    def _sign_ins(self, ctx: RunContext, app: own_app.OurApp, before: dict, now: datetime, status: dict) -> list:
        """The app's sign-ins since the last look, noting in ``status`` how that went and what it covers."""
        last = parse_ts(before.get("through"))
        since = max(now - LOOK_BACK, last - OVERLAP) if last else now - LOOK_BACK
        restored = own_app.restored_at(ctx.conn)
        if restored and restored > now - KEPT_THERE and (last is None or restored > last):
            since = now - KEPT_THERE  # what was found since the backup went with the database it replaced
        status["through"] = before.get("through")  # until read again, how far earlier looks got
        if ctx.capabilities.get("entra_p1") is False:
            ctx.log("Tenant has no Entra ID P1, so its sign-in log can't be read")
            status["sign_ins"] = UNLICENSED
            return []
        try:
            result = ctx.graph.get_all(
                "/auditLogs/signIns",
                version="beta",
                params={
                    "$filter": f"createdDateTime ge {iso(since)} and appId eq '{app.client_id}' and status/errorCode"
                    " eq 0 and signInEventTypes/any(t: t eq 'servicePrincipal')",
                    "$select": SIGNIN_FIELDS,
                    "$top": "1000",
                },
                max_pages=MAX_PAGES,
            )
        except GraphError as exc:
            status["sign_ins"] = _why(exc)
            (ctx.log if status["sign_ins"] == UNLICENSED else ctx.warn)(
                f"Couldn't read sign-ins by Office Sentry's app: {exc.message}"
            )
            return []
        rows = ctx.paged(result)
        status["sign_ins"] = PARTLY if result.truncated else READ
        if last is None or since > last:  # the first look, or one so late that sign-ins in between weren't read
            status["from"] = iso(since)
        else:
            status["from"] = before.get("from") or iso(since)
        status["through"] = iso(now)
        return rows


def _locked(lock) -> bool:
    """Whether credentials can't be added to the app in a client's own tenant (Microsoft's "app instance property
    lock"). It's off when Microsoft says nothing."""
    return (
        isinstance(lock, dict)
        and lock.get("isEnabled") is True
        and (
            lock.get("allProperties") is True
            or (lock.get("credentialsWithUsageVerify") is True and lock.get("credentialsWithUsageSign") is True)
        )
    )


def _both_listed(holder: dict) -> bool:
    return all(isinstance(holder.get(k), list) for k in ("keyCredentials", "passwordCredentials"))
