"""What each report says about a client in one line, for the list on its Reports page: a sentence, one figure, and
whether somebody needs to act.

The sentence is the first of the report's own answer (``answers.py``), so the list and the page never disagree. A report
whose answer has nothing to say gets one here from its own figures (``SAYS``). Where neither can be said from what was
read, there isn't one, and the space stays empty.

The figure is one of the headline figures on the report's page, named in ``FIGURES``: the first of them that has
something wrong, or the last when none has. It keeps its value, so the list, the report and the comparison across
clients all give the same number. One that couldn't be read is never shown as 0.

**Who sees what.** A sentence can say what another report found ("who has left"). So a line made from everything is kept
with the reports it asked about, and only somebody who opens all of those gets it. Everybody else gets one made from the
report alone (``read``), which is only made where somebody needs it: it can mean building the report again, and the
largest take a while. A client's own people get no sentence, as on
the report's own page, which is for the caller to see to.

A client's lines are one row in ``summary_cache``. The worker makes them with the client's other rows
(``precomputed.refresh``). A page that finds them out of date makes what it can in a moment and leaves the rest to the
worker.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from ..text import plural, verb
from . import answers, data_reports, precomputed
from .data_reports import DataReport

log = logging.getLogger(__name__)

KIND = "lines"  # the summary_cache kind
EVIDENCE = "evidence"  # the line of the Evidence page, which is a summary and not in data_reports.REPORTS
LONG = 80  # a longer sentence is cut where it can end sooner
SHORT = 25  # and never to less than this


@dataclass(frozen=True)
class Line:
    say: str = ""
    figure: str = ""
    unit: str = ""
    needs: bool = False  # somebody has to act: the report flags something high or critical


# -- The figure -----------------------------------------------------------------------------------------------------

# Report key: the headline figures its line may show, as (their label on the report, the words after the number). The
# words are "one|several" where they differ. A label ending in "*" matches one that carries a date.
FIGURES: dict[str, tuple[tuple[str, str], ...]] = {
    "access-reviews": (("Not acted on", "not acted on"), ("Access reviews", "review|reviews")),
    "admin-activity": (("Changes to review in 30 days", "to review"),),
    "admin-units": (("Empty units", "empty"), ("No scoped admin", "without an admin"), ("Units", "unit|units")),
    "admins": (("Admins without MFA", "without MFA"), ("Privileged accounts", "admin|admins")),
    "agents": (("Need a look", "to look at"), ("AI agents", "agent|agents")),
    "ai-tools": (("Not allowed yet", "not allowed yet"), ("AI tools that can reach data", "can reach data")),
    "all-users": (("Accounts", "account|accounts"),),
    "apps": (("Apps to review", "to review"), ("Third-party apps", "app|apps")),
    "auth-methods": (("Codes end *", "will lose text codes"), ("Phishing-resistant", "phishing-resistant")),
    "auto-replies": (("On for over 30 days", "on for over 30 days"), ("Replying now", "on now")),
    "autopilot": (("Failed or blocked", "failed to set up"), ("Never set up", "never set up"),
                  ("Autopilot computers", "computer|computers")),
    "azure-backup": (("Servers without a good backup", "without a good backup"), ("Servers", "server|servers")),
    "azure-overview": (("Services being retired", "being retired"), ("Could stop paying a year", "to save a year"),
                       ("Spent this month", "this month")),
    "azure-security": (("Dangerous ports open to anyone", "open to the internet"),
                       ("Access left behind", "access left behind"),
                       ("People who control Azure", "in control")),
    "ca-history": (("Policy changes", "change|changes"),),
    "ca-in-practice": (("People they'd stop", "would be stopped"),
                       ("Policies nobody would notice", "ready to switch on")),
    "ca-sessions": (("Policies that control sessions", "policy|policies"),),
    "cloud-pcs": (("Unused Cloud PCs", "unused"), ("Cloud PCs", "Cloud PC|Cloud PCs")),
    "conditional-access": (("Legacy sign-in allowed", "can sign in the old way"),
                           ("Policies on", "policy on|policies on")),
    "copilot": (("Unused Copilot licences", "unused"), ("People with Copilot", "have it")),
    "copilot-ready": (("Files shared with everyone", "file open to all|files open to all"),
                      ("Sites with no owner", "site with no owner|sites with no owner"),
                      ("Sites anyone here can open", "open site|open sites")),
    "data-protection": (("Places with nothing kept", "place keeps nothing|places keep nothing"),
                        ("Places protected", "place protected|places protected")),
    "deleted-items": (("Users deleted for good within 7 days", "user gone in 7 days|users gone in 7 days"),
                      ("Deleted users", "deleted user|deleted users")),
    "devices": (("Not compliant", "not compliant"), ("Not encrypted", "not encrypted"),
                ("Windows past support", "past support"), ("Managed devices", "device|devices")),
    "distribution-lists": (("Lists without an owner", "without an owner"), ("Empty lists", "empty"),
                           ("Distribution lists", "list|lists")),
    "domain-names": (("Need someone now", "to sort out now"), ("Run out in 90 days", "runs out soon|run out soon"),
                     ("Domain names", "domain|domains")),
    "domains": (("DMARC not enforced", "can be forged"), ("Domains checked", "domain|domains")),
    "email-threats": (("Blocked links possibly opened", "link opened|links opened"),
                      ("Phishing caught", "phishing caught")),
    "file-permissions": (("People outside with access", "from outside"),
                         ("Files and folders with their own permissions", "shared")),
    "files-and-mailboxes": (("Forwarding set", "forwarding set"), ("Files deleted", "file deleted|files deleted")),
    "group-membership": (("People in none", "in no group"),),
    "group-structure": (("Expiring soon", "expiring soon"), ("Empty groups", "empty"),
                        ("Paused dynamic rules", "paused")),
    "groups": (("Teams and groups without an owner", "without an owner"), ("Teams and groups", "group|groups")),
    "guests": (("Guests to review", "to review"), ("Guests", "guest|guests")),
    "hybrid": (("Synced accounts", "synced account|synced accounts"),),
    "inactive": (("Inactive members", "not signing in"), ("Inactive guests", "guest not used|guests not used"),
                 ("Inactive members", "not signing in")),
    "inbox-rules": (("Rules to check", "to check"), ("Inbox rules", "rule|rules")),
    "installed-apps": (("Remote access tools", "remote access tool|remote access tools"), ("Apps found", "app|apps")),
    "intune-admins": (("Intune admins without MFA", "without MFA"), ("Can manage devices", "admin|admins")),
    "intune-policies": (("Platforms without compliance", "platform not covered|platforms not covered"),
                        ("Compliance policies", "policy|policies")),
    "laptop-protection": (("Computers needing attention", "needs attention|need attention"),
                          ("Protected", "protected")),
    "laptop-replacement": (("Replace now", "to replace now"), ("Within 12 months", "within a year"),
                           ("Replace now", "to replace now")),
    "leavers": (("Leavers with something open", "not closed"), ("Leavers fully closed", "closed")),
    "legacy-auth": (("Signed in with an old protocol", "still doing it"), ("SMTP AUTH allowed", "allowed to")),
    "licence-changes": (("Change in licences bought", "bought in 30 days"),),
    "licence-features": (("Features covered", "covered"),),
    "licence-rightsizing": (("Saving / month", "to save a month"),),
    "licences": (("Waste per month", "wasted a month"),),
    "mail-apps": (("Unsupported Outlook", "on an old Outlook"), ("Mail app users", "person|people")),
    "mail-flow": (("Messages that failed", "failed"), ("Messages", "message|messages")),
    "mail-protection": (("Rules that skip spam filtering", "rule skips the filter|rules skip the filter"),
                        ("Rules sending mail outside", "rule sends mail out|rules send mail out"),
                        ("Allowed sender domains", "allowed domain|allowed domains")),
    "mailbox-auditing": (("On by default", "for every mailbox"),),
    "mailbox-holds": (("Leavers' mailboxes without a hold", "leaver without a hold|leavers without a hold"),
                      ("Mailboxes on litigation hold", "on hold")),
    "mailbox-permissions": (("Access to review", "to review"), ("People with access", "with access")),
    "mailbox-size": (("Over 90% of quota", "nearly full"), ("Total size", "in all")),
    "mailbox-trend": (("Full within 90 days", "full within 90 days"), ("Change in the last month", "in a month")),
    "mailboxes": (("Forwarding outside", "forwards outside|forward outside"),),
    "message-revisions": (("Revisions", "revision|revisions"),),
    "mfa": (("Required, not set up", "still to set it up"), ("Fully protected", "protected")),
    "microsoft-deadlines": (("Affect this client", "affects them|affect them"),),
    "mobile-devices": (("Leavers' devices", "leaver's device|leavers' devices"),
                       ("Waiting for approval", "waiting for approval"), ("Mobile devices", "device|devices")),
    "new-starters": (("With something left to do", "to finish"), ("New starters", "new starter|new starters")),
    "onedrive": (("Belong to people who've left", "from people who left"), ("OneDrives", "OneDrive|OneDrives")),
    "outside-organisations": (("To look at first", "to look at first"), ("Outside organisations", "company|companies")),
    "people-first": (("People to look at first", "person|people"),),
    "phishing-training": (("Keep falling for them", "keeps falling for it|keep falling for it"),
                          ("Fell for one", "fell for one")),
    "phone-calls": (("Calls made", "call|calls"),),
    "phone-numbers": (("Unused phone numbers", "unused"), ("Phone numbers", "number|numbers")),
    "pim-activations": (("Completed activations", "activation|activations"),),
    "quarantine": (("Waiting for release", "waiting for release"), ("All quarantined", "held back")),
    "risk-detections": (("Detections still open", "still open"), ("Detections", "detection|detections")),
    "risky-users": (("At risk", "at risk"),),
    "routes-to-admin": (("Could reach full control", "could get full control"),),
    "secure-score": (("Secure Score", "Secure Score"),),
    "security-alerts": (("Open alerts", "open alert|open alerts"),),
    "service-health": (("Open service incidents", "open incident|open incidents"), ("Action needed", "to act on"),
                       ("Open advisories", "advisory|advisories")),
    "shared-files": (("Shared with anyone", "shared with anyone"), ("Shared with people outside", "shared outside")),
    "shared-mailboxes": (("Can be signed in to", "can be signed in to"),
                         ("Shared mailboxes", "shared mailbox|shared mailboxes")),
    "sharepoint": (("Anyone links", "link for anyone|links for anyone"), ("Sites", "site|sites")),
    "sharepoint-storage": (("Storage limit used", "of the limit used"),),
    "sign-ins": (("Repeated failures", "keeps failing|keep failing"), ("Unusual countries", "from new countries"),
                 ("Sign-ins", "sign-in|sign-ins")),
    "site-access": (("Sites with no owner", "site with no owner|sites with no owner"),
                    ("One owner only", "with one owner"), ("Sites", "site|sites")),
    "site-permissions": (("Guests in an owners group", "guest is an owner|guests are owners"),
                         ("Guests in any group", "guest has access|guests have access"), ("Sites", "site|sites")),
    "software-weaknesses": (("Software with a known attack", "with a known attack"),
                            ("Known weaknesses", "weakness|weaknesses")),
    "subscriptions": (("Lapsing within 30 days", "lapsing soon"), ("Monthly cost", "a month")),
    "teams": (("Inactive teams", "not used"), ("Teams", "team|teams")),
    "tenant-settings": (("Not as recommended", "to change"),),
    "trusted-access": (("Outside MFA trusted", "outside MFA trusted"),),
    "unused-apps": (("Unused but still has access", "still has access|still have access"),
                    ("Unused for 90+ days", "unused")),
    "usage": (("Active people", "active"),),
}  # fmt: skip


def _label_is(name: str, label: str) -> bool:
    return label.startswith(name[:-1]) if name.endswith("*") else label == name


def _tiles(report: DataReport) -> list:
    return [*report.tiles, *report.highlights]


def _number(value) -> float | None:
    from .rollups import _number  # it imports the module this one is stored by

    return _number(value)


def _nothing(value) -> bool:
    return str(value).strip().split(" of ")[0] in ("0", "0%", "None", "No", "")


def _figure(report: DataReport) -> tuple[object, str, str | None]:
    """The figure's value, the words after it and its tone, or an empty one when the report shows none of its own."""
    tiles = _tiles(report)
    choices = [
        (t, words)
        for name, words in FIGURES.get(report.key, ())
        for t in tiles
        if _label_is(name, t.label) and t.value is not None
    ]
    if not choices and tiles and report.key not in FIGURES:  # a report added since: its first figure, in its own words
        choices = [(tiles[0], tiles[0].label[:1].lower() + tiles[0].label[1:])]
    if not choices:
        return "", "", None
    wrong = next((c for c in choices if c[0].tone in ("bad", "warn") and not _nothing(c[0].value)), None)
    tile, words = wrong or choices[-1]
    one, _, several = words.partition("|")
    number = _number(str(tile.value).split(" of ")[0])
    if number is None and str(tile.value)[:3] == "Not":  # "Not checked", "Not included", "Not available"
        return "", str(tile.value), None
    return tile.value, one if number == 1 or not several else several, tile.tone


