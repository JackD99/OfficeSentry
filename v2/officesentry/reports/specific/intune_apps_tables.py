"""Rows for the report library's reports on the apps Intune sends out: each app and who gets it, what each group gets,
Apple licences, versions sent beside those installed, software that didn't come from Intune, settings pushed into apps,
and the phone apps no protection policy covers.

Counts of devices only: no row says whose device an app is on. Nothing here calls Microsoft.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime

from ... import installed_apps, intune
from ... import intune_apps as ia
from ...snapshot import TenantSnapshot
from ...text import plural
from ...values import as_text
from ..data_reports import DataReport, Section
from ..registry import source
from ..set_aside import NoLicence
from .policies_tables import (
    ACCESS,
    DELETED,
    EMPTY,
    FILLED,
    LEFT_OUT,
    NOT_KNOWN,
    NOT_READ,
    Reading,
)

APPS, GIVEN, GROUPS = "Apps in Intune", "Who gets each app", "Groups that get apps"
LICENCES, SENT, ELSEWHERE = "Apple licences", "Versions sent and installed", "Software Intune doesn't send"
SETTINGS, COVERED = "Settings pushed into apps", "Phone apps and protection"
NOT_COLLECTED = 'Apps in Intune haven\'t been collected yet. Refresh "Apps sent out by Intune" on the client page.'
NO_INTUNE = NoLicence("Apps sent out come from Intune, which this client doesn't have (or hasn't set up).")
INSTALLED, OFFERED, REMOVED = "Installed", "Offered", "Removed"
WHOLE = {"all_devices": "All devices", "all_users": "All users"}
WIDESPREAD = 10  # devices with an app before somebody would think of sending it out
STATES = {"waiting": "can't be read until the client approves it", "unavailable": "can't be read here"}
NOT_ANSWERED = "couldn't be read"


class Apps:
    """The apps added to Intune, and the groups they go to."""

    def __init__(self, snap: TenantSnapshot, now: datetime):
        self.snap, self.read = snap, snap.read_at(ia.COLLECTOR, now)
        self.parts = ia.status(snap)
        self.policies = Reading(snap)
        found = [a for a in snap.objects(ia.COLLECTOR, "intune_app") or [] if isinstance(a, dict)]
        self.apps = sorted(found, key=lambda a: (self.name(a).lower(), as_text(a.get("type"))))

    @staticmethod
    def name(app: dict) -> str:
        return as_text(app.get("name")) or "Unnamed app"

    @staticmethod
    def given(app: dict) -> list[dict] | None:
        """Who an app goes to, or None when that couldn't be read."""
        found = app.get("given")
        return [a for a in found if isinstance(a, dict)] if isinstance(found, list) else None

    def target(self, one: dict) -> tuple[str, str]:
        """The name of who an app goes to, and whether anybody is there."""
        return (
            (WHOLE[one["kind"]], "Everybody") if one.get("kind") in WHOLE else self.policies.group(one.get("groupId"))
        )

    def who(self, app: dict, what: str) -> list[str] | str:
        given = self.given(app)
        if given is None:
            return NOT_READ
        return list(dict.fromkeys(self.target(a)[0] for a in given if _does(a) == what))


def _does(one: dict) -> str:
    return LEFT_OUT if one.get("kind") == "exclude" else ia.INTENTS.get(one.get("intent"), NOT_KNOWN)


