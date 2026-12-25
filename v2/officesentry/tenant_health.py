"""Is a client tenant set up and collecting properly? Plain-English answers with fixes.

Built from what is already stored (the tenant row, the latest runs and the
``connection`` collector's snapshot), never from Graph, so pages that show it
load fast. ``assess()`` returns:

* ``checks``: one line per thing that can go wrong (app connection, consent,
  sign-in, permissions, Global Reader, licences, collection, data sources),
  each ``ok``, ``bad``, ``warn``, ``todo`` (an onboarding step not done yet),
  ``pending`` (being checked) or ``unknown`` (not checked yet), with the fix.
* ``steps``: the onboarding checklist, ticked off from the same state.
* ``status``: ``onboarding``, ``healthy``, ``attention``, ``paused`` or ``archived``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from . import clouds, defender_app, permission_batch, shared_faults, store
from .collectors import REGISTRY
from .entra import PERMISSIONS
from .exchange import REFUSED
from .formatting import capability
from .schedule import nightly_collectors
from .text import listed, plural
from .times import ISO

ALL_PERMISSIONS = len(PERMISSIONS)
SIGN_IN_PREFIX = "Sign-in failed: "
STATUS = {  # status -> (label, pill tone)
    "onboarding": ("Onboarding", "accent"),
    "healthy": ("Healthy", "ok"),
    "attention": ("Needs attention", "bad"),
    "paused": ("Paused", "info"),
    "archived": ("Archived", "info"),
}
GLOBAL_READER_STEPS = (
    "Microsoft Entra admin centre → Roles and admins → Global Reader → Add assignments, "
    "then select the Office Sentry app"
)


NOTHING_SHARED = shared_faults.Found()


@dataclass
class Check:
    key: str
    title: str
    state: str  # ok | bad | warn | todo | pending | unknown | info
    summary: str
    fix: str = ""
    action: str = ""  # what the page offers: consent | check | collect | collection | connection | whats_new

    @property
    def problem(self) -> bool:
        return self.state in ("bad", "warn")


@dataclass
class Step:
    key: str
    title: str
    done: bool
    todo: str = ""  # the step as an instruction, for "Next: ..."


@dataclass
class Health:
    tenant: object
    status: str
    checks: list[Check]
    steps: list[Step]
    result: dict | None  # the connection collector's latest snapshot
    latest: dict  # collector -> latest run (any status)
    last_success: str | None
    full_collection: bool
    collecting: bool
    app_name: str = "Office Sentry"  # as the client's admin finds it when assigning Global Reader
    sources_done: int = 0  # nightly data sources that have been tried in this collection, of ``sources``
    sources: int = 0
    failing: list[tuple[str, str, str]] = field(default_factory=list)  # (key, title, error)

    @property
    def label(self) -> str:
        return STATUS[self.status][0]

    @property
    def tone(self) -> str:
        return STATUS[self.status][1]

    @property
    def onboarded(self) -> bool:
        return all(s.done for s in self.steps)

    @property
    def problems(self) -> list[Check]:
        return [c for c in self.checks if c.problem]

    @property
    def missing(self) -> list[str]:
        """Permissions asked for from the start that the tenant hasn't granted."""
        return permission_batch.missing_original(self.result)

    @property
    def waiting(self) -> list[str]:
        """New permissions (from a batch) the client hasn't approved yet."""
        return permission_batch.waiting(self.result)

    @property
    def waits_for_role(self) -> int:
        """How many of the failing data sources Exchange refused: they need Global Reader, not another try."""
        return sum(1 for _, _, error in self.failing if REFUSED in error)

    @property
    def next_step(self) -> Step | None:
        return next((s for s in self.steps if not s.done), None)

    def check(self, key: str) -> Check | None:
        return next((c for c in self.checks if c.key == key), None)


def latest_runs(conn, tenant_id: int) -> dict:
    """Each source's latest run, as the client's health reads it: one refused everything counts as failed."""
    rows = conn.execute(store.latest_runs_sql(), {"tenant": tenant_id}).fetchall()
    return {r["collector"]: dict(r, status="failed") if _refused(conn, r) else r for r in rows}