# -- The sentence ---------------------------------------------------------------------------------------------------


class Figures:
    """A report's headline numbers by label, for a sentence made from them. One that isn't there or isn't a number
    raises ``Unknown``, and there's no sentence."""

    class Unknown(Exception):
        pass

    def __init__(self, report: DataReport):
        self.report = report

    def __call__(self, label: str) -> int:
        value = next((t.value for t in _tiles(self.report) if _label_is(label, t.label)), None)
        number = _number(str(value).split(" of ")[0]) if value is not None else None
        if number is None:
            raise self.Unknown(label)
        return int(number) if float(number).is_integer() else number

    def text(self, label: str) -> str:
        value = next((t.value for t in _tiles(self.report) if _label_is(label, t.label)), None)
        if value is None:
            raise self.Unknown(label)
        return str(value)

    def whole(self) -> None:
        """Only go on when everything was read: before saying that there are none."""
        if self.report.gaps or self.report.notice or any(s != "read" for s in self.report.parts.values()):
            raise self.Unknown("not all of it was read")


def _none_or(n: int, one: str, many: str | None = None) -> str:
    return plural(n, one, many) if n else f"no {many or one + 's'}"


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _mailboxes(f):
    inside, outside = f("Forwarding inside"), f("Forwarding outside")
    if not outside:
        f.whole()
        return (
            f"Nothing is forwarded outside. {_cap(_none_or(inside, 'mailbox forwards', 'mailboxes forward'))} inside."
        )
    return f"Automatic forwarding is {_forwarding(f.text('Automatic forwarding'))}."


