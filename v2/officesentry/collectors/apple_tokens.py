"""Apple certificates and tokens in Intune, and when each runs out.

Intune manages iPhones, iPads and Macs through three links to Apple, each renewed by hand once a year: the push
certificate, tokens for apps bought in volume, and enrolment program tokens. All need
DeviceManagementServiceConfig.Read.All, added in Office Sentry 2.8: until the client approves it nothing is read and
the status says waiting. Each is read on its own, so one that fails doesn't lose the others. The certificate and the
tokens themselves are never asked for (``$select``).
"""

from __future__ import annotations

from ..enrolment import APPS, ENROLMENT, PERMISSION, PUSH
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..text import plural
from .base import Collector, RunContext, register
from .connection import awaiting, granted

PUSH_PATH = "/deviceManagement/applePushNotificationCertificate"
APPS_PATH = "/deviceAppManagement/vppTokens"
ENROLMENT_PATH = "/deviceManagement/depOnboardingSettings"
PUSH_FIELDS = "id,appleIdentifier,expirationDateTime"
APPS_FIELDS = "id,organizationName,appleId,expirationDateTime,state"
ENROLMENT_FIELDS = "id,tokenName,appleIdentifier,tokenExpirationDateTime"
GONE = (400, 404)  # Microsoft answers these where Intune isn't set up, and 404 where there's no push certificate


def _text(value) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _link(kind: str, name, account, expires, state=None) -> dict:
    return {
        "kind": kind,
        "name": _text(name),
        "account": _text(account),
        "expires": _text(expires),
        "state": _text(state),
    }


@register
class AppleTokens(Collector):
    key = "apple_tokens"
    title = "Apple certificates and tokens"
    description = "When Intune's Apple push certificate, app purchase tokens and enrolment tokens run out."
    permissions = (PERMISSION,)
    needs = ("intune",)

    def collect(self, ctx: RunContext) -> None:
        parts = {PUSH: self._push, APPS: self._apps, ENROLMENT: self._enrolment}
        if ctx.capabilities.get("intune") is False:
            ctx.log("Tenant has no Intune licence; no Apple certificates or tokens to read")
            ctx.objects("apple_status", [("status", dict.fromkeys(parts, "unavailable"))])
            return
        if awaiting(ctx, PERMISSION):
            ctx.log(f"Waiting for the client to approve {PERMISSION}; Apple certificates and tokens are skipped")
            ctx.objects("apple_status", [("status", dict.fromkeys(parts, "waiting"))])
            return
        rows: list[tuple[str, dict]] = []
        states = {part: self._read(ctx, part, read, rows) for part, read in parts.items()}
        if "read" in states.values():
            ctx.objects("apple_link", rows)
            ctx.log(f"{plural(len(rows), 'Apple certificate or token', 'Apple certificates and tokens')} in Intune")
        ctx.objects("apple_status", [("status", states)])

    @staticmethod
    def _read(ctx: RunContext, part: str, read, rows: list) -> str:
        what = f"Apple {part}"
        try:
            rows += read(ctx)
        except LicenseRequired as exc:
            ctx.log(f"{what} isn't available (Intune isn't set up): {exc.message}")
            return "unavailable"
        except PermissionMissing as exc:
            if granted(ctx, PERMISSION):  # approved, so the refusal is Intune's: it isn't set up
                ctx.log(f"{what} isn't available (Intune isn't set up): {exc.message}")
                return "unavailable"
            ctx.log(f"{what} skipped: {PERMISSION} isn't approved yet ({exc.message})")
            return "waiting"
        except GraphError as exc:
            if part == PUSH and exc.status == 404:
                ctx.log("Intune has no Apple push certificate")
                return "read"
            if exc.status in GONE:
                ctx.log(f"{what} isn't available for this tenant: {exc.message}")
                return "unavailable"
            ctx.warn(f"{what} wasn't readable: {exc.message}")
            return "failed"
        return "read"

    @staticmethod
    def _push(ctx: RunContext) -> list[tuple[str, dict]]:
        cert = ctx.graph.get(PUSH_PATH, params={"$select": PUSH_FIELDS})
        if not _text(cert.get("expirationDateTime")):  # none uploaded yet
            return []
        return [(PUSH, _link(PUSH, None, cert.get("appleIdentifier"), cert["expirationDateTime"]))]

    @staticmethod
    def _apps(ctx: RunContext) -> list[tuple[str, dict]]:
        found = ctx.paged(ctx.graph.get_all(APPS_PATH, params={"$select": APPS_FIELDS}))
        return [
            (
                f"{APPS}:{t['id']}",
                _link(APPS, t.get("organizationName"), t.get("appleId"), t.get("expirationDateTime"), t.get("state")),
            )
            for t in found
            if isinstance(t.get("id"), str)
        ]

    @staticmethod
    def _enrolment(ctx: RunContext) -> list[tuple[str, dict]]:
        found = ctx.paged(ctx.graph.get_all(ENROLMENT_PATH, params={"$select": ENROLMENT_FIELDS}, version="beta"))
        return [
            (
                f"{ENROLMENT}:{t['id']}",
                _link(ENROLMENT, t.get("tokenName"), t.get("appleIdentifier"), t.get("tokenExpirationDateTime")),
            )
            for t in found
            if isinstance(t.get("id"), str)
        ]
