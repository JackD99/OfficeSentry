"""Who may use each app, and who looks after the apps registered here.

An app either lets in everybody in the organisation or only whoever it was given to ("Assignment required" in Entra).
For the second kind this reads who that is, and for each app registered here who owns it: one request for each, on top
of the lists Apps and consents has just read. A client has a dozen or two of them.
"""

from __future__ import annotations

from ..graph import GraphError
from ..snapshot import TenantSnapshot
from ..text import plural
from ..values import text_or_none
from .base import Collector, NothingToRead, RunContext, register
from .groups import OWNER_FIELDS, OWNERS_KEPT, _owner

APP_LIMIT = 200  # of each kind, read a night
GIVEN_KEPT = 500  # people and groups stored for each app; the counts are always complete


@register
class AppPeople(Collector):
    key = "app_people"
    title = "Who uses and owns apps"
    description = "Who may use each app that isn't open to everyone, and who owns the apps registered here."
    permissions = ("Application.Read.All",)

    def collect(self, ctx: RunContext) -> None:
        snap = TenantSnapshot(ctx.conn, ctx.tenant)
        apps = snap.objects("app_consents", "service_principal")
        registrations = snap.objects("app_consents", "application")
        if apps is None or registrations is None:
            raise NothingToRead(
                "The client's apps haven't been collected yet, so there was nothing to look up. The next collection "
                "reads them first, then this."
            )
        limited = [
            sp["_id"]
            for sp in apps
            if sp.get("assignmentRequired") is True and not sp.get("microsoft") and sp.get("type") == "Application"
        ]
        self._each(ctx, "app_user", limited, self._given)
        self._each(ctx, "app_owner", [a["_id"] for a in registrations], self._owners)

    @staticmethod
    def _each(ctx: RunContext, kind: str, ids: list[str], read) -> None:
        """Store what ``read`` finds for each app. One that couldn't be read has no row, which reports show as not
        read."""
        rows, failed = [], 0
        for i in ids[:APP_LIMIT]:
            try:
                rows.append((i, read(ctx, i)))
            except GraphError as exc:
                if exc.status == 404:  # deleted since the list was read
                    continue
                ctx.missed("app", exc)
                failed += 1
        if failed:
            ctx.warn(f"Could not read who {'owns' if kind == 'app_owner' else 'may use'} {plural(failed, 'app')}")
        if len(ids) > APP_LIMIT:
            ctx.warn(f"Read who {'owns' if kind == 'app_owner' else 'may use'} {APP_LIMIT} of {len(ids)} apps")
        ctx.objects(kind, rows)

    @staticmethod
    def _given(ctx: RunContext, sid: str) -> dict:
        found = ctx.paged(ctx.graph.get_all(f"/servicePrincipals/{sid}/appRoleAssignedTo"))
        given: dict[tuple[str, str], dict] = {}
        for a in found:  # somebody given two roles in it is listed twice; other apps that may call it aren't people
            who, kind = text_or_none(a.get("principalId")), a.get("principalType")
            if not who or kind not in ("User", "Group"):
                continue
            one = given.setdefault(
                (kind, who),
                {
                    "id": who,
                    "type": kind,
                    "name": text_or_none(a.get("principalDisplayName")) or who,
                    "since": a.get("createdDateTime"),
                    "roleIds": [],
                },
            )
            if a.get("appRoleId"):
                one["roleIds"].append(a["appRoleId"])
        users = sum(kind == "User" for kind, _ in given)
        # Groups first: they say more about who has it, and there are fewer.
        everyone = sorted(given.values(), key=lambda g: (g["type"], g["name"].lower()))
        return {
            "users": users,
            "groups": len(given) - users,
            "given": everyone[:GIVEN_KEPT],
            "cut": len(everyone) > GIVEN_KEPT,
        }

    @staticmethod
    def _owners(ctx: RunContext, app: str) -> dict:
        owners = [
            _owner(o) for o in ctx.paged(ctx.graph.get_all(f"/applications/{app}/owners", {"$select": OWNER_FIELDS}))
        ]
        return {"examined": True, "ownerCount": len(owners), "owners": owners[:OWNERS_KEPT]}