def _apps(r: Apps) -> Section:
    table = Section(
        APPS,
        ["App", "Made by", "Kind", "Runs on", "Installed for", "Offered to", "Removed from", "Reaches somebody"]
        + ["Last changed", "Version", "In use", "Ready to install", "Added"],
        intro="Every app somebody added to Intune. Installed means Intune puts it on by itself. Offered means people "
        "find it in the Company Portal and choose.",
        empty="Nobody has added an app to Intune.",
        optional=("Version", "In use", "Ready to install", "Added"),
        about=("App", "Kind", "Runs on"),
    )
    for app in r.apps:
        given, (kind, system) = r.given(app), ia.kind(app)
        states = [r.target(a)[1] for a in given or [] if _does(a) in (INSTALLED, OFFERED)]
        used = NOT_READ if given is None else "Yes" if any(_does(a) != LEFT_OUT for a in given) else "No"
        reaches = (
            NOT_READ
            if given is None
            else "Yes"
            if FILLED in states or "Everybody" in states
            else NOT_KNOWN
            if NOT_KNOWN in states
            else "No"
        )
        ready = {"published": "Yes", "notPublished": "No", "processing": "No"}.get(app.get("ready"), NOT_KNOWN)
        table.add(
            [
                r.name(app),
                as_text(app.get("publisher")),
                kind,
                system,
                r.who(app, INSTALLED),
                r.who(app, OFFERED),
                r.who(app, REMOVED),
                reaches,
                as_text(app.get("modified"))[:10],
                as_text(app.get("version")),
                used,
                ready,
                as_text(app.get("created"))[:10],
            ],
            "medium" if used == "Yes" and (ready == "No" or (states and reaches == "No")) else None,
            key=app["_id"],
        )
    return table


def _given(r: Apps) -> tuple[Section, Section]:
    table = Section(
        GIVEN,
        ["App", "Group", "What happens", "Members", "Group state", "Kind", "Runs on", "Filter"],
        intro="A row for each group an app goes to, or for everybody.",
        empty="No app is given to anybody.",
        optional=("Filter",),
        about=("App", "Group", "What happens"),
    )
    groups = Section(
        GROUPS,
        ["Group", "Installed for it", "Offered to it", "Removed from it", "Members", "Group state"],
        intro="What somebody gets by being in a group. Look here before you delete one.",
        empty="No app is given to a group.",
        about=("Group",),
    )
    held: dict[str, dict[str, list[str]]] = {}
    for app in r.apps:
        kind, system = ia.kind(app)
        for n, one in enumerate(r.given(app) or []):
            (name, state), id_, does = r.target(one), one.get("groupId"), _does(one)
            whole = one.get("kind") in WHOLE
            if not whole and id_:
                held.setdefault(id_, defaultdict(list))[does].append(r.name(app))
            table.add(
                [
                    r.name(app),
                    name,
                    does,
                    "" if whole or state == DELETED else r.policies.members.get(id_, NOT_KNOWN),
                    state,
                    kind,
                    system,
                    {"include": "Only those that match", "exclude": "All but those that match"}.get(
                        one.get("filter"), ""
                    ),
                ],
                "medium" if state == DELETED else "low" if state == EMPTY else None,
                key=f"{app['_id']}:{n}",
            )
    for id_, of in sorted(held.items(), key=lambda i: r.policies.group(i[0])[0].lower()):
        name, state = r.policies.group(id_)
        groups.add(
            [
                name,
                *(list(dict.fromkeys(of.get(does, []))) for does in (INSTALLED, OFFERED, REMOVED)),
                "" if state == DELETED else r.policies.members.get(id_, NOT_KNOWN),
                state,
            ],
            "medium" if state == DELETED else "low" if state == EMPTY else None,
            key=id_,
        )
    return table, groups


def _licences(r: Apps) -> Section:
    table = Section(
        LICENCES,
        ["App", "Bought", "In use", "Left", "Runs on", "Bought by", "Given to somebody"],
        intro="Licences bought in Apple Business Manager, most of them free. When none are left, the next person "
        "doesn't get the app.",
        empty="No apps were bought from Apple.",
        about=("App", "Runs on"),
    )
    for app in r.apps:
        held = app.get("licences")
        if ia.kind(app)[0] != "Bought from Apple" or not isinstance(held, dict):
            continue
        bought, used, given = held.get("bought"), held.get("used"), r.given(app)
        left = bought - used if isinstance(bought, int) and isinstance(used, int) else NOT_KNOWN
        table.add(
            [
                r.name(app),
                NOT_KNOWN if bought is None else bought,
                NOT_KNOWN if used is None else used,
                left,
                ia.kind(app)[1],
                as_text(held.get("account")),
                NOT_READ if given is None else bool(given),
            ],
            "medium" if left != NOT_KNOWN and left <= 0 and given else None,
            key=app["_id"],
        )
    return table


