"""AI tools: those people have connected to their work accounts or have on managed devices, what each can reach, and
whether an engineer has allowed it for the client.

``officesentry/ai_tools.py`` finds them; this lays them out as one row a tool, with the people and the devices behind
each number in tables of their own. It can't see a tool somebody uses in a browser without connecting an account, and
says so wherever it could be read as "nobody uses AI here".
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from .. import ai_tools as ai
from .. import devices
from ..snapshot import TenantSnapshot
from ..text import plural
from . import views
from .data_reports import DataReport, PageLink, Rows, RowsLink, Section, Tile, _leave_out_empty
from .registry import report

KEY = "ai-tools"
TOOLS, PEOPLE, ON_DEVICES = "AI tools", "People with an AI tool", "Devices with an AI tool"
NOT_COLLECTED = (
    "AI tools are found in the client's apps, which haven't been collected yet. Refresh \"Apps and consents\" on the "
    "client page."
)
UNSEEN = "A tool somebody uses in a browser without connecting their work account can't be seen."

DATA, SIGNS_IN, DEVICES_ONLY = "Can reach data", "Only signs people in", "Only on devices"
OFF, NO_ACCESS, NOT_KNOWN = "Switched off", "No access now", "Not known"
IDLE = (OFF, NO_ACCESS)
ALLOWED, MORE, UNDECIDED = "Allowed", "Reaches more now", "Not decided"
EVERYONE = "Everyone"
ADMIN, THEMSELVES = "An admin", "The people using it"
NEVER_SEEN = "No sign-in on record"
SINCE_ALLOWED = "New since it was allowed"


def access(tool: ai.Tool) -> str:
    if tool.connected and tool.on:
        if tool.reaches:
            return DATA
        if tool.unread:
            return NOT_KNOWN
        if tool.permissions:
            return SIGNS_IN
    if tool.installed:
        return DEVICES_ONLY
    return NO_ACCESS if tool.on else OFF


def decision(tool: ai.Tool) -> str:
    if tool.more:
        return MORE
    if tool.is_allowed:
        return ALLOWED
    return "" if access(tool) in IDLE else UNDECIDED


def _flag(tool: ai.Tool) -> str | None:
    if decision(tool) in ("", ALLOWED):
        return None
    if access(tool) != DATA:
        return "low"
    return "high" if tool.powerful else "medium"


def _approved(tool: ai.Tool) -> list[str]:
    if not tool.connected:
        return []
    return [*([ADMIN] if tool.for_everyone else []), *([THEMSELVES] if tool.people else [])]


def _behind(snap: TenantSnapshot, said: str, table: str, tool: str) -> str:
    """A number that opens the rows it counts, on the report as it is now."""
    if snap.as_of:
        return said
    view = views.View(filters={(views.slug(table), "tool"): [tool]})
    path = f"/tenants/{snap.tenant['id']}/data/{KEY}"
    return RowsLink(said, views.link(path, view, views.anchor(views.slug(table))))


def _last_used(tool: ai.Tool, readable: bool) -> str:
    if not tool.connected:
        return ""
    if not readable:
        return NOT_KNOWN
    return tool.last.date().isoformat() if tool.last else NEVER_SEEN


def _tools(snap: TenantSnapshot, found: Iterable[ai.Tool], state: str, readable: bool) -> Section:
    table = Section(
        TOOLS,
        [
            "Tool",
            "Access",
            "Can reach",
            "People",
            "Devices",
            "Approved by",
            "Last used",
            "Decision",
            SINCE_ALLOWED,
            "Maker",
            "Permissions",
        ],
        intro="AI tools connected to a work account or found on a managed device. Mark the ones the client is happy "
        f"with as allowed, and only the others stay flagged. {UNSEEN}",
        empty="None of the AI tools Office Sentry recognises is connected to a work account or on a managed device. "
        f"That doesn't mean nobody uses one. {UNSEEN}",
        # Last used moves every day, and a decision is made in Office Sentry, so neither is a change at the client.
        drifts=("Last used", "Decision", SINCE_ALLOWED),
        optional=("Maker", "Permissions"),
        needs=("app_consents",),
        meanings={
            "Access": {
                DATA: "It can read or change what's listed: for the people who connected it, or for everyone where an "
                "admin approved it.",
                SIGNS_IN: "People sign in to it with their work account. It gets their name and email address only.",
                DEVICES_ONLY: "It's installed, and nobody has connected it to their work account.",
                OFF: "An admin switched it off for this client, so nobody can sign in to it.",
                NO_ACCESS: "It's still listed in Entra ID, but nobody's approval for it is left.",
                NOT_KNOWN: "What it can reach couldn't be read this time.",
            }
        },
    )
    for tool in found:
        if tool.for_everyone:
            people = _behind(snap, EVERYONE, PEOPLE, tool.name)
        elif tool.people:
            people = _behind(snap, str(len(tool.people)), PEOPLE, tool.name)
        else:
            people = "0" if tool.connected else ""
        if state != "read" or (tool.devices_unread and not (tool.devices or tool.unnamed)):
            on = "" if state == "unavailable" else NOT_KNOWN if state != "read" or tool.installed else "0"
        elif tool.devices:
            said = f"{len(tool.devices)}{' or more' if tool.devices_unread else ''}"
            on = _behind(snap, f"{said}, and {tool.unnamed} not named" if tool.unnamed else said, ON_DEVICES, tool.name)
        elif tool.unnamed:
            on = f"{tool.unnamed} not named"
        else:
            on = "0"
        table.add(
            [
                tool.name,
                access(tool),
                tool.reaches,
                people,
                on,
                _approved(tool),
                _last_used(tool, readable),
                decision(tool),
                tool.more,
                tool.maker,
                sorted(tool.permissions),
            ],
            _flag(tool),
            key=tool.name,
        )
    _leave_out_empty(table, SINCE_ALLOWED, "Devices")
    return table


def _people(snap: TenantSnapshot, found: Iterable[ai.Tool]) -> Section:
    table = Section(
        PEOPLE,
        ["Person", "Tool", "Can reach", "Approved by", "Permissions"],
        intro="Who has connected each tool to their work account, and what it can reach for them. Everyone means an "
        "admin approved it for the whole organisation, whether or not each person uses it.",
        empty="Nobody has connected an AI tool Office Sentry recognises to their work account.",
        optional=("Permissions",),
        needs=("app_consents",),
        about=("Person", "Tool"),
    )
    names = {u["_id"]: u.get("userPrincipalName") or u.get("displayName") for u in snap.objects("users", "user") or []}
    for tool in found:
        if tool.for_everyone:
            held = tool.everyone | tool.itself
            table.add([EVERYONE, tool.name, ai.reached(held), ADMIN, sorted(held)], key=f"everyone|{tool.name}")
        for who in sorted(tool.people.values(), key=lambda p: str(names.get(p.object_id) or "~").lower()):
            table.add(
                [
                    names.get(who.object_id) or f"Unknown account ({who.object_id})",
                    tool.name,
                    ai.reached(who.permissions),
                    "That person",
                    sorted(who.permissions),
                ],
                key=f"{who.object_id}|{tool.name}",
                person=who.object_id,
            )
    return table


def _devices(snap: TenantSnapshot, found: Iterable[ai.Tool], state: str) -> Section:
    table = Section(
        ON_DEVICES,
        ["Device", "Tool", "Person", "Version"],
        intro="The company's computers and phones that have an AI tool installed, and who uses each. Personal devices, "
        "and any whose owner Intune doesn't know, are counted above and never named.",
        empty={
            "read": "None of the AI tools Office Sentry recognises is installed on a company device.",
            "unavailable": "Not known: installed apps come from Intune, which this client doesn't have.",
        }.get(state, "Not known: which devices have an AI tool hasn't been read."),
        about=("Device", "Tool"),
    )
    rows = []
    for tool in found:
        for d in tool.devices.values():
            href = devices.page_of(snap, {"_id": d.object_id})
            name = PageLink(d.name, href) if href else d.name
            rows.append((d.name.lower(), [name, tool.name, d.user, sorted(d.versions)], f"{d.object_id}|{tool.name}"))
    for _, row, key in sorted(rows, key=lambda r: (r[0], r[1][1].lower())):
        table.add(row, key=key)
    return table


@report(
    KEY,
    "AI tools and agents",
    "The AI tools people have connected to their work accounts or have on managed devices, such as ChatGPT, Claude or "
    "Otter.ai: who has each, what it can reach, when it was last used and who approved it.",
    ("app_consents", "app_sign_ins", "detected_apps", "users", "devices"),
    group="devices",
    order=34,
    keywords="ai artificial intelligence chatgpt openai claude perplexity gemini otter fireflies read ai fathom "
    "notetaker meeting recorder transcription assistant shadow ai shadow it allowed approved consent oauth which ai "
    "tools can reach our data",
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    state = ai.installed_state(snap)
    connected = snap.has("app_consents")
    if not connected and state != "read":
        out.unavailable = NOT_COLLECTED
        return
    status = (snap.objects("app_sign_ins", "app_sign_in_status") or [{}])[0]
    readable = bool(status.get("available"))
    order = {"high": 0, "medium": 1, "low": 2, None: 3}
    found = sorted(ai.tools(snap), key=lambda t: (order[_flag(t)], access(t) in IDLE, t.name.lower()))
    table, people, on = _tools(snap, found, state, readable), _people(snap, found), _devices(snap, found, state)
    out.sections = [table, people, on]
    out.parts = {"detected_apps": "read" if state in ("read", "unavailable") else "failed"}

    reach = sum(access(t) == DATA for t in found)
    waiting = [t for t in found if decision(t) in (UNDECIDED, MORE)]
    everyone = sum(t.for_everyone for t in found)
    who = {p for t in found for p in t.people}
    machines = {d for t in found for d in t.devices}
    unread = any(t.devices_unread for t in found)
    out.facts = {"unread": unread or any(t.unread for t in found), "state": state}
    out.tiles = [
        Tile(
            "AI tools that can reach data",
            reach,
            "Email, files, meetings and more",
            rows=Rows(TOOLS, {"Access": DATA}),
            needs=("app_consents",),
        ),
        Tile(
            "Not allowed yet",
            len(waiting),
            "Tools nobody has marked as allowed for this client",
            "warn" if waiting else "ok",
            Rows(TOOLS, {"Decision": [UNDECIDED, MORE]}),
            needs=("app_consents",),
        ),
        Tile(
            "People who connected one",
            len(who),
            f"And everyone, for {plural(everyone, 'tool')} an admin approved"
            if everyone
            else "To their own work account",
            rows=Rows(PEOPLE, {"Approved by": "That person"}, by="person and tool"),
            needs=("app_consents",),
        ),
    ]
    if state == "read" and (machines or not unread):
        out.tiles.append(
            Tile(
                "Company devices with one",
                f"{len(machines)} or more" if unread else len(machines),
                "Owned by the company and managed in Intune",
                rows=Rows(ON_DEVICES, by="device and tool"),
            )
        )
    if state == "read" and unread:
        out.notes.append("Which devices have some of these tools couldn't be read, so the list of devices is short.")
    elif state not in ("read", "unavailable"):
        out.notes.append(
            'Which AI tools are on managed devices isn\'t known yet. Refresh "Installed apps" on the client page.'
        )
    if connected and not readable and any(t.connected for t in found):
        out.notes.append(
            "When each tool was last used couldn't be read. Microsoft only says for clients with Entra ID P1."
        )
    out.footnote = (
        f"{UNSEEN} Office Sentry recognises the AI tools it has a confirmed app ID or installer name for; Apps and "
        "consents lists every other app with access, and Copilot has reports of its own. Last used is for the tool, "
        "not for each person. An admin can also approve a tool for one person, which looks the same as that person "
        "approving it. Marking a tool as allowed changes nothing at Microsoft: to take its access away, use Enterprise "
        "applications in the Microsoft Entra admin center."
    )