def _forwarding(state: str) -> str:
    known = {"Blocked": "blocked for everyone", "Some mailboxes": "allowed for some mailboxes", "Allowed": "allowed"}
    if state not in known:
        raise Figures.Unknown(state)
    return known[state]


def _admin_activity(f):
    who = plural(f("People and apps making changes"), "person or app", "people and apps")
    return f"{who} made {plural(f('Admin changes'), 'change')} in 30 days."


def _admins(f):
    n = f("Global Administrators")
    return f"{plural(n, 'Global Administrator')}, and {plural(f('Break-glass accounts'), 'emergency account')}."


def _auth_methods(f):
    n = f("Admins without phishing-resistant")
    if n:
        return f"{plural(n, 'admin')} {verb(n, 'signs', 'sign')} in with something that can be phished."
    return f"{f.text('Phishing-resistant')} people sign in with something that can't be phished."


def _hybrid(f):
    return (
        "Every account is made in the cloud." if f.text("Directory sync") == "Off" and not f("Synced accounts") else ""
    )


def _group_membership(f):
    who = plural(f("People in at least one"), "person is", "people are")
    return f"{who} in at least one of the {plural(f('Teams and groups checked'), 'group')}."


def _guests(f):
    who = {"Everyone": "Everyone, guests too, can invite guests", "Members": "Anyone on the team can invite guests"}
    sharing = " and files can be shared with anyone" if f.text("File sharing") == "Anyone" else ""
    invites = f.text("Who can invite guests")
    if invites not in who:
        return "Files can be shared with anyone." if sharing else ""
    return f"{who[invites]}{',' if sharing else ''}{sharing}."


