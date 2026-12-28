"""AI tools a client's people have connected to their work accounts, or have on managed devices.

Two sources, joined under the tool's name:

* **Connected:** an app from outside Microsoft in the client's Entra ID, known by its ID (``known_apps``), with what it
  was allowed to reach (Apps and consents) and when it last signed in (App sign-ins).
* **On a device:** an app Intune found (Installed apps). Intune gives no ID that's the same everywhere, only the name
  the installer uses, so ``ON_DEVICES`` lists whole names and never a word in one, and where a name could be
  another product's, the maker has to match as well.

What somebody types into a website without connecting an account leaves no trace in either.

An engineer can mark a tool as allowed for a client (``allow``), and then only the others stand out. That's a note in
Office Sentry: nothing changes at Microsoft. It covers what the tool could reach on that day, so one that reaches more
since is pointed out again.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime

from . import known_apps
from .app_access import HIGH_RISK_PERMISSIONS
from .db import utcnow
from .devices import is_company, parse_ts
from .snapshot import TenantSnapshot
from .values import as_count

# -- What a permission reaches ----------------------------------------------------------------------------------------

EMAIL, FILES, CALENDAR, CHATS = "Email", "Files", "Calendar", "Teams messages"
MEETINGS, CONTACTS, DIRECTORY = "Meetings and calls", "Contacts", "People and groups"
NOTES, TASKS = "Notes", "Tasks"
# By the first word of a permission ("Mail" in Mail.Read). One that isn't here is shown as Microsoft writes it, so it's
# never taken for nothing.
_REACHES = {
    EMAIL: (
        "Mail",
        "MailboxSettings",
        "MailboxFolder",
        "MailboxItem",
        "EWS",
        "IMAP",
        "POP",
        "SMTP",
        "full_access_as_user",
    )
    + ("full_access_as_app",),
    FILES: ("Files", "Sites", "AllSites", "MyFiles", "SharePointTenantSettings"),
    CALENDAR: ("Calendars", "Place"),
    CHATS: ("Chat", "ChatMessage", "ChannelMessage"),
    MEETINGS: ("OnlineMeetings", "OnlineMeetingArtifact", "OnlineMeetingTranscript", "OnlineMeetingRecording")
    + ("OnlineMeetingAiInsight", "Calls", "CallRecords", "CallTranscripts", "CallRecordings", "VirtualEvent"),
    CONTACTS: ("Contacts",),
    DIRECTORY: ("User", "Directory", "Group", "GroupMember", "People", "Team", "TeamMember", "TeamSettings", "Channel")
    + ("ChannelMember", "ChannelSettings", "OrgContact", "Organization", "Member"),
    NOTES: ("Notes",),
    TASKS: ("Tasks",),
}
_BY_WORD = {word.lower(): reach for reach, words in _REACHES.items() for word in words}
# Signing somebody in, and that person's own name and address. Not reaching anything.
SIGN_IN = {"openid", "profile", "email", "offline_access", "user.read"}


def reach(permission: str) -> str:
    """What a permission reaches in a word or two, or "" for one that only signs a person in."""
    if permission.lower() in SIGN_IN:
        return ""
    return _BY_WORD.get(permission.split(".")[0].lower(), permission)


# -- What an installed AI tool is called ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Installed:
    tool: str  # the same name as in ``known_apps``, when the tool is there too
    names: tuple[str, ...]  # as the installer names itself, without a version
    source: str
    maker: str = ""  # in the publisher Intune gives; one that says somebody else isn't this tool
    common: bool = False  # other products use the name, so the maker has to be there too


_CASK = "https://formulae.brew.sh/cask/"  # Homebrew's list: the name of the app each one installs
ON_DEVICES: tuple[Installed, ...] = (  # all checked on 24 December 2026
    Installed("AnythingLLM", ("AnythingLLM",), _CASK + "anythingllm"),
    Installed("ChatGPT", ("ChatGPT", "ChatGPT Classic", "ChatGPT Atlas"), _CASK + "chatgpt", "OpenAI"),
    # From the Microsoft Store, where Intune gives the package's name. "OpenAI.Codex" is ChatGPT there.
    Installed("ChatGPT", ("OpenAI.ChatGPT-Desktop",), "https://apps.microsoft.com/detail/9NT1R1C2HH7J"),
    Installed("ChatGPT", ("OpenAI.Codex",), "https://apps.microsoft.com/detail/9PLM9XGG6VKS"),
    Installed("ChatGPT", ("OpenAI.CodexBeta",), "https://apps.microsoft.com/detail/9N8CJ4W95TBZ"),
    Installed("Cherry Studio", ("Cherry Studio",), _CASK + "cherry-studio"),
    Installed("Claude", ("Claude", "Claude Duet"), _CASK + "claude", "Anthropic"),
    Installed("Codex", ("Codex",), _CASK + "codex-app", "OpenAI", common=True),
    Installed("Comet", ("Comet",), _CASK + "comet", "Perplexity", common=True),
    Installed("Fathom", ("Fathom",), _CASK + "fathom", "Fathom", common=True),
    Installed("Gemini", ("Gemini",), _CASK + "google-gemini", "Google", common=True),
    Installed("GitHub Copilot", ("GitHub Copilot",), _CASK + "github-copilot-app", "GitHub"),
    Installed("GPT4All", ("GPT4All",), _CASK + "gpt4all"),
    Installed("Granola", ("Granola",), _CASK + "granola", "Granola", common=True),
    Installed("Krisp", ("Krisp",), _CASK + "krisp", "Krisp"),
    Installed("LM Studio", ("LM Studio",), _CASK + "lm-studio"),
    Installed("Manus", ("Manus Studio",), _CASK + "manus"),
    Installed("Ollama", ("Ollama",), _CASK + "ollama-app"),
    Installed("Perplexity", ("Perplexity",), _CASK + "perplexity", "Perplexity"),
    Installed("Plaud", ("Plaud",), _CASK + "plaud"),
    Installed("Read AI", ("Read AI",), _CASK + "read-ai"),
    Installed("Superwhisper", ("Superwhisper",), _CASK + "superwhisper"),
    Installed("tl;dv", ("tldv", "tl;dv"), _CASK + "tldv"),
    Installed("Wispr Flow", ("Wispr Flow",), _CASK + "wispr-flow"),
)
_BY_NAME = {name.lower(): i for i in ON_DEVICES for name in i.names}
# What installers add after the name: "Claude 1.0.2", "LM Studio (User)", "Ollama version 0.5.1".
_EXTRA = re.compile(r"\s*(?:\((?:user|machine|x64|x86|arm64|64-bit|32-bit)\)|(?:version\s+)?v?\d+(?:\.\d+)+)$", re.I)


def on_device(name: object, publisher: object = None) -> str | None:
    """Which AI tool an app Intune found is, going by its whole name, or None."""
    if not isinstance(name, str):
        return None
    text = " ".join(name.split())
    while (shorter := _EXTRA.sub("", text)) != text:
        text = shorter
    found = _BY_NAME.get(text.lower())
    if found is None:
        return None
    by = publisher.strip().lower() if isinstance(publisher, str) else ""
    if found.maker and by and found.maker.lower() not in by:
        return None
    return None if found.common and not by else found.tool


# -- What an engineer has allowed -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Allowed:
    by: str
    at: str
    reached: frozenset[str]  # what the tool could reach then


def allowed(conn, tenant_id: int, by: str | None = None) -> dict[str, Allowed]:
    """The AI tools marked as allowed for a client, by name; with ``by``, those that were at that time."""
    rows = conn.execute("SELECT * FROM allowed_ai_tools WHERE tenant_id = ? ORDER BY tool", (tenant_id,))
    return {
        r["tool"]: Allowed(r["allowed_by"], r["allowed_at"], frozenset(json.loads(r["reached"])))
        for r in rows
        if by is None or r["allowed_at"] <= by
    }


def allow(conn, tenant_id: int, tool: Tool, user: str) -> None:
    """Mark a tool as allowed, with what it can reach now."""
    conn.execute(
        "INSERT INTO allowed_ai_tools (tenant_id, tool, reached, allowed_by, allowed_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (tenant_id, tool) DO UPDATE SET reached = excluded.reached, allowed_by = excluded.allowed_by,"
        " allowed_at = excluded.allowed_at",
        (tenant_id, tool.name, json.dumps(sorted(tool.covers)), user, utcnow()),
    )


def undo(conn, tenant_id: int, tool: str) -> bool:
    return conn.execute("DELETE FROM allowed_ai_tools WHERE tenant_id = ? AND tool = ?", (tenant_id, tool)).rowcount > 0


# -- The tools at a client --------------------------------------------------------------------------------------------

ON_ITS_OWN = "{}, on its own"  # reaches this with nobody signed in, so everyone's


@dataclass
class Person:
    """Somebody who connected a tool to their own account."""

    object_id: str
    permissions: set[str] = field(default_factory=set)


@dataclass
class Device:
    object_id: str
    name: str
    user: str  # who Intune says uses it
    versions: set[str] = field(default_factory=set)


@dataclass
class Tool:
    name: str
    maker: str = ""
    connected: bool = False
    on: bool = False  # at least one of its apps can sign in
    unread: bool = False  # what it holds on its own couldn't be read
    everyone: set[str] = field(default_factory=set)  # permissions an admin gave it for everyone
    itself: set[str] = field(default_factory=set)  # and to work with nobody signed in
    people: dict[str, Person] = field(default_factory=dict)
    last: datetime | None = None
    installed: bool = False
    installs: int = 0  # as Intune counts them, so a device with two versions counts twice
    devices: dict[str, Device] = field(default_factory=dict)  # the company's own, by name
    unnamed: int = 0  # personal ones, or whose owner isn't known: counted, never named
    devices_unread: bool = False  # which devices isn't known for some of its versions
    allowed: Allowed | None = None

    @property
    def permissions(self) -> set[str]:
        return self.everyone | self.itself | {p for who in self.people.values() for p in who.permissions}

    @property
    def reaches(self) -> list[str]:
        return reached(self.permissions)

    @property
    def for_everyone(self) -> bool:
        return bool(self.everyone or self.itself)

    @property
    def covers(self) -> set[str]:
        """What marking it as allowed says yes to: what it reaches, and which of that with nobody signed in."""
        return {*self.reaches, *(ON_ITS_OWN.format(r) for r in reached(self.itself))}

    @property
    def more(self) -> list[str]:
        """What it reaches now that it didn't when it was marked as allowed."""
        return sorted(self.covers - self.allowed.reached) if self.allowed and self.on else []

    @property
    def is_allowed(self) -> bool:
        return self.allowed is not None and not self.more

    @property
    def powerful(self) -> bool:
        return bool(self.itself & HIGH_RISK_PERMISSIONS)