def _being_tried_again(conn, tenant_id: int, now: datetime) -> set[str]:
    """Sources Office Sentry is trying again by itself soon after a try that just finished. They were counted as done
    then, and the count on the setup checklist shouldn't go backwards."""
    lately = (now - timedelta(hours=1)).strftime(ISO)
    rows = conn.execute(
        "SELECT DISTINCT r.collector FROM runs r JOIN runs before ON before.tenant_id = r.tenant_id"
        " AND before.collector = r.collector AND before.id < r.id AND before.finished_at > ?"
        " WHERE r.tenant_id = ? AND r.status IN ('queued', 'running') AND r.trigger = 'schedule'",
        (lately, tenant_id),
    )
    return {r["collector"] for r in rows}


# Sources that finish their run, and say why in a status record, when Microsoft refuses all of what they read.
_STATUS_OF = {
    "site_permissions": "permissions_status",
    "shared_files": "scan_status",
    "sharepoint_storage": "storage_status",
}


def _refused(conn, run) -> bool:
    """Whether a run finished without reading anything because Microsoft refused all of it, though the client has
    approved the permission. Its report has nothing to show, so the client's health counts it as failed. A
    permission still to be approved, or a licence the client doesn't have, isn't a failure."""
    kind = _STATUS_OF.get(run["collector"])
    if kind is None or run["status"] != "partial":
        return False
    return any(
        s.get("available") is False and s.get("reason") in ("denied", "unreadable")
        for s in store.run_objects(conn, run["id"], kind)
    )


def connection_result(conn, tenant_id: int) -> dict | None:
    run = store.latest_run(conn, tenant_id, "connection")
    if run is None:
        return None
    rows = store.run_objects(conn, run["id"], "connection")
    return dict(rows[0], checked_at=run["finished_at"]) if rows else None


def _succeeded(conn, tenant_id: int) -> dict[str, str]:
    """collector -> when it last succeeded."""
    rows = conn.execute(
        "SELECT collector, MAX(finished_at) AS at FROM runs WHERE tenant_id = ?"
        " AND status IN ('succeeded', 'partial') GROUP BY collector",
        (tenant_id,),
    ).fetchall()
    return {r["collector"]: r["at"] for r in rows}


def _title(key: str) -> str:
    return REGISTRY[key].title if key in REGISTRY else key


def _explain(error: str) -> str:
    return (error or "no details").removeprefix(SIGN_IN_PREFIX).splitlines()[0][:400]


