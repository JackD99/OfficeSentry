"""What Office Sentry already knows about something a client would be asked.

A request in the monthly review (``asks.py``) can name a function here. It looks in the client's other reports and gives
an ``Answer``: nothing needs asking, a yes or a no, or a shorter question. It gives None where it can't tell, and the
request keeps its ordinary words. A blank is never taken as "never".

Every fact is asked for under the key of the report it comes from (``Known.opens``), and only the reports picked for the
client count, whoever is reading, so that every copy says the same and a client never learns that another report
exists. An answer names apps and never people, and says how far back it looked.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .. import coverage, devices, emergency, events
from ..checks.apps import app_risks
from ..snapshot import TenantSnapshot
from ..text import listed, plural, verb
from .unused_apps import UNUSED_DAYS, _last

log = logging.getLogger(__name__)

HISTORY_DAYS = 90  # how far back admin changes are looked for
MIN_HISTORY_DAYS = 30  # with less of the audit log than this, not seeing a change says nothing
MOST_APPS = 5  # a request names every app it's about, or none
NAME_MAX = 60


@dataclass(frozen=True)
class Answer:
    """A request put another way because of what other reports say. An empty part keeps its ordinary words."""

    title: str = ""
    found: str = ""
    matters: str = ""
    request: str = ""
    nothing: str = ""  # nothing needs asking, and this says why
    on_purpose: bool = False  # with ``nothing``: it isn't a problem either
    yes_no: bool = False  # the request is answered with a yes or a no
    marked: tuple[str, tuple[str, ...]] | None = None  # which of the check's findings the request is about, and why


@dataclass
class Known:
    """What an answer may be worked out from: a client's data, and the reports that count."""

    snap: TenantSnapshot
    now: datetime
    opens: Callable[[str], bool]
    said: dict = field(default_factory=dict)  # answers already worked out, by check

    def only(self, opens: Callable[[str], bool]) -> Known:
        """The same for a reader who may not open every report picked for the client."""
        mine = self.opens
        return Known(self.snap, self.now, lambda key: mine(key) and opens(key))

    def about(self, result, ask: Callable[[Known, object], Answer | None] | None) -> Answer | None:
        if ask is None or result.unconfirmed:  # its findings are from an earlier read, so today's facts don't fit
            return None
        if result.key not in self.said:
            try:
                self.said[result.key] = ask(self, result)
            except Exception:  # the ordinary words do, and a review never fails for want of better ones
                log.exception("Couldn't work out what is known about %s", result.key)
                self.said[result.key] = None
        return self.said[result.key]


def _day(when: datetime, now: datetime) -> str:
    return f"{when.day} {when:%B}" if when.year == now.year else f"{when.day} {when:%B %Y}"


# -- Administrators without MFA ----------------------------------------------------------------------------


def uncovered_admins(known: Known, result) -> Answer | None:
    """The emergency account is left out of the rules on purpose, once an engineer has said which one it is."""
    if not known.opens("admins"):
        return None
    # One that a policy covers and that got in without MFA isn't there on purpose.
    settled = emergency.settled(known.snap.conn, known.snap, [f for f in result.findings if not f.seen])
    if not settled:
        return None
    if any(f.seen for f in result.findings):
        left = [f for f in result.findings if f.seen or f.object_id not in settled]
        return Answer(found=f"{result.summary_of(left)}.")
    rest = len(result.findings) - len(settled)
    n = len(settled)
    if rest:
        glass = verb(n, "account", "accounts")
        return Answer(
            found=f"{plural(rest, 'admin')} not covered by MFA, besides your emergency {glass}.",
            request=f"Let us know you're happy for us to cover {verb(rest, 'this one', 'them')}.",
            yes_no=True,
        )
    steps = ""
    if all(settled.values()):
        steps = verb(n, ", and it has a second step of its own", ", and each has a second step of its own")
    who = "One administrator is" if n == 1 else f"{n} administrators are"
    theirs = "It's your emergency account" if n == 1 else "They're your emergency accounts"
    purpose = f"{theirs}, for when nobody else can get in{steps}."
    return Answer(
        nothing=f"{who} left out of the second sign-in step on purpose. {purpose}",
        on_purpose=True,
    )


# -- Apps ----------------------------------------------------------------------------------------------------