def reached(permissions) -> list[str]:
    """What these permissions reach, the things people ask about first."""
    order = list(_REACHES)
    found = {r for p in permissions if (r := reach(p))}
    return sorted(found, key=lambda r: (order.index(r) if r in order else len(order), r.lower()))


def installed_state(snap: TenantSnapshot) -> str:
    """How far what's on devices was read: "read", "unavailable" (no Intune), "failed", "old" (read before the devices
    behind each AI tool were) or "" when it never was."""
    rows = snap.objects("detected_apps", "detected_app_status")
    if rows is None:
        return ""
    status = rows[0] if rows and isinstance(rows[0], dict) else {}
    state = status.get("state") or "failed"
    return "old" if state == "read" and "aiUnread" not in status else state


def tools(snap: TenantSnapshot) -> list[Tool]:
    """Every AI tool found at the client, connected or on a device, by name."""
    out: dict[str, Tool] = {}
    _connected(snap, out)
    _on_devices(snap, out)
    for name, said in allowed(snap.conn, snap.tenant["id"], snap.as_of).items():
        if name in out:
            out[name].allowed = said
    return sorted(out.values(), key=lambda t: t.name.lower())


def _connected(snap: TenantSnapshot, out: dict[str, Tool]) -> None:
    ours: dict[str, Tool] = {}  # by the app's object ID at the client
    seen = {
        a["_id"].lower(): a for a in snap.objects("app_sign_ins", "app_activity") or [] if isinstance(a.get("_id"), str)
    }
    for sp in snap.objects("app_consents", "service_principal") or []:
        if (app := known_apps.by_id(sp.get("appId"), known_apps.AI)) is None:
            continue
        tool = ours[sp["_id"]] = out.setdefault(app.name, Tool(app.name))
        tool.maker, tool.connected = app.maker, True
        tool.on |= sp.get("accountEnabled") is not False
        tool.unread |= bool(sp.get("permissionsUnread"))
        used = seen.get(app.app_id) or {}
        times = [t for k, v in used.items() if not k.startswith("_") and (t := parse_ts(v))]
        tool.last = max([*times, *([tool.last] if tool.last else [])], default=None)
    for g in snap.objects("app_consents", "delegated_grant") or []:
        # One of a tool's apps calling another of its own reaches nothing of the client's by itself.
        if (tool := ours.get(g.get("clientId"))) is None or ours.get(g.get("resourceId")) is tool:
            continue
        scopes = {s for s in g.get("scopes") or [] if isinstance(s, str)}
        if g.get("consentType") == "AllPrincipals":
            tool.everyone |= scopes
        elif isinstance(who := g.get("principalId"), str) and who:
            tool.people.setdefault(who, Person(who)).permissions |= scopes
    for p in snap.objects("app_consents", "app_permission") or []:
        tool = ours.get(p.get("clientId"))
        if tool is not None and ours.get(p.get("resourceId")) is not tool and isinstance(p.get("permission"), str):
            tool.itself.add(p["permission"])


