"""Rows for the report library's reports on the work apps people use on phones, and who reads work mail on one without a
protected app.

For our own team only, and only for a client who has been told (``extra_data``). Work apps alone, which Intune knows of
because a policy looks after them. No row has a phone's name: most are people's own. Nothing here calls Microsoft.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from ... import devices, extra_data
from ... import phone_work_apps as pw
from ...intune_apps import PHONE_APPS, phone_app
from ...snapshot import TenantSnapshot
from ...values import as_count, as_text
from ..data_reports import DataReport, Section, people_index
from ..mobile_devices import ACTIVE_DAYS
from ..mobile_devices import APPS as MAIL_APPS
from ..mobile_devices import platform as mail_platform
from ..registry import source
from .devices_tables import ACCESS, BLOCKED, ENABLED, GONE, NOT_KNOWN, _yes

USES, PEOPLE, UNPROTECTED = "Work apps in use", "People and their phones", "Work mail on phones"
PLATFORMS = {"iOS": "iPhone or iPad", "Android": "Android", "Windows": "Windows"}
COMPANY, PERSONAL, NOT_IN = "Yes, the company's", "Yes, their own", "No"
MAILBOX = "reports.email"
OUTLOOK = PHONE_APPS["Outlook"][0]


class Records:
    """The protected work apps, each beside the account it's for and the device it's on, if Intune manages it."""

    def __init__(self, snap: TenantSnapshot):
        users = snap.objects("users", "user")
        self.users = None if users is None else {u["_id"]: u for u in users}
        self.managed = {d["_id"]: d for d in snap.objects("devices", "managed_device") or []}
        self.rows = [r for r in snap.objects(pw.COLLECTOR, pw.RECORDS) or [] if r.get("app")]

    def person(self, ident) -> str:
        user = (self.users or {}).get(ident) or {}
        return user.get("userPrincipalName") or user.get("displayName") or f"Unknown account ({ident or 'no ID'})"

    def account(self, ident) -> str:
        if self.users is None:
            return NOT_KNOWN
        if (user := self.users.get(ident)) is None:
            return GONE
        return BLOCKED if user.get("accountEnabled") is False else ENABLED

    def in_intune(self, row: dict) -> str:
        if (device := self.managed.get(row.get("device"))) is None:
            return NOT_IN
        return COMPANY if devices.is_company(device) else PERSONAL if devices.is_personal(device) else "Yes"


def why_not(snap: TenantSnapshot, out: DataReport) -> bool:
    """Whether there's nothing to show, with the reason put in ``out``."""
    if why := extra_data.why_not(snap, pw.EXTRA, pw.COLLECTOR):
        out.unavailable = why
        return True
    status = (snap.objects(pw.COLLECTOR, pw.STATUS) or [None])[0]
    if not isinstance(status, dict):
        out.unavailable = "Work apps on phones haven't been collected yet. They come with the next collection."
        return True
    state = status.get("state")
    if state != pw.READ:
        out.unavailable = {
            pw.WAITING: "Waiting for the client to approve DeviceManagementApps.Read.All, which this is read with.",
            pw.UNAVAILABLE: "This client doesn't have Intune, which is where work apps on phones come from.",
        }.get(state, "Work apps on phones couldn't be read; see the collection's log on the client page.")
        return True
    if status.get("truncated"):
        out.notes.append("There were more records than could be read, so some may be missing.")
    return False


def _uses(r: Records) -> Section:
    table = Section(
        USES,
        ["Person", "App", "Phone", "System", "Last checked in", "In Intune", "Account", "Its own protection"]
        + ["App version", "First used"],
        intro="Each work app on each phone, from the policy that protects it. An app that's been taken off a phone "
        "stays here until Intune drops it.",
        empty="Nobody uses a protected work app on a phone.",
        optional=("App version", "First used"),
        about=("Person", "App", "Phone"),
        drifts=("Last checked in",),
        meanings={
            "In Intune": {NOT_IN: "Intune doesn't manage this phone, or hasn't said that it does."},
            "Its own protection": {"Taken off": "The phone is jailbroken or rooted, so apps on it can't be trusted."},
        },
        unread=("Account",) if r.users is None else (),
    )
    for row in sorted(r.rows, key=lambda x: (r.person(x.get("user")).lower(), as_count(x.get("phone")))):
        account, flags = r.account(row.get("user")), row.get("flags")
        broken = NOT_KNOWN if flags is None else "Taken off" if pw.FLAGGED in flags else "In place"
        platform = as_text(row.get("platform"))
        table.add(
            [
                r.person(row.get("user")),
                phone_app(as_text(row["app"]), platform),
                as_text(row.get("type")) or PLATFORMS.get(platform, NOT_KNOWN),
                f"{platform} {as_text(row.get('system'))}".strip() or NOT_KNOWN,
                devices.iso_day(row.get("last")),
                r.in_intune(row),
                account,
                broken,
                as_text(row.get("version")),
                devices.iso_day(row.get("since")),
            ],
            "high" if broken == "Taken off" else "medium" if account in (BLOCKED, GONE) else None,
            key=row["_id"],
            person=row.get("user"),
        )
    table.worst_first()
    return table