def assess(conn, tenant, now: datetime | None = None, shared: shared_faults.Found | None = None) -> Health:
    """``shared`` is what stopped at most clients (``shared_faults.find``), for a caller that asks about many: it's
    looked up when it isn't given. It's said, but it's no problem of this client's."""
    from .reports.monthly_review import STALE_AFTER

    now = now or datetime.now(UTC)
    connection = store.get_connection(conn, tenant["connection_id"]) if tenant["connection_id"] else None
    latest = latest_runs(conn, tenant["id"])
    if shared is None:
        shared = shared_faults.find(conn) if any(r["status"] == "failed" for r in latest.values()) else NOTHING_SHARED
    theirs = [k for k, r in latest.items() if r["status"] == "failed" and shared.covers(tenant["id"], k)]
    succeeded = _succeeded(conn, tenant["id"])
    result = connection_result(conn, tenant["id"])
    nightly = nightly_collectors()
    full = all(k in succeeded for k in nightly)
    busy = {k for k, r in latest.items() if r["status"] in ("queued", "running")}
    collecting = bool(busy)
    again = _being_tried_again(conn, tenant["id"], now) if collecting else set()
    last_success = max(succeeded.values(), default=None)
    name = tenant["name"]
    checks: list[Check] = []

    # -- App connection and consent -----------------------------------------------------
    if not connection:
        checks.append(
            Check(
                "connection",
                "App connection",
                "bad",
                "No app connection chosen.",
                "Choose the app connection under Settings on this page.",
                "connection",
            )
        )
    elif not connection["client_id"]:
        checks.append(
            Check(
                "connection",
                "App connection",
                "bad",
                f"{connection['name']} has no application (client) ID yet.",
                "Add it under Settings → App connection.",
            )
        )
    else:
        checks.append(Check("connection", "App connection", "ok", connection["name"]))

    if tenant["consented_at"]:
        checks.append(Check("consent", "Admin consent", "ok", "Granted.", action="reconsent"))
    else:
        checks.append(
            Check(
                "consent",
                "Admin consent",
                "todo",
                "Not granted yet.",
                f"A Global Administrator of {name} opens the consent link and approves the read-only "
                "permissions. If they already have, press Check connection now.",
                "consent",
            )
        )

    # -- Sign-in -------------------------------------------------------------------------
    conn_run = latest.get("connection")
    if conn_run is not None and conn_run["status"] in ("queued", "running"):
        checks.append(Check("sign_in", "Sign-in", "pending", "Checking now…"))
    elif conn_run is not None and conn_run["status"] == "failed":
        error = conn_run["error"] or ""
        if error.startswith(SIGN_IN_PREFIX):
            title, _, fix = _explain(error).partition(". ")
            checks.append(
                Check(
                    "sign_in",
                    "Sign-in",
                    "bad",
                    f"Office Sentry can't sign in. {title}.",
                    fix or "See the run log under Data collection.",
                    "check",
                )
            )
        else:
            checks.append(
                Check("sign_in", "Sign-in", "bad", "The last connection check failed.", _explain(error), "check")
            )
    elif last_success:
        checks.append(Check("sign_in", "Sign-in", "ok", "Office Sentry signs in and reads the tenant."))
    elif any(r["status"] == "failed" for k, r in latest.items() if k not in theirs):
        failed = next(r for k, r in latest.items() if r["status"] == "failed" and k not in theirs)
        checks.append(
            Check("sign_in", "Sign-in", "bad", "Collection has failed so far.", _explain(failed["error"]), "check")
        )
    else:
        checks.append(
            Check(
                "sign_in",
                "Sign-in",
                "unknown",
                "Not checked yet.",
                "Press Check connection now once consent is granted.",
                "check",
            )
        )

    # -- Permissions and Global Reader ----------------------------------------------------
    checks.extend(_app_checks(result, name, defender_app.ready_connection(conn, clouds.of(tenant).key)))

    # -- Licences ---------------------------------------------------------------------------
    caps = store.tenant_capabilities(tenant)
    if "tenant_profile" in succeeded:
        found = [capability(k) for k, v in sorted(caps.items()) if v]
        checks.append(
            Check(
                "licences",
                "Licences found",
                "info",
                ", ".join(found) if found else "None of the features Office Sentry checks for.",
                "" if found else "Checks that need a licence show as not checked.",
            )
        )
    else:
        checks.append(Check("licences", "Licences found", "unknown", "Found by the first collection."))

    # -- Collection ---------------------------------------------------------------------------
    stale_cutoff = (now - STALE_AFTER).strftime(ISO)
    if full:
        oldest = min((succeeded[k] for k in nightly if k not in theirs), default=None)
        if oldest and oldest < stale_cutoff and tenant["enabled"]:
            checks.append(
                Check(
                    "collection",
                    "Collection",
                    "warn",
                    "Some data is more than 36 hours old.",
                    "Check the worker is running. Data sources that keep failing are listed below.",
                    "collect",
                )
            )
        else:
            checks.append(Check("collection", "Collection", "ok", "Every data source has been collected."))
    elif collecting:
        checks.append(
            Check(
                "collection",
                "Collection",
                "pending",
                f"First full collection in progress: {len([k for k in nightly if k in succeeded])} "
                f"of {len(nightly)} data sources done.",
            )
        )
    else:
        done = len([k for k in nightly if k in succeeded])
        checks.append(
            Check(
                "collection",
                "Collection",
                "todo",
                f"First full collection not done yet ({done} of {len(nightly)} data sources).",
                "Collect everything now, or wait for the nightly collection.",
                "collect",
            )
        )

    failing = [
        (k, _title(k), r["error"] or "")
        for k, r in latest.items()
        if r["status"] == "failed" and k in REGISTRY and k not in theirs
    ]
    if failing:
        first = failing[0][2]
        fix = _explain(first)
        if "Global Reader" in first or REFUSED in first:
            fix = f"Assign Global Reader: {GLOBAL_READER_STEPS}."
        checks.append(
            Check(
                "sources",
                "Data sources",
                "bad",
                f"{plural(len(failing), 'data source')} failing: " + ", ".join(t for _, t, _ in failing) + ".",
                fix,
                "collection",
            )
        )
    elif latest and not theirs:
        checks.append(Check("sources", "Data sources", "ok", "None failing."))
    if theirs:
        about = shared_faults.Found(tuple(f for f in shared.faults if f.whole and f.collector in theirs))
        checks.append(
            Check(
                "shared",
                "Stopped at most clients",
                "info",
                f"{listed(about.titles)} can't be read at most clients. {about.lead}.",
                about.advice,
            )
        )

    steps = [
        Step("added", "Client added", True),
        Step("consent", "Admin consent granted", bool(tenant["consented_at"]), "grant admin consent"),
        Step(
            "global_reader",
            "Global Reader assigned",
            bool(result and result.get("global_reader")),
            "assign Global Reader to the app",
        ),
        Step(
            "collection",
            "First full collection done",
            full,
            "first full collection (collecting now)" if collecting else "collect everything",
        ),
        # New permissions from a batch don't count here: an onboarded client stays onboarded when Office Sentry
        # asks for more, and the What's new page asks for them (the "permissions" check says so).
        Step(
            "permissions",
            "Application permissions granted",
            bool(result and result.get("permissions_checked") and not permission_batch.missing_original(result)),
            "re-grant admin consent for the missing permissions"
            if permission_batch.missing_original(result)
            else "check the permissions",
        ),
    ]

    onboarding_steps = {"consent", "permissions", "global_reader", "collection"}
    if tenant["archived_at"]:
        status = "archived"
    elif not tenant["enabled"]:
        status = "paused"
    elif not tenant["consented_at"] or not full:
        # While onboarding, missing steps are the checklist, not problems; a sign-in failure still is.
        status = "attention" if any(c.problem and c.key not in onboarding_steps for c in checks) else "onboarding"
    elif any(c.problem for c in checks):
        status = "attention"
    else:
        status = "healthy"
    return Health(
        tenant=tenant,
        status=status,
        checks=checks,
        steps=steps,
        result=result,
        latest=latest,
        last_success=last_success,
        full_collection=full,
        collecting=collecting,
        app_name=(result or {}).get("app_name") or (connection["name"] if connection else "") or "Office Sentry",
        sources_done=sum(1 for k in nightly if k in latest and (k not in busy or k in again)),
        sources=len(nightly),
        failing=failing,
    )