def _licences(f):
    n = f("Unused licences")
    return f"{plural(n, 'licence')} {verb(n, 'is', 'are')} paid for and not used." if n else ""


def _usage(f):
    return f"{f.text('Using email')} use email, {f.text('Using Teams')} Teams and {f.text('Using OneDrive')} OneDrive."


def _storage(f):
    return f"{f.text('Free space')} left. Old versions of files take {f.text('Older versions')}."


def _onedrive(f):
    n = f("Files shared outside")
    return f"{f.text('OneDrive storage used')} used, and {_none_or(n, 'file')} shared outside."


def _routes(f):
    n = f("Can switch on a role")
    return f"{plural(n, 'person')} can switch on a role that gives it." if n else ""


def _intune_admins(f):
    n = f("Through Intune's own roles")
    return f"{f('Can manage devices')} can manage devices, {n} of them through Intune's own roles."


def _admin_units(f):
    n = f("No scoped admin")
    return f"{n} of the {f('Units')} {verb(n, 'has', 'have')} no admin of its own." if n else ""


def _pim(f):
    if f("Completed activations"):
        return ""
    f.whole()
    return "Nobody has switched on an admin role."


def _ca_sessions(f):
    n = f("Policies that control sessions")
    if n:
        return ""
    f.whole()
    return "No policy limits how long somebody stays signed in."


