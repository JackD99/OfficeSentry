"""Which compliance settings each device fails, read by the Devices collector after the devices themselves, so the
reasons and the devices are always from the same moment.

One request lists every compliance setting with how many devices fail it, and one more for each setting that some do
lists those devices. Asking device by device would be a request for each. When every device is compliant nothing is
asked at all.

It's only ever extra: whatever Microsoft answers, the devices are stored and the run succeeds. The reports then say
"Not compliant" without a reason, as they did before Office Sentry asked.
"""

from __future__ import annotations

from urllib.parse import quote

from ..compliance import FAILED, FAILING, FAILS, NOT_ASKED, NOT_MET, PART, READ, REASONS, REFUSED, STATUS
from ..graph import GraphError, unanswered
from .base import RunContext
from .connection import awaiting

PERMISSION = "DeviceManagementConfiguration.Read.All"
SETTINGS = "/deviceManagement/deviceCompliancePolicySettingStateSummaries"
# Leaves out the devices that meet the setting, which at a large client are nearly all of them. Microsoft doesn't
# document filters on this list, so a refusal is asked again without it.
NOT_COMPLIANT = "NOT(state eq 'compliant')"
MOST_PAGES = 60  # for a client; the settings that most devices fail come first
COUNTS = ("nonCompliantDeviceCount", "errorDeviceCount", "conflictDeviceCount")
NOBODY = "00000000-0000-0000-0000-000000000000"


def read(ctx: RunContext, managed: list[dict]) -> None:
    failing = {d["id"]: d for d in managed if d.get("complianceState") in NOT_MET}
    state, found = NOT_ASKED, {}
    if failing:
        state, found = _ask(ctx, failing)
    ctx.objects(STATUS, [("status", {"state": state})])
    if found:
        ctx.objects(REASONS, [(device, {"fails": found[device]}) for device in sorted(found)])


def _count(setting: dict) -> int:
    return sum(n for n in (setting.get(k) for k in COUNTS) if isinstance(n, int))


def _ask(ctx: RunContext, failing: dict[str, dict]) -> tuple[str, dict[str, list[dict]]]:
    if awaiting(ctx, PERMISSION):
        ctx.log(f"Why devices aren't compliant isn't read: waiting for the client to approve {PERMISSION}")
        return REFUSED, {}
    try:
        listed = ctx.graph.get_all(SETTINGS, max_pages=MOST_PAGES)
    except GraphError as exc:
        ctx.log(f"Why devices aren't compliant wasn't readable: {exc.message}", "warning")
        return FAILED if unanswered(exc) or not exc.status else REFUSED, {}
    settings = sorted((s for s in listed.items if s.get("id") and _count(s)), key=lambda s: (-_count(s), s["id"]))
    pages, whole, only = listed.pages, not listed.truncated, {"$filter": NOT_COMPLIANT}
    rows: list[tuple[dict, dict]] = []
    for setting in settings:
        if pages >= MOST_PAGES:
            whole = False
            break
        path = f"{SETTINGS}/{quote(setting['id'], safe='')}/deviceComplianceSettingStates"
        try:
            try:
                states = ctx.graph.get_all(path, params=only, max_pages=MOST_PAGES - pages)
            except GraphError as exc:
                if exc.status != 400 or not only:
                    raise
                only = None
                pages += 1
                states = ctx.graph.get_all(path, max_pages=max(MOST_PAGES - pages, 1))
        except GraphError as exc:
            ctx.log(f"Which devices fail {setting['id']} wasn't readable: {exc.message}", "warning")
            whole = False
            if unanswered(exc) or not exc.status:
                break  # every other setting would wait out the same retries
            continue
        pages += states.pages
        whole = whole and not states.truncated
        rows += [(setting, s) for s in states.items if s.get("deviceId") in failing and s.get("state") in FAILING]
    if not whole:
        ctx.log("Some of the reasons devices aren't compliant weren't read", "warning")
    if not rows and not whole:
        return FAILED, {}
    return (READ if whole else PART), _by_device(failing, rows)


def _by_device(failing: dict[str, dict], rows: list[tuple[dict, dict]]) -> dict[str, list[dict]]:
    """Each device's failing settings. Intune keeps a state for everyone who has signed in to a device, and an old one
    can outlast the problem, so somebody else's counts only for a device its own person's don't explain. In the same
    way, a setting that couldn't be checked is only the reason when none is failed."""
    kept: dict[str, dict[bool, dict[str, dict]]] = {}
    for setting, s in rows:
        user = failing[s["deviceId"]].get("userId")
        own = s.get("userId") in (None, "", NOBODY, user) or not user
        fail = {
            "setting": setting.get("setting") or setting["id"],
            "name": setting.get("settingName"),
            "state": s["state"],
        }
        mine = kept.setdefault(s["deviceId"], {}).setdefault(own, {})
        if mine.get(fail["setting"], {}).get("state") != FAILS:
            mine[fail["setting"]] = fail
    out = {}
    for device, by in kept.items():
        fails = list((by.get(True) or by[False]).values())
        fails = [f for f in fails if f["state"] == FAILS] or fails
        out[device] = sorted(fails, key=lambda f: f["setting"])
    return out