def _app_checks(result: dict | None, name: str, defender=None) -> list[Check]:
    """``defender``: the Defender app's connection for the client's cloud, once it has its client ID."""
    if result is None:
        return [
            Check(
                "permissions",
                "Permissions",
                "unknown",
                "Not checked yet.",
                "Checked with every collection, or press Check connection now.",
                "check",
            ),
            Check(
                "global_reader",
                "Global Reader role",
                "unknown",
                "Not checked yet.",
                "Checked with every collection, or press Check connection now.",
                "check",
            ),
        ]
    if not result.get("client_id"):
        return [Check("permissions", "Permissions", "unknown", "Not checked: the client has no app connection.")]
    if result.get("app_found") is False:
        fix = (
            f"A Global Administrator of {name} grants admin consent with the consent link. If they deleted the "
            "app on purpose, offboard this client."
        )
        return [Check("permissions", "Permissions", "bad", "Office Sentry's app isn't in this tenant.", fix, "consent")]
    checks = []
    app = result.get("app_name") or "the Office Sentry app"
    if result.get("app_enabled") is False:
        checks.append(
            Check(
                "app_enabled",
                "App enabled",
                "bad",
                "The app is disabled in this tenant.",
                f"In {name}: Microsoft Entra admin centre → Enterprise applications → {app} → "
                "Properties → set Enabled for users to sign in to Yes.",
            )
        )
    missing = permission_batch.missing_original(result)
    new = permission_batch.waiting(result)
    # What the app asks for in this tenant's cloud: a national cloud may not offer some (clouds.no_permissions).
    fixed = permission_batch.normalised(result)
    granted = set(fixed.get("granted") or []) & set(PERMISSIONS)
    asked = len(granted) + len(fixed.get("missing") or []) or ALL_PERMISSIONS
    if not result.get("permissions_checked"):
        checks.append(
            Check(
                "permissions",
                "Permissions",
                "warn",
                "Couldn't read which permissions are granted.",
                f"A Global Administrator of {name} opens the consent link again; it grants every permission at once.",
                "consent",
            )
        )
    elif missing:
        checks.append(
            Check(
                "permissions",
                "Permissions",
                "bad",
                f"{len(missing)} of {asked} not granted: {', '.join(missing)}.",
                f"A Global Administrator of {name} opens the consent link again; it asks for every "
                "permission at once. Then press Check connection now.",
                "consent",
            )
        )
    elif new:
        release = permission_batch.releases(new)
        checks.append(
            Check(
                "permissions",
                "Permissions",
                "todo",
                f"{plural(len(new), 'new permission')} from Office Sentry {release} waiting for {name}'s approval: "
                f"{', '.join(new)}. Reports that need them say so; everything else works.",
                "Send the client the approval link from What's new. Their Global Administrator approves once, on "
                "Microsoft's page.",
                "whats_new",
            )
        )
    else:
        checks.append(Check("permissions", "Permissions", "ok", f"All {asked} granted."))
    extra = extra_permissions(result)
    if misplaced := [p for p in extra if p in defender_app.PERMISSIONS]:
        checks.append(_defenders(misplaced, result, app, name, defender))
    if extra := [p for p in extra if p not in misplaced]:
        checks.append(
            Check(
                "extra_permissions",
                "Extra permissions",
                "warn",
                f"The app has {plural(len(extra), 'permission')} Office Sentry doesn't ask for: {', '.join(extra)}.",
                "Office Sentry only needs the read-only permissions listed on its App connection page, so a stolen "
                "key shouldn't be able to do more. Remove the others from the app registration's API permissions in "
                f"your own tenant, then in {name}: Microsoft Entra admin centre → Enterprise applications → {app} → "
                "Permissions, revoke them. Then press Check connection now.",
                "check",
            )
        )

    if not result.get("roles_checked"):
        checks.append(
            Check(
                "global_reader",
                "Global Reader role",
                "warn",
                "Couldn't read the app's admin roles.",
                "Re-grant admin consent (RoleManagement.Read.Directory lets Office Sentry check this).",
                "consent",
            )
        )
    elif result.get("global_reader"):
        extra = extra_roles(result)
        if extra:
            roles = " and ".join(extra)
            checks.append(
                Check(
                    "global_reader",
                    "Global Reader role",
                    "warn",
                    f"Assigned, but the app also holds {roles}.",
                    f"Global Reader is all Office Sentry needs, and it can't change anything. In {name}: "
                    f"Microsoft Entra admin centre → Roles and admins → {extra[0]} → select {app} → "
                    "Remove assignments"
                    + (", and the same for the others." if len(extra) > 1 else ".")
                    + " Then press Check connection now.",
                    "check",
                )
            )
        else:
            checks.append(Check("global_reader", "Global Reader role", "ok", "Assigned."))
    else:
        others = [r for r in result.get("roles") or [] if r != "Global Reader"]
        summary = "Not assigned, so mailbox reports can't be collected."
        if others:
            summary = (
                f"Not assigned (the app holds {', '.join(others)} instead), so mailbox reports may not be collected."
            )
        checks.append(
            Check(
                "global_reader",
                "Global Reader role",
                "bad",
                summary,
                f"In {name}: {GLOBAL_READER_STEPS.removesuffix('the Office Sentry app')}{app}. "
                "Microsoft can take up to an hour to apply it; then press Check connection now.",
                "check",
            )
        )
    return checks