def _ca_history(f):
    if f("Policy changes"):
        return ""
    f.whole()
    return "No policy has changed since the readings began."


def _ca_in_practice(f):
    if f("Policies nobody would notice") or f("Policies that would stop people"):
        return ""
    n = f("Policies that stopped people")
    return f"{plural(n, 'policy', 'policies')} stopped somebody last month." if n else ""


def _tenant_settings(f):
    return "People can't ask an admin to approve an app." if f.text("Admin consent requests") == "Off" else ""


def _trusted(f):
    n = f("Partner organisations")
    theirs = f"{plural(n, 'organisation')} with settings of {verb(n, 'its', 'their')} own"
    return f"{theirs}, and {plural(f('Trusted locations'), 'trusted location')}."


def _new_starters(f):
    if f("New starters"):
        n = f("No second factor set up")
        if n:
            return f"{plural(n, 'new starter')} {verb(n, 'has', 'have')} no second way to sign in yet."
        f.whole()
        return f"{plural(f('New starters'), 'person', 'people')} joined lately, with a second way to sign in set up."
    f.whole()
    return "Nobody has started in the last 30 days."


def _risk_detections(f):
    return f"{plural(f('Accounts affected'), 'account')} affected."


def _outside(f):
    n = f("Not used for 90 days")
    return f"{plural(n, 'organisation')} {verb(n, 'has', 'have')} access that nobody uses." if n else ""


def _auditing(f):
    n = f("Flag off")
    if n:
        return f"It's switched off on {plural(n, 'mailbox', 'mailboxes')}."
    return (
        f"What happens in {plural(f('Mailboxes'), 'mailbox', 'mailboxes')} is recorded."
        if f.text("On by default") == "On"
        else ""
    )


def _mailbox_trend(f):
    return f"{f.text('Total mailbox size')} in all, {f.text('Change in the last month')} in a month."


def _threats(f):
    return f"{plural(f('Malware caught'), 'message')} with malware and {f('Spam caught'):,} spam caught too."


def _mail_flow(f):
    n = f("Quarantined")
    return f"{f.text('Delivered')} of {plural(f('Messages'), 'message')} were delivered, and {n:,} held back."


def _auto_replies(f):
    n = f("Replying now")
    outside = f("Replying outside the organisation")
    return f"{plural(n, 'automatic reply is', 'automatic replies are')} on now, {outside} to people outside."


def _lists(f):
    quiet = _none_or(f("No mail in 90 days"), "list")
    return f"{_cap(_none_or(f('Empty lists'), 'empty list'))}, and {quiet} with no mail in 90 days."


def _copilot_ready(f):
    n = f("Sites anyone here can open")
    return f"Copilot could show what's in {plural(n, 'site')} to everyone here." if n else ""


def _agents(f):
    n = f("New agents in 30 days")
    return f"{plural(f('AI agents'), 'AI agent')}, {n} of them new in the last 30 days."


def _data_protection(f):
    n = f("Places protected")
    if n:
        return f"{plural(n, 'place is', 'places are')} protected by a data loss policy."
    f.whole()
    return "No data loss policy protects anything."


def _licence_features(f):
    a, _, b = f.text("Features covered").partition(" of ")
    return "Their licences cover everything Office Sentry reports on." if a and a == b else ""