# What each kind of permission lets an app do, in words: the first that fits, for mail and for files.
_MAIL = (
    (
        "read and change your mail",
        {
            "Mail.ReadWrite",
            "Mail.ReadWrite.Shared",
            "full_access_as_app",
            "full_access_as_user",
            "Exchange.ManageAsApp",
            "EWS.AccessAsUser.All",
        },
    ),
    ("read your mail", {"Mail.Read", "Mail.Read.Shared"}),
    ("send mail as your people", {"Mail.Send"}),
    ("change your mailbox settings", {"MailboxSettings.ReadWrite"}),
)
_FILES = (
    ("read and change your files", {"Files.ReadWrite.All", "Sites.ReadWrite.All", "Sites.FullControl.All"}),
    ("read your files", {"Files.Read.All", "Sites.Read.All"}),
)
_PLAIN_NAME = re.compile(r"[^\W_][\w .,'’&()+-]*")
# What a mail app can make a link or a phone number of ("example.com", "0800 123 4567"), and a second sentence.
_NOT_A_NAME = re.compile(r"\.\s*[^\W\d_]|\d(?:[ ().+-]*\d){6}")


def _reach(risky: list[str]) -> str:
    held = set(risky)
    parts = [next((words for words, any_of in kind if held & any_of), "") for kind in (_MAIL, _FILES)]
    if held - set().union(*(any_of for kind in (_MAIL, _FILES) for _, any_of in kind)):
        parts.append("change your accounts and settings")
    return " and ".join(p for p in parts if p)


def _app_name(name: object) -> str:
    """An app's name as a request can say it, or "" for one that isn't plainly a name: whoever made the app chose it,
    and a request goes out in an email from the client's IT provider."""
    text = " ".join(str(name).split())
    return text if len(text) <= NAME_MAX and _PLAIN_NAME.fullmatch(text) and not _NOT_A_NAME.search(text) else ""


def _last_used(snap: TenantSnapshot) -> dict[str, datetime | None] | None:
    """When each app last signed in, by service principal, as Unused apps has it. None when that wasn't read."""
    status = (snap.objects("app_sign_ins", "app_sign_in_status") or [{}])[0]
    if not status.get("available"):
        return None
    seen = {str(a["_id"]).lower(): a for a in snap.objects("app_sign_ins", "app_activity") or []}
    return {
        sp["_id"]: _last(seen.get(str(sp.get("appId") or "").lower()) or {})
        for sp in snap.objects("app_consents", "service_principal") or []
    }


def risky_apps(known: Known, result) -> Answer | None:
    """Which of the apps are still used, from when each last signed in."""
    if not known.opens("unused-apps"):
        return None
    found = {f.object_id for f in result.findings}
    apps = [a for a in app_risks(known.snap) or [] if a["id"] in found]
    used = _last_used(known.snap)
    if used is None or len(apps) != len(found) or len(apps) > MOST_APPS or any(a["disabled"] for a in apps):
        return None
    dates = [(_app_name(a["name"]), used.get(a["id"]), _reach(a["risky"])) for a in apps]
    if not all(name and last and reach for name, last, reach in dates):
        return None
    before = known.snap.read_at("app_sign_ins", known.now) - timedelta(days=UNUSED_DAYS)
    unused = [d for d in dates if d[1] < before]
    if len(dates) == 1:
        [(name, last, reach)] = dates
        stays = "It stays connected until someone removes it."
        if unused:
            return Answer(
                f"Remove an app that can still {reach}",
                f"{name} can {reach}, and hasn't been used since {_day(last, known.now)}.",
                stays,
                "Let us know you're happy for us to remove it.",
                yes_no=True,
            )
        return Answer(
            "Decide whether an outside app should keep access to your data",
            f"{name} can {reach}, and was last used on {_day(last, known.now)}.",
            stays,
            "Tell us whether it should keep this access.",
        )
    each = listed([f"{name} (last used {_day(last, known.now)})" for name, last, _ in dates], MOST_APPS)
    if len(unused) == len(dates):
        return Answer(
            f"Remove {len(dates)} apps that haven't been used for {UNUSED_DAYS} days",
            f"These can still reach your data: {each}.",
            "They stay connected until someone removes them.",
            "Let us know you're happy for us to remove them.",
            yes_no=True,
        )
    return Answer(found=f"These can reach your data: {each}.", request="Tell us which of them should keep this access.")


# -- Devices -------------------------------------------------------------------------------------------------