def _defenders(found: list[str], result: dict, app: str, name: str, defender) -> Check:
    """Defender for Endpoint's permissions on the main app, which is where somebody adding them by hand looks first."""
    named = ", ".join(defender_app.PERMISSIONS[p] for p in found)
    own = f"“{defender_app.NAME}”"
    if defender is not None and defender["client_id"] == result.get("client_id"):
        first = (
            "Here the main app is set up as the Defender app too, so give Defender an app of its own first: in your "
            f"own tenant, make a new app registration called {own} with these permissions and the certificate from "
            "the Defender app's card on App connection, and save its client ID on that card. Then"
        )
    elif defender is not None:
        first = f"“{defender['name']}” is set up here, so the main app can lose them."
    else:
        first = (
            "That app isn't set up here yet. If you want the Software weaknesses report, set it up first under "
            "Settings → Defender for Endpoint. Then"
        )
    remove = "remove them" if first.endswith("Then") else "Remove them"
    return Check(
        "defender_permissions",
        "Defender's permissions are on the wrong app",
        "warn",
        f"The main app has {plural(len(found), 'permission')} for Defender for Endpoint ({named}). It never uses them: "
        f"they belong only on the separate app {own}.",
        f"{first} {remove} from the main app's API permissions in your own tenant, and in {name}: Microsoft Entra "
        f"admin centre → Enterprise applications → {app} → Permissions, revoke them. Then press Check connection now.",
        "check",
    )


