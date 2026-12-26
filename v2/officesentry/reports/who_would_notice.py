"""Who would notice if a setting left open were turned off: the line under Fix on a finding's sheet, and in its ticket.

The fix for these is one switch. What stops people is not knowing who it would break, and the client's own data often
says. Each answer comes from one report, so somebody who can't open that report doesn't get the line. The rules:

* It says what was read and up to when, never that turning a setting off is safe.
* "Nobody" is only said when all of it was read. What wasn't read, or needs a licence the client hasn't got, gives no
  line, and a part that was read gives "at least".
* What Microsoft does with what's already there differs by setting, so each says so, from Microsoft's own page.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime

from .. import devices
from ..checks.apps import app_risks
from ..collectors.sharepoint import anyone_can_edit
from ..formatting import day
from ..item_access import shared_items
from ..snapshot import TenantSnapshot
from ..text import counted, listed, verb
from .data_reports import REPORTS, Opens

SMTP = "Authenticated SMTP"


@dataclass(frozen=True)
class Notice:
    text: str
    report: str  # the title of the report it comes from
    href: str


@dataclass(frozen=True)
class Source:
    snap: TenantSnapshot
    now: datetime
    collector: str

    @property
    def whole(self) -> bool:
        """Whether its last collection read everything, so nothing found means there's nothing."""
        run = self.snap.runs.get(self.collector)
        return bool(run and run["status"] == "succeeded" and not run["truncated"])

    @property
    def read(self) -> str:
        return day(self.snap.read_at(self.collector, self.now).isoformat())

    def count(self, n: int, noun: str, many: str | None = None) -> str:
        """ "3 accounts", or "at least 3 accounts" when only part was read."""
        return ("" if self.whole else "at least ") + counted(n, noun, many)

    def state(self, kind: str) -> dict:
        """The one record that says whether the rest could be read; {} when it was never collected."""
        rows = self.snap.objects(self.collector, kind)
        return rows[0] if rows and isinstance(rows[0], dict) else {}


def signed_in(source: Source, wanted: Callable[[str], bool]) -> dict[str, set[str]] | None:
    """Who got in with an old protocol, with the ones they used. None when the sign-in log couldn't be read."""
    if source.state("legacy_signin_status").get("available") is not True:
        return None
    found: dict[str, set[str]] = {}
    for s in source.snap.objects(source.collector, "legacy_signin") or []:
        client, user = str(s.get("client") or ""), s.get("user")
        if s.get("succeeded") and isinstance(user, str) and wanted(client):
            found.setdefault(user, set()).add(client)
    return found


def _names(found: Iterable[str]) -> str:
    return listed(sorted(found, key=str.lower))


def _smtp_auth(source: Source) -> str:
    # Microsoft: a mailbox's own setting takes precedence over the organisation's.
    # https://learn.microsoft.com/exchange/clients-and-mobile-in-exchange-online/authenticated-client-smtp-submission
    found = signed_in(source, lambda client: client == SMTP)
    if found is None or not (found or source.whole):
        return ""
    said = (
        f"{source.count(len(found), 'account')} signed in with SMTP AUTH: {_names(found)}"
        if found
        else "no account signed in with SMTP AUTH"
    )
    return (
        f"In the 30 days to {source.read}, {said}. Something used less often than that wouldn't show here. A mailbox "
        "with SMTP AUTH switched on for itself keeps it when the organisation's setting is turned off."
    )


def _old_sign_ins(source: Source) -> str:
    found = signed_in(source, bool)
    if found is None or not (found or source.whole):
        return ""
    said = (
        f"{source.count(len(found), 'account')} signed in with an old protocol: "
        + _names(f"{user} ({listed(sorted(used))})" for user, used in found.items())
        if found
        else "no account signed in with an old protocol"
    )
    return (
        f"In the 30 days to {source.read}, {said}. Something used less often than that wouldn't show here. Blocking "
        "them stops whatever still uses one."
    )


def _anyone_links(source: Source) -> str:
    # Microsoft: turning Anyone links off stops sharing with whoever has one.
    # https://learn.microsoft.com/sharepoint/external-sharing-overview
    status = source.state("scan_status")
    shared = shared_items(source.snap, source.snap.read_at(source.collector, source.now)) or []
    items = [i for i in shared if i.get("exposure") == "anyone"]  # those that hadn't ended by then
    if status.get("available") is not True or not (items or (source.whole and not status.get("outdated"))):
        return ""
    if not items:
        if any(site.get("anyoneLinks") != 0 for site in source.snap.objects("sharepoint_usage", "site") or []):
            return ""  # Microsoft counts some that the scan didn't find, or doesn't say
        return f"On {source.read}, no file or folder had an Anyone link."
    edit = sum(anyone_can_edit(i) for i in items)
    return (
        f"On {source.read}, {source.count(len(items), 'file or folder', 'files and folders')} had an Anyone link"
        + (f", and {edit:,} of them could be edited with it" if edit else "")
        + ". Turning Anyone links off stops the ones people already have."
    )


def _own_consent(source: Source) -> str:
    # Microsoft: "Existing consent grants remain unchanged".
    # https://learn.microsoft.com/entra/identity/enterprise-apps/configure-user-consent
    risks = app_risks(source.snap)
    apps = [a["name"] for a in risks or [] if a["users"]]
    if risks is None or not (apps or source.whole):
        return ""
    n = len(apps)
    said = (
        f"{source.count(n, 'app')} from outside had access that people gave for themselves: {_names(apps)}. "
        f"{verb(n, 'It keeps', 'They keep')} that access"
        if apps
        else "no app from outside had access that people gave for themselves"
    )
    return f"On {source.read}, {said}. Once this is turned off, somebody who wants a new app has to ask."


def _personal_devices(source: Source) -> str:
    # Microsoft: edits "apply to new enrollments and don't affect devices that are already enrolled".
    # https://learn.microsoft.com/intune/device-enrollment/create-platform-restrictions
    if source.state("intune_status").get("available") is not True:
        return ""
    managed = devices.objects(source.snap, "managed_device")
    n = sum(d.get("managedDeviceOwnerType") == "personal" for d in managed or [])
    if managed is None or not (n or source.whole):
        return ""
    said = (
        f"{source.count(n, 'personal device')} {verb(n, 'was', 'were')} enrolled. "
        f"{verb(n, 'It stays', 'They stay')} enrolled"
        if n
        else "no personal device was enrolled"
    )
    return f"On {source.read}, {said}. Only new ones are refused."


# The check, the report its answer comes from, the data that report reads it from, and how it's told.
ANSWERS: dict[str, tuple[str, str, Callable[[Source], str]]] = {
    "smtp_auth": ("legacy-auth", "legacy_signins", _smtp_auth),
    "legacy_auth_blocked": ("legacy-auth", "legacy_signins", _old_sign_ins),
    "sharepoint_sharing": ("shared-files", "shared_files", _anyone_links),
    "user_consent": ("apps", "app_consents", _own_consent),
    "personal_enrolment": ("autopilot", "devices", _personal_devices),
}


def of(snap: TenantSnapshot, rule: str, now: datetime, opens: Opens) -> Notice | None:
    """What the client's data says about who a fix would reach, or None when it says nothing or the reader can't open
    the report it's from."""
    if rule not in ANSWERS:
        return None
    key, collector, told = ANSWERS[rule]
    if not opens(key) or not (text := told(Source(snap, now, collector))):
        return None
    return Notice(text, REPORTS[key][0], f"/tenants/{snap.tenant['id']}/data/{key}")