def failing_devices(known: Known, result) -> Answer | None:
    """Which of the devices may be gone, from when each last checked in."""
    if not known.opens("devices"):
        return None
    held = {d["_id"]: d for d in devices.objects(known.snap, "managed_device") or []}
    read = known.snap.read_at("devices", known.now)
    days = [(f, devices.days_since(held.get(f.object_id, {}).get("lastSyncDateTime"), read)) for f in result.findings]
    if not days or any(n is None for _, n in days):
        return None
    limit = devices.NO_SYNC_DAYS
    quiet = tuple(f.subject for f, n in days if n > limit)
    if not quiet:
        if len(days) == 1:
            start = "The device that doesn't meet your security rules"
        else:
            start = f"{'Both' if len(days) == 2 else f'All {len(days)}'} devices that don't meet your security rules"
        return Answer(
            nothing=f"{start} checked in during the last {limit} days, so we don't need to ask whether "
            f"{verb(len(days), 'it is', 'they are')} still in use."
        )
    if len(quiet) == len(days):
        them = verb(len(quiet), "It hasn't", "None of them has")
        ask = "Tell us whether it has been replaced or lost." if len(quiet) == 1 else ""
    else:
        them = f"{len(quiet)} of them {verb(len(quiet), 'has', 'have')}n't"
        ask = "Tell us whether that one has been replaced or lost." if len(quiet) == 1 else ""
    return Answer(
        found=f"{result.summary.rstrip('.')}. {them} checked in for more than {limit} days.",
        request=ask or f"Tell us which of those {len(quiet)} have been replaced or lost.",
        marked=(f"No check-in for more than {limit} days", quiet),
    )


# -- Full control --------------------------------------------------------------------------------------------


def _changed_something(known: Known, admins: dict[str, str], start: datetime) -> set[str]:
    """Which of these admins (id -> sign-in name) the audit log shows changing something for somebody else since
    ``start``. Joining a laptop or changing their own password takes no admin rights."""
    seen: set[str] = set()
    logged = events.audits_between(
        known.snap.conn,
        known.snap.tenant["id"],
        start,
        known.now,
        keep=lambda category, activity: category.lower() != "device",
        people=admins.values(),
    )
    for e in logged:
        by = (e.get("initiatedBy") or {}).get("user") or {}
        who = by.get("id")
        if who not in admins or who in seen or str(e.get("result") or "success").lower() != "success":
            continue
        targets = [t.get("id") for t in e.get("targetResources") or [] if isinstance(t, dict)]
        if any(t != who for t in targets):
            seen.add(who)
    return seen


def full_control(known: Known, result) -> Answer | None:
    """Which Global Administrators have changed anything lately, from the directory's audit log."""
    if not known.opens("admin-activity"):
        return None
    admins = {f.object_id: f.subject for f in result.findings if f.object_id}
    if len(admins) < 2 or len(admins) != len(result.findings):
        return None  # too few of them: the finding is about the organisation
    read = events.coverage(known.snap.conn, known.snap.tenant["id"], "audits")
    if read.detailed_from is None:
        return None
    asked = known.now - timedelta(days=HISTORY_DAYS)
    start = max(int(asked.timestamp()), read.detailed_from)
    # The last day or so is always still to come. Anything else unread could hold the change that isn't seen.
    if read.missing(start, int((known.now - timedelta(days=2)).timestamp())):
        return None
    days = int(known.now.timestamp() - start) // 86400
    if days < MIN_HISTORY_DAYS:
        return None
    kept = set()  # the confirmed emergency accounts, which are meant to sit unused
    if known.opens("admins") and (said := emergency.confirmed(known.snap.conn, known.snap.tenant["id"])):
        kept = coverage.break_glass(known.snap, {uid: name for uid, name in admins.items() if uid in said})
    active = _changed_something(known, admins, datetime.fromtimestamp(start, known.now.tzinfo)) - kept
    quiet = {uid: name for uid, name in admins.items() if uid not in active and uid not in kept}
    if not quiet or not active:
        return None
    glass = f" {verb(len(kept), 'One is your emergency account', f'{len(kept)} are your emergency accounts')}."
    others = f"which of the other {len(quiet)} still need" if len(quiet) > 1 else "whether the other one still needs"
    return Answer(
        found=f"{result.summary.rstrip('.')}. {len(active)} of them made a change in the last {days} days that we can "
        f"see. We can't see work done in Exchange or Teams.{glass if kept else ''}",
        request=f"Tell us {others} full control.",
        marked=(f"No change seen in the last {days} days", tuple(quiet.values())),
    )