# Granted alongside what Office Sentry asks for but no more access: Exchange's newer name for
# Exchange.ManageAsApp, which is still limited to what the app's admin role (Global Reader) allows.
NOT_EXTRA = {"Exchange.ManageAsAppV2"}


def extra_permissions(result: dict | None) -> list[str]:
    """Permissions the tenant granted the app beyond what Office Sentry asks for."""
    r = permission_batch.normalised(result)
    return sorted(set(r.get("other") or []) - NOT_EXTRA) if r.get("permissions_checked") else []


def extra_roles(result: dict | None) -> list[str]:
    """Admin roles the app holds besides Global Reader (the only one it needs, and read-only)."""
    r = result or {}
    return [role for role in r.get("roles") or [] if role != "Global Reader"] if r.get("roles_checked") else []


def counts(health: Health) -> dict:
    """Short cell texts for the all-tenants admin table."""
    r = health.result or {}
    return {
        "consent": bool(health.tenant["consented_at"]),
        "missing": permission_batch.missing_original(r) if r.get("permissions_checked") else None,
        "waiting": permission_batch.waiting(r),
        "extra_permissions": extra_permissions(r),
        "global_reader": r.get("global_reader") if r.get("roles_checked") else None,
        "extra_roles": extra_roles(r),
        "failing": health.failing,
    }


def describe(health: Health) -> str:
    """One sentence about what to do next, for lists."""
    if health.status == "archived":
        return "Archived: hidden from lists and reports. Restore it to bring it back."
    if health.status == "paused":
        return "Collection and emailed reports are paused."
    step = health.next_step
    problems = health.problems
    if problems and health.status != "onboarding":
        first = problems[0]
        more = len(problems) - 1
        summary = first.summary[0].lower() + first.summary[1:]
        return f"{first.title}: {summary}" + (f" (and {plural(more, 'other problem')})" if more else "")
    if step:
        return f"Next: {step.todo or step.title[0].lower() + step.title[1:]}."
    return "Everything is working."