def _licence_changes(f):
    given, taken = f("Assigned in the last 30 days"), f("Removed in the last 30 days")
    return f"{plural(given, 'licence')} given out and {_none_or(taken, 'licence')} taken back in 30 days."


def _copilot(f):
    if f("People with Copilot"):
        return ""
    f.whole()
    return "Nobody has a Copilot licence."


def _phone_numbers(f):
    n = f("Unused phone numbers")
    return (
        f"{n} of the {plural(f('Phone numbers'), 'number')} {verb(n, 'is', 'are')} given to nobody."
        if n
        else "Every number is given to somebody."
    )


def _phone_calls(f):
    n = f("Numbers with no calls")
    return f"{plural(n, 'number')} had no calls at all." if n else ""


def _azure_overview(f):
    return f"{f.text('Spent this month')} spent this month on {plural(f('Resources'), 'resource')}."


def _revisions(f):
    if f("Revisions") or f("Listing changes"):
        return ""
    f.whole()
    return "Microsoft hasn't changed any of its messages since."


def _mfa(f):
    n = f("Required, not set up")
    hasnt = verb(n, "hasn't", "haven't")
    return f"{plural(n, 'person is', 'people are')} asked for MFA and {hasnt} set it up." if n else ""


# Report key: its sentence from its own figures, for when its answer has none.
SAYS: dict[str, Callable[[Figures], str]] = {
    "admin-activity": _admin_activity,
    "admin-units": _admin_units,
    "admins": _admins,
    "agents": _agents,
    "auth-methods": _auth_methods,
    "auto-replies": _auto_replies,
    "azure-overview": _azure_overview,
    "ca-history": _ca_history,
    "ca-in-practice": _ca_in_practice,
    "ca-sessions": _ca_sessions,
    "copilot": _copilot,
    "copilot-ready": _copilot_ready,
    "data-protection": _data_protection,
    "distribution-lists": _lists,
    "email-threats": _threats,
    "group-membership": _group_membership,
    "guests": _guests,
    "hybrid": _hybrid,
    "intune-admins": _intune_admins,
    "licence-changes": _licence_changes,
    "licence-features": _licence_features,
    "licences": _licences,
    "mail-flow": _mail_flow,
    "mailbox-auditing": _auditing,
    "mailbox-trend": _mailbox_trend,
    "mailboxes": _mailboxes,
    "message-revisions": _revisions,
    "new-starters": _new_starters,
    "onedrive": _onedrive,
    "outside-organisations": _outside,
    "phone-calls": _phone_calls,
    "phone-numbers": _phone_numbers,
    "pim-activations": _pim,
    "risk-detections": _risk_detections,
    "routes-to-admin": _routes,
    "sharepoint-storage": _storage,
    "tenant-settings": _tenant_settings,
    "trusted-access": _trusted,
    "usage": _usage,
}
# And a shorter one, for when its answer is too long for a line.
SHORTER: dict[str, Callable[[Figures], str]] = {"mfa": _mfa}


def _from(says: Callable[[Figures], str], report: DataReport) -> str:
    try:
        return says(Figures(report))
    except Figures.Unknown:
        return ""


def _cut(text: str) -> str:
    """A long sentence ended sooner, where what's left is whole and true by itself: before a second sentence, or before
    ", and" or ", with"."""
    if len(text) <= LONG:
        return text
    for end in (r"\. (?=[A-Z])", r", and ", r", with "):
        for found in re.finditer(end, text):
            head = text[: found.start()]
            if len(head) >= SHORT and head.count("“") == head.count("”"):
                return f"{head}."
    return text


def _say(report: DataReport) -> str:
    text = "".join(p.text for p in report.answer.first) if report.answer else ""
    if len(text) > LONG and report.key in SHORTER:
        text = _from(SHORTER[report.key], report) or text
    if not text and report.key in SAYS:
        text = _from(SAYS[report.key], report)
    return _cut(text)


def of(report: DataReport) -> Line:
    """The line of a report built with its answer (``answers.add``)."""
    if report.unavailable:
        return Line()  # why is said beside it (web/report_menu.py)
    value, unit, tone = _figure(report)
    flagged = any(f in ("critical", "high") for s in report.sections for f in s.flags)
    wrong = value != "" and not _nothing(value) and tone in ("bad", "warn")
    text = f"{value:,}" if isinstance(value, int) and not isinstance(value, bool) else str(value)
    return Line(_say(report), text, unit, wrong and flagged)


