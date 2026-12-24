"""Findings by what they're about: one job for a person, a device or an item, however many checks flag it.

A finding stores Microsoft's id for what it's about (``findings.object_id``), so findings are put together on that id
and never on a name, which two people or two laptops can share. ``Things`` reads what an id means from the client's
latest snapshot: a computer is one thing under its Intune id and its Entra ID record, an inbox rule belongs to its
mailbox's owner, and a domain's records to the domain. Settings for the whole client stay together.

Two checks are about one thing and caused by another: a team whose only owner is blocked, and a person whose manager
is. Those go with the person who caused them, so what someone left behind shows as one job.

This only puts findings together. It never adds, drops or counts one twice, so every total stays as it was: how many
things they're about is a second figure with a name of its own (``about``). Whoever asks passes only the findings the
reader may see. What's said beside a name comes from other reports, so ``opens`` decides whether it's said, and leaves
it all out unless the caller passes the reader's own.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property

from .. import devices
from ..checks import SEVERITY_RANK
from ..checks.antivirus import OFF_ON_MOST
from ..cloud_pcs import cloud_pcs
from ..snapshot import TenantSnapshot
from ..text import plural
from . import matters
from .data_reports import user_path
from .group_page import group_path

Opens = Callable[[str], bool]

PERSON, DEVICE, GROUP, SITE, DOMAIN, ITEM, CLIENT = "person", "device", "group", "site", "domain", "item", "client"
WHOLE_CLIENT = "Settings for the whole client"
# The ids of findings about a setting, not about one thing.
SETTINGS = frozenset(
    {
        "Tenant",
        "tenant",
        "Organisation",
        "SharePoint and OneDrive",
        "Directory sync",
        "Password hash sync",
        OFF_ON_MOST,
    }
)
SETTING_PREFIXES = ("access-review-",)
# Checks whose finding is about a thing on another: the site a guest has Full Control of. Its row says which.
NAMES_ANOTHER = frozenset({"site_guest_full_control"})


def nobody(key: str) -> bool:
    """``opens`` for text no one reader is known for: nothing from another report is said."""
    return False


@dataclass(frozen=True)
class Thing:
    kind: str
    id: str


@dataclass
class Together:
    """One thing and the findings about it, worst first."""

    thing: Thing
    label: str  # what it's called
    value: str  # what a download calls it, where addresses tell people apart
    side: str = ""  # who somebody is, or whose a device is
    owner: str = ""  # whose a device is
    noun: str = "item"  # "account", "computer", "team", for "Also on this computer"
    rows: list = field(default_factory=list)  # rows of the findings table

    @property
    def severity(self) -> str:
        return min((r["severity"] for r in self.rows), key=lambda s: SEVERITY_RANK.get(s, 9), default="info")

    @property
    def one_job(self) -> bool:
        """Whether several findings are about one thing, so one ticket covers them."""
        return len(self.rows) > 1 and self.thing.kind != CLIENT

    @property
    def anchor(self) -> str:
        return f"about-{min(r['id'] for r in self.rows)}"


class Things:
    """What each finding of a client is about."""

    def __init__(self, snap: TenantSnapshot, now: datetime, opens: Opens = nobody):
        self.snap, self.now, self.opens = snap, now, opens
        self.users = {u["_id"]: u for u in snap.objects("users", "user") or [] if isinstance(u.get("_id"), str)}
        self.groups = {g["_id"]: g for g in snap.objects("groups", "group") or [] if isinstance(g.get("_id"), str)}
        self.sites = {
            s["_id"]: s
            for source, kind in (
                ("sharepoint_storage", "site_storage"),
                ("site_permissions", "site"),
                ("site_access", "site"),
            )
            for s in snap.objects(source, kind) or []
            if isinstance(s.get("_id"), str)
        }
        self.pages = devices.pages(snap).by_id
        self.devices: dict[str, dict] = {}  # by its page: Intune's record of it before Entra ID's
        for source in ("entra_device", "managed_device"):
            for d in devices.objects(snap, source) or []:
                if page := self.pages.get(str(d.get("_id") or "").lower()):
                    self.devices[page] = d
        self._by_address = {
            str(u.get("userPrincipalName") or "").lower(): uid
            for uid, u in self.users.items()
            if u.get("userPrincipalName")
        }
        self._managers = {
            p["_id"]: p["manager"].get("id")
            for p in snap.objects("user_details", "person") or []
            if isinstance(p.get("_id"), str) and isinstance(p.get("manager"), dict)
        }
        self._marks: dict[str, str] | None = None

    @property
    def marks(self) -> dict[str, str]:
        """Who somebody is ("Has left", "Global Administrator"), as far as the reader may know."""
        if self._marks is None:
            try:
                self._marks = matters.of(self.snap, self.now, self.opens).marks
            except Exception:  # odd stored data costs the names what's said beside them, not the page
                logging.getLogger(__name__).exception("Couldn't tell who matters most at this client")
                self._marks = {}
        return self._marks

    @cached_property
    def answered_for(self) -> set[str]:
        """Whose account something else depends on: people with someone reporting to them, anyone who owns a group or
        a site (a site wants two, so the last but one counts too), and whoever has a Cloud PC."""
        owners = {o.get("id") for g in self.groups.values() for o in g.get("owners") or [] if isinstance(o, dict)}
        addresses = {pc.user for pc in cloud_pcs(self.snap)} | {
            o.get("upn")
            for site in self.snap.objects("site_access", "site") or []
            for o in site.get("owners") or []
            if isinstance(o, dict)
        }
        known = {self._by_address.get(str(a or "").lower()) for a in addresses}
        return {i for i in owners | known | set(self._managers.values()) if isinstance(i, str)}

    # -- What a finding is about --------------------------------------------------------------------------

    def of(self, row) -> Thing:
        return self._cause(row) or self.itself(row)

    def itself(self, row) -> Thing:
        """What the finding is about, whatever caused it."""
        rule, key = row["rule_key"], str(row["object_id"] or row["subject"])
        if key in SETTINGS or key.startswith(SETTING_PREFIXES):
            return Thing(CLIENT, "")
        if key.startswith("mailbox:"):
            key = key.partition(":")[2]
        elif key.startswith("rule:"):  # an inbox rule's id is its mailbox's, then its own
            key = key.split(":")[1]
        elif rule == "domain_federation_changed":
            return Thing(DOMAIN, key.lower())
        elif key.startswith(f"{row['subject']}:"):
            return Thing(DOMAIN, str(row["subject"]).lower())
        elif rule in NAMES_ANOTHER:
            key = key.partition("|")[0]
        elif rule == "onedrive_quota":
            key = self._owner_of_drive(key) or key
        if key in self.users:
            return Thing(PERSON, key)
        if page := self.pages.get(key.lower()):
            return Thing(DEVICE, page)
        if key in self.groups:
            return Thing(GROUP, key)
        if key in self.sites:
            return Thing(SITE, key)
        return Thing(ITEM, key)

    def _owner_of_drive(self, key: str) -> str | None:
        for r in self.snap.objects("sharepoint_usage", "onedrive") or []:
            if r.get("_id") == key:
                return self._by_address.get(str(r.get("ownerPrincipalName") or "").lower())
        return None

    def _cause(self, row) -> Thing | None:
        """The blocked account behind a finding on something else, when it's the only one."""
        who = None
        if row["rule_key"] == "ownerless_groups":
            owners = (self.groups.get(row["object_id"]) or {}).get("owners") or []
            if len(owners) == 1 and owners[0].get("type") == "user":
                who = owners[0].get("id")
        elif row["rule_key"] == "blocked_manager":
            who = self._managers.get(row["object_id"])
        account = self.users.get(who) if isinstance(who, str) else None
        return Thing(PERSON, who) if account and account.get("accountEnabled") is False else None

    def names_another(self, row) -> bool:
        """Whether the row has to say what it's on, since the heading it's under names something else."""
        return row["rule_key"] in NAMES_ANOTHER or self.of(row) != self.itself(row)

    def href(self, thing: Thing) -> str | None:
        """The page of what it's about, when it has one."""
        tid = self.snap.tenant["id"]
        if thing.kind == PERSON:
            return user_path(tid, thing.id)
        if thing.kind == DEVICE:
            return devices.page_path(tid, thing.id)
        if thing.kind == GROUP:
            return group_path(tid, thing.id)
        return None

    # -- What it's called ---------------------------------------------------------------------------------

    def together(self, thing: Thing, rows: list) -> Together:
        first = str(rows[0]["subject"])
        if thing.kind == CLIENT:
            return Together(thing, WHOLE_CLIENT, "Whole client", noun="client", rows=rows)
        if thing.kind == PERSON:
            user = self.users[thing.id]
            name = user.get("displayName") or user.get("userPrincipalName") or first
            address = user.get("userPrincipalName") or name
            if not self.opens("all-users"):  # only what its findings say: its address, or the name of who caused them
                name = address = address if any(self.itself(r) == thing for r in rows) else name
            side = [address if address != name else "", self.marks.get(thing.id, "")]
            return Together(thing, name, address, " · ".join(s for s in side if s), noun="account", rows=rows)
        if thing.kind == DEVICE:
            d = self.devices.get(thing.id) or {}
            name = d.get("deviceName") or d.get("displayName") or first
            owner = (d.get("userDisplayName") or d.get("userPrincipalName") or "") if self.opens("devices") else ""
            noun = "computer" if devices.is_computer(d) else "device"
            return Together(thing, name, name, owner, owner, noun, rows)
        if thing.kind == GROUP:
            g = self.groups[thing.id]
            name = g.get("displayName") or first
            noun, side = ("team", "Team") if g.get("isTeam") else ("group", "Group")
            return Together(thing, name, name, side, noun=noun, rows=rows)
        if thing.kind == SITE:
            s = self.sites[thing.id]
            name = s.get("name") or s.get("displayName") or s.get("url") or first
            return Together(thing, name, name, "SharePoint site", noun="site", rows=rows)
        if thing.kind == DOMAIN:
            return Together(thing, first, first, noun="domain", rows=rows)
        return Together(thing, first, first, rows=rows)

    def group(self, rows: Iterable) -> list[Together]:
        """These findings by what they're about: the worst first, then what has most of them. Within a severity the
        whole client's settings come last, since they aren't one job."""
        found: dict[Thing, list] = {}
        for row in rows:
            found.setdefault(self.of(row), []).append(row)
        groups = [
            self.together(thing, sorted(these, key=lambda r: SEVERITY_RANK.get(r["severity"], 9)))
            for thing, these in found.items()
        ]
        return sorted(
            groups,
            key=lambda g: (
                SEVERITY_RANK.get(g.severity, 9),
                g.thing.kind == CLIENT,
                -len(g.rows),
                g.label.lower(),
                g.thing.id,
            ),
        )


def about(groups: list[Together]) -> str:
    """How many things the findings are about: "about 101 people, devices and items, and 14 settings for the whole
    client"."""
    things = [g for g in groups if g.thing.kind != CLIENT]
    settings = sum(len(g.rows) for g in groups if g.thing.kind == CLIENT)
    if len(things) == 1:
        said = {PERSON: "1 person", DEVICE: "1 device"}.get(things[0].thing.kind, "1 item")
    else:
        said = f"{len(things):,} people, devices and items" if things else ""
    whole = f"{plural(settings, 'setting')} for the whole client" if settings else ""
    return f"about {', and '.join(p for p in (said, whole) if p)}" if said or whole else ""