# -- Beside what's installed -----------------------------------------------------------------------

# What an installer adds to a product's name: its version, its size and its language.
_EXTRA = re.compile(
    r"\((?:x64|x86|64-?bit|32-?bit|arm64|user|machine|[a-z]{2}-[a-z]{2})[^)]*\)|\b(?:x64|x86|64-?bit|32-?bit|arm64)\b"
    r"|\bversion\b|\bv?\d+(?:\.\d+)+\b|\bfor windows(?: \d+)?(?: and later)?",
    re.IGNORECASE,
)


def plain(name: str) -> str:
    """An app's name without what an installer adds, to tell that two are the same: "7-Zip 24.09 (x64)" is "7-zip"."""
    return " ".join(re.sub(r"[()\s-]+$", "", _EXTRA.sub(" ", name)).lower().split())


def _beside(r: Apps) -> tuple[Section, Section] | None:
    found, status = installed_apps.apps(r.snap), installed_apps.status(r.snap)
    if found is None or (status or {}).get("state") != "read":
        return None
    here: dict[str, list[dict]] = defaultdict(list)
    for a in found:
        if installed_apps.platform(a.get("platform")) == ia.WINDOWS:
            here[plain(a["name"])].append(a)
    sent = Section(
        SENT,
        ["App", "Version sent", "Newest installed", "Older than installed", "Devices with it", "Last changed"],
        intro="Windows apps in use whose version somebody set in Intune, beside the newest one found on a computer "
        "here. Store apps aren't here, because they update themselves.",
        empty="No app here has a version set and is installed under the same name.",
        drifts=("Devices with it", "Newest installed"),
    )
    names = set()
    for app in r.apps:
        if ia.kind(app)[1] not in (ia.WINDOWS, ia.ANY):
            continue
        name, version = plain(r.name(app)), as_text(app.get("version"))
        names.add(name)
        installed = [as_text(a.get("version")) for a in here.get(name, []) if a.get("version")]
        if not version or not installed or r.given(app) == []:
            continue
        newest = max(installed, key=installed_apps.version_key)
        older = installed_apps.version_key(version) < installed_apps.version_key(newest)
        sent.add(
            [
                r.name(app),
                version,
                newest,
                older,
                sum(a.get("devices") or 0 for a in here[name]),
                as_text(app.get("modified"))[:10],
            ],
            "low" if older else None,
            key=app["_id"],
        )
    elsewhere = Section(
        ELSEWHERE,
        ["App", "Made by", "Devices", "Versions", "Newest version"],
        intro=f"Windows software on {WIDESPREAD} devices or more that isn't in Intune under the same name. Sending it "
        "from there keeps it on one version. Windows' own parts and Microsoft's apps aren't listed.",
        empty=f"Nothing on {WIDESPREAD} devices or more is missing from Intune.",
        drifts=("Devices",),
    )
    for name, of in sorted(here.items(), key=lambda i: (-sum(a.get("devices") or 0 for a in i[1]), i[0])):
        maker = next((as_text(a.get("publisher")) for a in of if a.get("publisher")), "")
        devices = sum(a.get("devices") or 0 for a in of)
        if (
            name in names
            or devices < WIDESPREAD
            or maker.lower().startswith("microsoft")
            or name.startswith("microsoft")
        ):
            continue
        versions = sorted({as_text(a.get("version")) for a in of} - {""}, key=installed_apps.version_key)
        elsewhere.add([of[0]["name"], maker, devices, len(versions), versions[-1] if versions else ""], key=name)
    return sent, elsewhere


# -- Settings and protection -----------------------------------------------------------------------