# -- Kept for each client -------------------------------------------------------------------------------------------


def _alone(key: str) -> data_reports.Opens:
    return lambda other: other == key


def _opens_all(kept: dict, opens: data_reports.Opens) -> bool:
    return all(map(opens, kept["asked"]))


def _evidence(conn, tenant) -> Line:
    """The first scheme on the Evidence page, in the words of its card there."""
    from . import schemes

    first = next(s for _title, found in schemes.grouped() for s in found)
    said = schemes.assess(conn, tenant, first.key).headline
    return Line(say=said.headline, unit=said.label)


class Making:
    """One client's lines as they're made, a report at a time, from the reports already built for its other rows."""

    def __init__(self, conn, tenant, snap, rebuild: bool = False, readers: list[data_reports.Opens] | None = None):
        from .. import report_access  # it imports the reports

        self.conn, self.tenant, self.snap = conn, tenant, snap
        # Who the lines are for: whoever is reading, or everybody who could for the worker.
        self.readers = report_access.readers(conn, tenant["id"]) if readers is None else readers
        self.stored = precomputed.Rows(conn, KIND, [tenant], datetime.now(UTC), rebuild)
        self.fingerprint = self.stored.fingerprint(tenant)
        self.lines: dict[str, dict] = self.stored.get(tenant, self.fingerprint) or {}
        self.changed = False

    def add(self, key: str, report: DataReport | None = None) -> None:
        """Make the lines of one report that somebody needs, unless they're there. ``report`` is the whole one, when
        it's been built."""
        kept = self.lines.get(key)
        if kept is None and key == EVIDENCE:
            line = asdict(_evidence(self.conn, self.tenant))
            self.lines[key], self.changed = {"whole": line, "asked": [], "alone": None}, True
            return
        if kept is None:
            asked = {*data_reports.draws_from(key)}

            def everything(other: str) -> bool:
                asked.add(other)
                return True

            whole = self._line(key, everything, report)
            kept = {"whole": asdict(whole), "asked": sorted(asked - {key}), "alone": None}
            self.lines[key], self.changed = kept, True
        if kept["alone"] is None and any(opens(key) and not _opens_all(kept, opens) for opens in self.readers):
            by_itself = data_reports.fullest(key, _alone(key))
            alone = self._line(key, _alone(key), report if by_itself else None)
            self.lines[key], self.changed = kept | {"alone": asdict(alone)}, True

    def _line(self, key: str, opens: data_reports.Opens, report: DataReport | None) -> Line:
        if report is None:
            report = data_reports.build(
                self.conn, self.tenant, key, datetime.now(UTC), snap=self.snap, opens=opens, links=False
            )
        answers.add(report, self.conn, self.tenant, self.snap, opens=opens, compared=False)
        return of(report)

    def of(self, key: str, opens: data_reports.Opens) -> Line | None:
        """The line for somebody who opens what ``opens`` says, or None when theirs hasn't been made."""
        kept = self.lines.get(key)
        line = kept and kept["whole" if _opens_all(kept, opens) else "alone"]
        return Line(**line) if line else None

    def keep(self) -> None:
        if self.changed:
            self.stored.save(self.tenant, self.fingerprint, self.lines)
            self.changed = False


def read(conn, tenant, keys, opens: data_reports.Opens, wait: float = 0) -> tuple[dict[str, Line], bool]:
    """The lines of the reports in ``keys``, by key, and whether that's all of them. ``opens`` says which reports the
    person reading can open. What isn't there yet is made for up to ``wait`` seconds and then left out, for the caller
    to ask the worker for (``precomputed.queue_missing``)."""
    from ..snapshot import TenantSnapshot

    making = Making(conn, tenant, TenantSnapshot(conn, tenant), readers=[opens])
    allowance = precomputed.Allowance(wait)
    for key in keys:
        if making.of(key, opens) is None:
            try:
                allowance.build(tenant, lambda key=key: making.add(key))
            except Exception:  # one report that can't be made mustn't take the list with it
                log.exception("The line of report %s failed", key)
    making.keep()
    found = {key: line for key in keys if (line := making.of(key, opens))}
    return found, len(found) == len(list(keys))