def _on_devices(snap: TenantSnapshot, out: dict[str, Tool]) -> None:
    known = {}  # the app and version, by the ID Intune gives it
    for a in snap.objects("detected_apps", "detected_app") or []:
        if (name := on_device(a.get("name"), a.get("publisher"))) is None:
            continue
        tool = known[a["_id"]] = out.setdefault(name, Tool(name))
        tool.maker = tool.maker or a.get("publisher") or ""
        tool.installed = True
        tool.installs += a.get("devices") or 0
    versions = {a["_id"]: a.get("version") for a in snap.objects("detected_apps", "detected_app") or []}
    # Collections before 2.29 named every device, so whose each one is comes from the list of devices.
    company = {d["_id"] for d in snap.objects("devices", "managed_device") or [] if is_company(d)}
    listed, others = set(), {}
    for row in snap.objects("detected_apps", "ai_tool_devices") or []:
        if (tool := known.get(row["_id"])) is None or not isinstance(row.get("on"), list):
            continue
        listed.add(row["_id"])
        tool.unnamed += as_count(row.get("others"))
        for d in row["on"]:
            if "others" not in row and d["id"] not in company:
                others.setdefault(tool.name, set()).add(d["id"])
                continue
            device = tool.devices.setdefault(d["id"], Device(d["id"], d.get("name") or d["id"], d.get("user") or ""))
            if versions.get(row["_id"]):
                device.versions.add(versions[row["_id"]])
    for name, unnamed in others.items():
        out[name].unnamed += len(unnamed)
    for app, tool in known.items():
        tool.devices_unread |= app not in listed