def _settings(r: Apps) -> Section:
    table = Section(
        SETTINGS,
        ["Policy", "Apps", "Works on", "Goes to", "In use", "Settings", "Last changed"],
        intro="Settings Intune puts into an app, such as the address an email app opens with. What they're called, "
        "never what they're set to.",
        empty="No settings are pushed into apps.",
        about=("Policy",),
    )
    names = {a["_id"]: r.name(a) for a in r.apps}
    known = r.parts[ia.APPS] == "read"
    for p in r.snap.objects(ia.COLLECTOR, "intune_app_setting") or []:
        apps, on_devices, what = p.get("apps"), p.get("on") == "devices", p.get("settings")
        if apps is None or (on_devices and not known):
            of = NOT_READ
        elif on_devices:
            of = sorted({names.get(a, "An app that was deleted") for a in apps})
        else:
            of = sorted({_phone_name(a) for a in apps})
        given = p.get("assignments")
        table.add(
            [
                as_text(p.get("name")) or "Unnamed policy",
                of,
                "Devices in Intune" if on_devices else "Protected apps on any phone",
                NOT_READ if given is None else r.policies.goes_to(p),
                NOT_READ if given is None else bool(given),
                what if isinstance(what, list) else "Set as one file",
                as_text(p.get("modified"))[:10],
            ],
            "low" if given == [] else None,
            key=p["_id"],
        )
    return table


def _phone_name(identifier: str) -> str:
    """An app's name from its store ID, whichever store it's from."""
    return next((n for p in ia.PLATFORMS if (n := ia.phone_app(identifier, p)) != identifier), identifier)


def _covered(r: Apps) -> Section:
    table = Section(
        COVERED,
        ["App", "Phone", "Protected", "Policies", "Made by Microsoft"],
        intro="The Microsoft apps people open work email and files in, and any other a policy covers. Without a "
        "protection policy, work data in an app can be copied anywhere on the phone. Only policies given to somebody "
        "count.",
        about=("App", "Phone"),
    )
    covered = {c["_id"]: c.get("apps") or [] for c in r.snap.objects(ia.COLLECTOR, "intune_covered_apps") or []}
    policies = intune.policies(r.snap, "app_protection")
    used = [p for p in policies if intune.assigned(p)]
    missing = {p.get("platform") for p in used if p["_id"] not in covered}
    for at, platform in enumerate(ia.PLATFORMS):
        held: dict[str, set[str]] = defaultdict(set)
        for p in used:
            if p.get("platform") == platform:
                for a in covered.get(p["_id"], []):
                    held[a.lower()].add(as_text(p.get("name")) or "Unnamed policy")
        common = [ids[at] for ids in ia.PHONE_APPS.values()]
        rows = [(ia.phone_app(i, platform), i, held.get(i, set())) for i in dict.fromkeys([*common, *held])]
        for name, id_, by in sorted(rows, key=lambda x: (bool(x[2]), x[0].lower())):
            state = "Yes" if by else NOT_READ if platform in missing else "No"
            phone = "iPhone and iPad" if platform == "iOS" else "Android"
            table.add(
                [name, phone, state, sorted(by), id_ in common],
                "medium" if state == "No" and name in ("Outlook", "Teams", "OneDrive") else None,
                key=f"{platform}:{id_}",
            )
    return table


@source(
    "intune-app-details",
    "Apps from Intune in detail",
    "Every app Intune sends out, who gets it, its licences, and what's installed that didn't come from there.",
    ("intune_apps", "intune_policies", "groups", "group_nesting", "detected_apps"),
    needs=(ACCESS,),
)
def intune_app_details(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    r = Apps(snap, now)
    if r.parts is None:
        out.unavailable = NOT_COLLECTED
        return
    if set(r.parts.values()) == {"unavailable"}:
        out.unavailable = NO_INTUNE
        return
    for part, state in r.parts.items():
        if state != "read":
            out.notes.append(f"{part.capitalize()} {STATES.get(state, NOT_ANSWERED)}.")
    tables: list[Section | None] = []
    if r.parts[ia.APPS] == "read":
        unread = sum(r.given(a) is None for a in r.apps)
        if unread:
            out.notes.append(f"Who gets {plural(unread, 'app')} couldn't be read, so some answers may be short.")
        tables += [_apps(r), *_given(r), _licences(r), *(_beside(r) or ())]
    if r.parts[ia.SETTINGS] == "read":
        tables.append(_settings(r))
    if r.parts[ia.COVERED] == "read":
        tables.append(_covered(r))
    out.sections = [t for t in tables if t is not None]