def _people(r: Records) -> Section:
    table = Section(
        PEOPLE,
        ["Person", "Phones", "Not in Intune", "Work apps", "Account", "Last checked in"],
        intro="Everybody with a protected work app, and how many phones they have one on.",
        empty="Nobody uses a protected work app on a phone.",
        about=("Person",),
        drifts=("Last checked in",),
        unread=("Account",) if r.users is None else (),
    )
    held: dict[str, list[dict]] = defaultdict(list)
    for row in r.rows:
        held[as_text(row.get("user"))].append(row)
    for ident, rows in sorted(held.items(), key=lambda h: r.person(h[0]).lower()):
        table.add(
            [
                r.person(ident),
                len({x.get("phone") for x in rows}),
                len({x.get("phone") for x in rows if r.in_intune(x) == NOT_IN}),
                sorted({phone_app(as_text(x["app"]), as_text(x.get("platform"))) for x in rows}, key=str.lower),
                r.account(ident),
                max((devices.iso_day(x.get("last")) for x in rows), default=""),
            ],
            "medium" if r.account(ident) in (BLOCKED, GONE) else None,
            key=ident,
            person=ident,
        )
    return table


@source(
    "phone-work-apps",
    "Work apps on phones",
    "Who uses which protected work app, on what sort of phone, and when it last checked in.",
    (pw.COLLECTOR, "users", "devices"),
    needs=(ACCESS,),
    staff_only=True,
    across=False,
    dated=False,  # only the latest reading is kept
    kept=False,
)
def phone_work_apps(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why_not(snap, out):
        return
    r = Records(snap)
    out.sections = [_uses(r), _people(r)]


@source(
    "phone-work-mail",
    "Work mail on phones",
    "Who reads work mail on a phone, and whether an app protection policy looks after it.",
    (pw.COLLECTOR, "mobile_devices", "users", "devices"),
    needs=(ACCESS, MAILBOX),
    staff_only=True,
    across=False,
    dated=False,
    kept=False,
)
def phone_work_mail(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why_not(snap, out):
        return
    found = snap.objects("mobile_devices", "mobile_device")
    if found is None:
        out.unavailable = "Mobile devices haven't been collected yet. Refresh Mobile devices on the client page."
        return
    r, read, people = Records(snap), snap.read_at("mobile_devices", now), people_index(snap)
    protected: dict[str, set[str]] = defaultdict(set)  # whose Outlook a policy looks after, by what the phone runs
    for row in r.rows:
        if as_text(row["app"]).lower() == OUTLOOK:
            protected[as_text(row.get("user"))].add(as_text(row.get("platform")))
    table = Section(
        UNPROTECTED,
        ["Person", "Phones run", "Mail app", "Outlook protected", "In Intune", "Last synced", "Account"],
        intro=f"Phones and tablets that fetched mail in the last {ACTIVE_DAYS} days. A policy can only protect the "
        "Outlook app, never the mail app that came with the phone. In Intune means that a phone of that kind of theirs "
        "is.",
        empty=f"No phone fetched work mail in the last {ACTIVE_DAYS} days.",
        about=("Person", "Phones run", "Mail app"),
        drifts=("Last synced",),
        unread=("Account",) if r.users is None else (),
        meanings={"In Intune": {"Yes": "A phone of that kind of theirs is in Intune. It may not be this one."}},
    )
    enrolled = {(d.get("userId"), mail_platform(d.get("operatingSystem"))) for d in r.managed.values()}
    enrolled |= {
        (people.get(as_text(d.get("userPrincipalName")).lower()), mail_platform(d.get("operatingSystem")))
        for d in r.managed.values()
    }
    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for d in found:
        last, runs = devices.parse_ts(d.get("LastSuccessSync")), mail_platform(d.get("DeviceOS"))
        if last is None or (read - last).days >= ACTIVE_DAYS or runs not in ("iOS", "Android") or d.get("mailboxGone"):
            continue
        app = MAIL_APPS.get(as_text(d.get("ClientType")), NOT_KNOWN)
        groups[as_text(d.get("mailboxId")), runs, app].append(d)
    for (ident, runs, app), phones in sorted(groups.items(), key=lambda g: (r.person(g[0][0]).lower(), g[0][1:])):
        covered = app == MAIL_APPS["Outlook"] and runs in protected[ident]
        managed = (ident, runs) in enrolled or all(d.get("IsManaged") is True for d in phones)
        table.add(
            [
                r.person(ident),
                PLATFORMS[runs],
                app,
                _yes(covered),
                _yes(managed),
                max(devices.iso_day(d.get("LastSuccessSync")) for d in phones),
                r.account(ident),
            ],
            "medium" if not covered and not managed else None,
            key=f"{ident}|{runs}|{app}",
            person=ident,
        )
    out.sections = [table]
