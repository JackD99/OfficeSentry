"""Following one thing through the reports: which of them have a row about a person, a device, a group or a site, and
each of them with only those rows.

A row is about something when one of its cells opens that thing's page (``PageLink``, ``Many.hrefs``), which every
report is given when it's built (``data_reports.link``). So nothing here has to know which reports there are, and a new
one is followed as soon as it links the people and things it names.

Two parts use it:

* ``only(report, href)`` is a report with only the rows about one thing. Its page asks with ``?about=users/<id>`` (what
  comes after the client in the address of the thing's own page), and so do its downloads. What counts or draws the
  whole client goes: tiles, charts, the sentence under the title and any introduction with a number in it.
* ``Index`` is every report's answer for everything at once, kept by the worker (``precomputed``, kind ``about``), for
  the lines on a person's, device's, group's and site's page and the way on to the next report. ``followed`` reads it.

**Who may read what.** The index holds which reports name somebody, whoever is asking, so it is never shown as it is:
``followed`` takes ``opens`` (which reports the reader can open on this client) and drops every other report before it
counts, sorts or says anything, and then says only that there are reports this reader can't open, whether or not one of
them names the thing. A report put together from others (``draws_on``) is left out for someone who can't open all of
those, because the index has it whole. Client accounts get none of it (``web/follow.py``).

**What "checked" means.** A report is only said to have been checked when everything it reads was read, lately and
without a gap, and it links the kind of thing asked about. One that mentions the thing in words it can't link is said to
be neither.

``elsewhere`` answers "do your other clients have this too?" for a row's details, from the same nightly read: exact
values only (an address mail is sent on to, an app's ID, a guest's address, an inbox rule), kept as digests.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from hashlib import blake2s
from urllib.parse import urlencode

from .. import capabilities, devices, store
from ..severity import SEVERITY_RANK
from ..snapshot import TenantSnapshot
from ..text import plural
from . import data_reports, registry, site_page
from .data_reports import LIST_WHOLE, DataReport, Many, Opens, Section
from .month_changes import _accounts
from .object_page import attention_tile
from .precomputed import Rows
from .profile.base import Attention
from .sharepoint import site_name, site_names

KIND = "about"  # the summary_cache kind: which reports name what
MARKS = "about:marks"  # and the one with what other clients could have too
PARAM = "about"  # the address's parameter
OLD_DAYS = 7  # a report whose data is older than this isn't said to have been checked
MOST = 160  # characters of a reason
PARTS = 32  # the index is packed in this many pieces, so a page unpacks one
LIVE = 500  # accounts: a client with more waits for the worker rather than have a page build every report

# What can be followed, by the word in its page's address. A mailbox is followed as the account it belongs to: its
# address is that account's, which is where every table that names it goes.
KINDS = {"users": "person", "devices": "device", "groups": "group", "sites": "site"}
_ABOUT = re.compile(rf"({'|'.join(KINDS)})/[^\s?#]{{1,400}}")

# The reports worth saying something isn't in, for each kind of thing: those that would name it if there was something
# to say, and that link that kind when they do.
CHECKED = {
    "users": (
        "mailboxes",
        "inbox-rules",
        "mailbox-permissions",
        "files-and-mailboxes",
        "file-permissions",
        "admin-activity",
        "admins",
        "routes-to-admin",
        "azure-security",
        "email-threats",
        "sign-ins",
        "legacy-auth",
        "risky-users",
        "risk-detections",
        "security-alerts",
    ),
    "devices": ("laptop-protection", "software-weaknesses", "laptop-replacement", "autopilot"),
    "groups": ("group-structure", "admin-units"),
    "sites": ("sharepoint", "site-access", "site-permissions", "copilot-ready"),
}
# Notes that say what a client doesn't have, rather than what wasn't read.
_NOT_A_GAP = {"admins": "PIM (admins activating a role only when they need it) needs"}

# Lines a page already has: (the part of it they come from, words in them, the reports they repeat). A report that one
# of them repeats has no line of its own, and the line opens it.
_SAID: dict[str, tuple[tuple[str, str, tuple[str, ...]], ...]] = {
    "users": (
        ("look_first", "", ("people-first",)),
        ("starter", "", ("new-starters",)),
        ("reclaim", "", ("leavers",)),
        ("licences", "still holds", ("licences", "inactive")),
        ("licences", "No sign-in for", ("licences", "inactive")),
        ("licences", "", ("subscriptions",)),
        ("usage", "", ("licence-rightsizing",)),
        ("mfa", "only second factor", ("auth-methods",)),
        ("mfa", "phishing-resistant", ("auth-methods",)),
        ("mfa", "Excluded from", ("conditional-access",)),
        ("mfa", "", ("mfa", "conditional-access")),
        ("policies", "", ("ca-in-practice",)),
        ("roles", "", ("admins",)),
        ("routes", "", ("routes-to-admin",)),
        ("admin_units", "", ("admin-units",)),
        ("mailbox", "forwards all mail", ("mailboxes",)),
        ("mailbox", "Inbox rule", ("inbox-rules",)),
        ("mailbox", "% full", ("mailbox-size", "mailbox-trend")),
        ("mailbox", "", ("mailbox-permissions",)),
        ("devices", "", ("devices",)),
        ("protection", " weakness", ("software-weaknesses",)),
        ("protection", "", ("laptop-protection",)),
        ("onedrive", "", ("onedrive", "sharepoint-storage")),
        ("signins", "", ("sign-ins",)),
        ("risk", "", ("risky-users",)),
        ("activity", "legacy authentication", ("legacy-auth",)),
        ("activity", "", ("inactive",)),
    ),
    "devices": (
        ("intune", "", ("devices",)),
        ("updates", "", ("devices",)),
        ("keys", "", ("devices",)),
        ("entra", "", ("devices",)),
        ("antivirus", "", ("laptop-protection",)),
        ("weaknesses", "", ("software-weaknesses",)),
        ("replacement", "", ("laptop-replacement",)),
        ("autopilot", "", ("autopilot",)),
    ),
    "groups": (
        ("owners", "list", ("distribution-lists",)),
        ("owners", "", ("groups",)),
        ("mail", "", ("distribution-lists",)),
        ("access", "", ("group-structure",)),
        ("structure", "", ("group-structure",)),
        ("members", "", ("group-structure",)),
    ),
    "sites": (
        ("storage", "", ("sharepoint-storage",)),
        ("sharing", "", ("sharepoint",)),
        ("team", "", ("site-access",)),
        ("activity", "", ("sharepoint",)),
    ),
}

# The columns that say why a row is flagged, the most telling first, and those that say when it happened.
_WHY = (
    "Why it matters",
    "Why it stands out",
    "Why first",
    "What was seen",
    "Problem",
    "Problems",
    "Gap",
    "Why",
    "Why it was held",
    "Threat",
    "Still open",
    "What's left",
    "What's missing",
    "What to check",
    "To look at",
    "Could reach",
    "Software to update",
    "What happened",
    "Status",
    "State",
    "Risk level",
    "What it means",
    "What to do",
)
# What a flagged row says where its table has no such column, or one that says too little by itself. A table that isn't
# here, or whose columns have changed, goes by its reason and its title.
_TELL = {
    ("mailboxes", "Forwarding"): "Mail is sent on to {Forwards to}",
    ("inbox-rules", "Rules to check"): "Inbox rule: {Why it stands out}",
    ("inbox-rules", "Rules that send mail elsewhere"): "An inbox rule sends mail to {Sends to}",
    ("mailbox-permissions", "By person"): "{Account}, and has access to other people's mailboxes: {Mailboxes}",
    ("mailbox-permissions", "Every permission"): "{Person} ({Account}) has {Access} to {Mailbox}",
    ("shared-mailboxes", "Shared and resource mailboxes"): "Somebody can sign in to this shared mailbox directly",
    ("mailbox-size", "Mailboxes by size"): "The mailbox is {Used} full",
    ("mailbox-trend", "Growth by mailbox"): "The mailbox will be full around {Forecast full}",
    ("mailbox-holds", "Every mailbox"): "Nothing keeps this mailbox once the account goes",
    ("mailbox-holds", "Leavers without a hold"): "{Why it looks like a leaver}, and nothing keeps the mailbox",
    ("mailbox-holds", "Large mailboxes without an archive"): "The mailbox is {Used} full and has no archive",
    ("legacy-auth", "Legacy sign-ins in the last 30 days"): "Old-style sign-ins that skip MFA: {Succeeded} worked",
    ("legacy-auth", "What each mailbox allows"): "The mailbox still allows old-style sign-ins",
    ("conditional-access", "Coverage by account"): "MFA required by: {MFA required by}",
    ("devices", "BitLocker recovery keys"): "Recovery key saved: {Recovery key saved}",
    ("devices", "Local admin passwords"): "Local admin password backed up: {Password backed up}",
    ("inactive", "Inactive members"): "Last signed in: {Last sign-in}",
    ("inactive", "Inactive guests"): "Guest who last signed in: {Last sign-in}",
    ("inactive", "Invitations never accepted"): "Invited {Invited}, and never accepted",
    (
        "inactive",
        "Disabled accounts still holding licences or roles",
    ): "Sign-in is blocked, and it still holds something",
    ("sign-ins", "Accounts with repeated failures"): "{Failed} failed sign-ins",
    ("sign-ins", "Addresses with many failures"): "{Failed sign-ins} failed sign-ins from {IP address}",
    ("sign-ins", "Successful sign-ins from unusual countries"): "Signed in from {Country}, which is unusual here",
    ("sign-ins", "Successful sign-ins without MFA"): "Signed in without MFA: {Without MFA}",
    ("sign-ins", "Risky sign-ins"): "Sign-in that Microsoft rated {Risk level} risk",
    ("sharepoint", "Sites shared outside the organisation"): "Links that anyone can open: {Anyone links}",
    ("sharepoint-storage", "OneDrives nearly full"): "OneDrive is {Share used} full",
    ("onedrive", "Sharing by person"): "Files shared with a link that anyone can open: {Anyone links}",
    ("onedrive", "OneDrives of people who've left"): "Has left, and their OneDrive still holds {Storage}",
    ("auth-methods", "Text and voice codes ending"): "Their codes by text or call stop on {Codes end}",
    ("new-starters", "New starters"): "New starter with something left to do: {What's left}",
    ("leavers", "Still open"): "Has left, and still has: {Still open}",
    ("all-users", "Every account"): "Something to check on the account. Manager: {Manager}",
    ("all-users", "Managers"): "Sign-in: {Sign-in}, and still the manager of {Reports}",
    ("people-first", "Who to look at"): "{What stands out}",
    ("routes-to-admin", "Who could end up with admin rights"): "Could reach {Could reach}: {How}",
    (
        "routes-to-admin",
        "Apps that could hand out admin rights",
    ): "Looks after {App}, an app that could hand out admin rights",
    ("admin-units", "Scoped admins"): "{Role} over {Unit}. Sign-in: {Sign-in}",
    ("azure-security", "People who can change things"): "{Allowed to} in {Where}. Account: {Account}",
    ("azure-security", "Every role given out"): "{Role} in Azure: {To look at}",
    ("outside-organisations", "What each person has"): "From outside, with: {What}",
    (
        "mail-apps",
        "People on an unsupported Outlook",
    ): "Uses {Outlook}, which stopped getting updates on {Support ended}",
    ("mail-apps", "POP, IMAP and SMTP apps"): "Reads mail with {Uses}",
    ("quarantine", "Waiting for release"): "Email held for them: {Why it was held}",
    ("quarantine", "Phishing and malware released"): "Email released to them: {Why it was held}",
    ("auto-replies", "Mailboxes with an automatic reply"): "Automatic reply: {State}",
    ("mobile-devices", "Every device"): "{Device}: {Access}",
    ("mobile-devices", "Devices that need attention"): "{Device}: {Why}",
    ("site-access", "Guests and the sites they can reach"): "Guest who can reach sites here: {Sites}",
    ("site-access", "Access by site"): "{Who}: {Can}",
    ("site-permissions", "Who has access to each site"): "{Who} on {Site}: {Role on the site}",
    ("site-permissions", "SharePoint groups"): "Guests in {Group}: {Guests}",
    ("site-permissions", "Access by person"): "From outside, and can open sites here: {Sites}",
    ("copilot-ready", "Sites nobody looks after"): "Nobody looks after this site",
    ("file-permissions", "Who can access what"): "{File or folder} is shared with {Who}",
    ("file-permissions", "Access by person"): "From outside, and can open files here: {Files and folders}",
    ("file-permissions", "Newly shared"): "{File or folder} is newly shared with {Shared with}",
    ("teams", "Apps in teams"): "{App} was added to this team ({Source})",
    ("teams", "Inactive teams"): "Last activity: {Last activity}",
    ("group-structure", "Dynamic groups"): "Its membership rule: {Processing}",
    ("group-structure", "Expiring soon"): "Expires on {Expires}",
    ("group-structure", "Role-assignable groups"): "Can be given admin roles. Owners: {Owners}, guests: {Guests}",
    ("group-structure", "Empty groups"): "Nobody is a member",
    ("group-structure", "Blocked members"): "Members whose sign-in is blocked: {Blocked}",
    ("files-and-mailboxes", "Sharing"): "{What}: {Item}",
    ("files-and-mailboxes", "Mailboxes opened by someone else"): "{What}: {Mailbox}",
    ("files-and-mailboxes", "Inbox rules and forwarding"): "{What}: {What it does}",
    ("laptop-protection", "Threats found"): "{Threat}: {What happened}",
    (
        "software-weaknesses",
        "Every device",
    ): "Known attacks on its software: {With a known attack}. Update {Software to update}",
    ("software-weaknesses", "No longer supported"): "{Software} is no longer supported",
    ("security-alerts", "Open alerts"): "{Alert}",
    ("risky-users", "At risk now"): "Microsoft rates the account {Risk level} risk: {Risk state}",
    ("email-threats", "Dangerous links clicked"): "Clicked a dangerous link to {Link to}: {What happened}",
    ("phishing-training", "People who keep falling for simulations"): "Caught by phishing simulations: {Times caught}",
    ("phishing-training", "Training still to do"): "Phishing training: {Status}",
    ("ca-in-practice", "Who would be stopped"): "{Policy} would stop them if it was switched on",
    ("phone-numbers", "Calling Plans without a number"): "Has a {Licence} and no phone number",
    ("shared-files", "Shared with people outside the organisation"): "{File or folder} is shared outside",
}
# Titles that say nothing about a row by themselves.
_PLAIN = re.compile(
    r"^(Every|All|Who|What|By|Needs attention|Changes to review|Accounts with a gap|Still open|Lists that)\b"
)
_WHEN = re.compile(r"^(When|Detected|Received|Created|Last updated|Last success|Last failure)\b.*\(UTC\)$|^When$")
_WORDS = re.compile(r"\s*(?:[,;()<>]|: | / |^onedrive of )\s*")  # and "Finance / Documents", a file's place
_ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_ADDRESS = re.compile(r"[^\s<>()\[\],;:\"']+@[^\s<>()\[\],;:\"']+")
_REVIEW = ("critical", "high", "medium")


def asked(tenant_id: int, about: str) -> str:
    """The page of what an address follows (``?about=``), always on this client, or "" when it can't be one."""
    return f"/tenants/{tenant_id}/{about}" if _ABOUT.fullmatch(about) else ""


def about_of(href: str) -> str:
    """What goes in an address to follow whatever has this page: ``users/<id>``."""
    return href.split("/", 3)[3] if href.count("/") >= 4 else ""


def kind_of(about: str) -> str:
    return about.partition("/")[0]


# -- A report with only the rows about one thing -----------------------------------------


def _direct(value) -> str:
    return getattr(value, "page_href", "") or ""


def _names(row: Iterable, href: str) -> bool:
    return any(_direct(v) == href or (isinstance(v, Many) and href in v.hrefs.values()) for v in row)


def _only_rows(section: Section, href: str) -> Section | None:
    keep = [i for i, row in enumerate(section.rows) if _names(row, href)]
    if not keep:
        return None
    beside = {
        name: [held[i] for i in keep]
        for name in ("rows", "flags", "keys", "people", "who", "moved", "was")
        if len(held := getattr(section, name)) == len(section.rows)
    }
    # An introduction with a number in it counts the client, and so do a chart and the rows a count opens.
    intro = "" if re.search(r"\d", section.intro) else section.intro
    return replace(section, **beside, intro=intro, chart=None, figure="", behind={}, unmade=0, folded=False)


def only(report: DataReport, href: str) -> DataReport:
    """A copy of the report with only the rows that open ``href``, and nothing that counts or draws the whole client."""
    if report.unavailable:
        return report
    plain = {"tiles": [], "highlights": [], "chart": "", "chart_title": "", "answer": None}
    sections = [kept for s in report.sections if (kept := _only_rows(s, href))]
    named = {s.part for s in sections}
    joined = [
        replace(p, **plain, sections=[s for s in sections if s.part == p.key])
        for p in report.joined
        if p.key in named or p.unavailable
    ]
    return replace(report, **plain, sections=sections, joined=joined)


def link_past(snap: TenantSnapshot, report: DataReport) -> None:
    """Link the names in a report of a past day, which ``data_reports.build`` leaves as words."""
    data_reports.link(snap, report.sections)


def called(report: DataReport, href: str) -> str:
    """What the report itself calls the thing, or "" when no row is about it."""
    for section in report.sections:
        for row in section.rows:
            for v in row:
                if _direct(v) == href:
                    return str(getattr(v, "text", v))
                if isinstance(v, Many) and (name := next((p for p, h in v.hrefs.items() if h == href), "")):
                    return name
    return ""


# -- The index: what every report says about everything -----------------------------------


def _hrefs(row: list) -> tuple[set[str], set[str]]:
    """The pages a row opens, and those of them it's about. A list of many ("Which devices") names each of them, and
    the row is about them only where it's short and no cell of the row is somebody or something itself."""
    direct = {h for v in row if (h := _direct(v))}
    lists = [v for v in row if isinstance(v, Many) and v.hrefs]
    named = direct.union(*(v.hrefs.values() for v in lists))
    return named, direct or {h for v in lists if len(v.parts) <= LIST_WHOLE for h in v.hrefs.values()}


def _day(value, year: bool = False) -> str:
    when = devices.parse_ts(str(value).replace(" ", "T", 1))
    return f"{when.day} {when:%B %Y}" if when and year else f"{when.day} {when:%B}" if when else ""


def _cut(text: str) -> str:
    """No longer than a line or two, ending at a word, with its dates written out."""
    text = _ISO.sub(lambda m: _day(m[0], year=True) or m[0], " ".join(text.split()))
    return text if len(text) <= MOST else text[: MOST - 1].rsplit(" ", 1)[0].rstrip(",;:.") + "…"


def _reason(key: str, section: Section, row: list) -> tuple[str, bool]:
    """A flagged row in a line: what's wrong and when it happened. And whether it says that, or only which table
    has it."""
    cells = {c: " ".join(str(v).split()) for c, v in zip(section.columns, row, strict=False)}
    title = section.title
    why = next((said for c in _WHY if (said := cells.get(c, "")) not in ("", "-")), "")
    try:
        said = _TELL[key, title].format_map({c: v or "none" for c, v in cells.items()}) if (key, title) in _TELL else ""
    except (KeyError, ValueError, IndexError):
        said = ""
    if not said:
        said = why if why and _PLAIN.match(title) else f"{title}: {why}" if why else title
    said = _cut(said).rstrip(".")
    when = next((d for c in section.columns if _WHEN.match(c) and (d := _day(cells[c]))), "")
    said = f"{said}, on {when}" if when else said
    if re.match(r"[a-z]+(\s|$)", said):  # a word, not an address or a file's name
        said = said[0].upper() + said[1:]
    return said if said.endswith("…") else f"{said}.", bool(why or (key, title) in _TELL)


def _state(report: DataReport, tenant, now: datetime) -> str:
    """Why this report can't be said to have been checked, in a few words, or "" when it was read in full."""
    needs, _more = capabilities.gap(_capabilities(tenant), report.key)
    if needs:
        return f"needs {' or '.join(needs)}"
    if any(not at for _title, at in report.sources):
        return "not read yet"
    if report.unavailable:
        return "couldn't be read"
    read = min((when for _title, at in report.sources if (when := devices.parse_ts(at))), default=now)
    if (days := (now - read).days) >= OLD_DAYS:
        return f"last read {days} days ago"
    fine = _NOT_A_GAP.get(report.key)
    notes = [n for n in report.notes if not (fine and n.startswith(fine))]
    if report.gaps or report.notice or notes or any(v != "read" for v in report.parts.values()):
        return "read in part"
    return ""


def _capabilities(tenant) -> dict:
    try:
        return store.tenant_capabilities(tenant)
    except (KeyError, IndexError, TypeError, ValueError):
        return {}


class Index:
    """Every report's rows by what they're about, for one client. It's built from whole reports and says what all of
    them say, so only ``followed`` may read one out."""

    def __init__(self, snap: TenantSnapshot, now: datetime):
        self.snap, self.now = snap, now
        self.states: dict[str, str] = {}
        self.things: dict[str, list] = {}  # what: [its name, {report: [rows, flagged, severity, reason]}, {in words}]
        self.marks: dict[str, set[str]] = {}
        self._people = {u["_id"]: u.get("displayName") for u in snap.objects("users", "user") or []}
        self._words: dict[str, set[str]] | None = None
        self._apps = _app_ids(snap)

    def add(self, report: DataReport) -> None:
        """Read a report as ``data_reports.build`` makes it for someone who can open everything."""
        try:
            self._add(report)
            self.states[report.key] = _state(report, self.snap.tenant, self.now)
        except Exception:  # odd data in one report mustn't take the rest down
            logging.getLogger(__name__).exception("Reading who is in report %s failed", report.key)
            self.states[report.key] = "couldn't be read"

    def _thing(self, href: str, name: str) -> list | None:
        about = about_of(href)
        kind, _, page = about.partition("/")
        if kind not in KINDS:
            return None
        if about not in self.things:
            self.things[about] = ["", {}, []]
        thing = self.things[about]
        thing[0] = thing[0] or (str(self._people.get(page) or name) if kind == "users" else name)
        return thing

    def _add(self, report: DataReport) -> None:
        if report.unavailable:
            return
        bare: set[tuple[str, str]] = set()  # those with a line that only names its table, until a better one comes
        in_words = any(report.key in keys for keys in CHECKED.values())
        for section in report.sections:
            flags = section.flags or [None] * len(section.rows)
            for row, flag in zip(section.rows, flags, strict=False):
                named, about = _hrefs(row)
                said = None
                for href in named:
                    if (thing := self._thing(href, _name_in(row, href))) is None:
                        continue
                    held = thing[1].setdefault(report.key, [0, 0, "", ""])
                    held[0] += 1
                    if flag not in _REVIEW or href not in about:
                        continue
                    held[1] += 1
                    worse = not held[2] or SEVERITY_RANK[flag] < SEVERITY_RANK[held[2]]
                    if worse or (flag == held[2] and (href, report.key) in bare):
                        reason, telling = said or _reason(report.key, section, row)
                        said = reason, telling
                        if worse or telling:
                            held[2:] = [flag, reason]
                            (bare.discard if telling else bare.add)((href, report.key))
                if in_words:
                    self._mentioned(report.key, row, named)
                for mark in _marks(report.key, section, row, self._apps):
                    self.marks.setdefault(mark, set()).add(report.key)

    def _mentioned(self, key: str, row: list, named: set[str]) -> None:
        """Remember who a row mentions without a link, so that nobody is said not to be in it. The cell isn't what the
        thing is called: it can hold more than the name."""
        for v in row:
            if type(v) is not str or len(v) < 2 or v.isdigit():
                continue
            low = v.lower()
            for word in {low, *_WORDS.split(low), *_ADDRESS.findall(low)}:
                for href in self.words.get(word, ()):
                    if href not in named and (thing := self._thing(href, "")) and key not in thing[2]:
                        thing[2].append(key)

    @property
    def words(self) -> dict[str, set[str]]:
        """Every name something goes by: lower case, to the page of each thing called that. A site, its group and a
        shared mailbox are often all "Finance", and which of them a report means can't be told."""
        if self._words is None:
            tid = self.snap.tenant["id"]
            found: dict[str, set[str]] = {}
            pairs = [(n.lower(), data_reports.user_path(tid, uid)) for uid, n in self._people.items() if n]
            for names, _where in data_reports.page_index(self.snap):
                pairs += [(n, h) for n, h in names.items() if kind_of(about_of(h)) in KINDS]
            pairs += [(n, data_reports.user_path(tid, uid)) for n, uid in data_reports.people_index(self.snap).items()]
            called = site_names(self.snap)
            for s in site_page.sites(self.snap) or []:  # reports link a site by its address, which isn't its name
                pairs.append((site_name(s, called).lower(), site_page.site_path(tid, site_page.site_key(s))))
            for name, href in pairs:
                if name:
                    found.setdefault(name, set()).add(href)
            self._words = found
        return self._words

    def data(self) -> dict:
        """As it's kept: packed in pieces, so a page reads the one its thing is in."""
        pieces: list[dict] = [{} for _ in range(PARTS)]
        for about, thing in self.things.items():
            pieces[_piece(about)][about] = thing
        return {"states": self.states, "things": [_pack(p) if p else "" for p in pieces]}

    def shared(self) -> dict:
        return {mark: sorted(keys) for mark, keys in self.marks.items()}


def _name_in(row: list, href: str) -> str:
    for v in row:
        if _direct(v) == href:
            return str(getattr(v, "text", v))
        if isinstance(v, Many):
            for part, to in v.hrefs.items():
                if to == href:
                    return part
    return ""


def _piece(about: str) -> int:
    return zlib.crc32(about.encode()) % PARTS


def _pack(value: dict) -> str:
    return base64.b64encode(zlib.compress(json.dumps(value, separators=(",", ":")).encode(), 6)).decode()


def _unpack(packed: str) -> dict:
    return json.loads(zlib.decompress(base64.b64decode(packed))) if packed else {}


def wanted(conn, tenant, now: datetime, rebuild: bool = False) -> bool:
    """Whether the worker has this client's index to build."""
    return rebuild or not all(Rows(conn, kind, [tenant], now).current(tenant) for kind in (KIND, MARKS))


def keep(conn, tenant, index: Index) -> None:
    for kind, data in ((KIND, index.data()), (MARKS, index.shared())):
        rows = Rows(conn, kind, [tenant], index.now, rebuild=True)
        rows.save(tenant, rows.fingerprint(tenant), data)


def build(conn, tenant, now: datetime | None = None) -> Index:
    """Read every report for the index, outside the worker's nightly pass."""
    snap = TenantSnapshot(conn, tenant)
    index = Index(snap, now or datetime.now(UTC))
    for key in data_reports.REPORTS:
        index.add(data_reports.build(conn, tenant, key, index.now, snap=snap, opens=data_reports.everything))
    return index


def read(conn, tenant) -> dict | None:
    """The client's index while it's what the reports say now, or None: the caller then asks the worker for it. A
    client small enough to take a moment has it built and kept."""
    now = datetime.now(UTC)
    rows = Rows(conn, KIND, [tenant], now)
    if (data := rows.get(tenant, rows.fingerprint(tenant))) is not None:
        return data
    if _accounts(conn, tenant["id"]) > LIVE:
        return None
    index = build(conn, tenant, now)
    keep(conn, tenant, index)
    return index.data()


def forget(conn) -> None:
    """Drop every client's, for a database just put back from a backup: they're worked out again from what it holds."""
    conn.execute("DELETE FROM summary_cache WHERE kind IN (?, ?)", (KIND, MARKS))


# -- What a reader is told ----------------------------------------------------------------


@dataclass(frozen=True)
class Mention:
    """One report that has rows about the thing."""

    key: str
    title: str
    href: str  # the report with only those rows
    rows: int
    flagged: int = 0
    severity: str = ""
    reason: str = ""

    @property
    def counted(self) -> str:
        said = plural(self.rows, "row")
        return f"{said}, {self.flagged} flagged" if self.flagged else said


@dataclass
class Followed:
    """What the reports this reader can open say about one thing."""

    about: str
    name: str = ""
    named: list[Mention] = field(default_factory=list)  # in the order of the report menu
    checked: list[str] = field(default_factory=list)  # reports that were read in full and don't name it, by title
    unchecked: list[tuple[str, str]] = field(default_factory=list)  # (title, why it can't be said)
    closed: bool = False  # there are reports the reader can't open: said whether they name it or not
    waiting: bool = False  # the worker hasn't read the reports yet
    elsewhere: Elsewhere | None = None  # which other clients have them as a guest

    @property
    def flagged(self) -> list[Mention]:
        """Those with something to look at, the worst first."""
        return sorted((m for m in self.named if m.flagged), key=lambda m: SEVERITY_RANK[m.severity])

    def after(self, keys: Iterable[str]) -> Mention | None:
        """The next report to look at from a page that shows the reports ``keys``."""
        here, order = set(keys), self.flagged
        places = [i for i, m in enumerate(order) if m.key in here]
        return next((m for m in order[max(places) + 1 if places else 0 :] if m.key not in here), None)

    @property
    def lines(self) -> list[str]:
        """What was and wasn't checked, for a copy of the page."""
        if self.waiting:
            return [WAITING]
        out = []
        if self.checked:
            out.append(f"Checked, and not named in: {', '.join(self.checked)}. {NOT_ALL_CLEAR}")
        if self.unchecked:
            out.append(f"Couldn't check: {'; '.join(f'{title} ({why})' for title, why in self.unchecked)}.")
        if self.closed:
            out.append(CLOSED)
        return out


WAITING = "Which other reports have something here is still being worked out. Open this page again in a few minutes."
NOT_ALL_CLEAR = "That's what those reports held when they were last read, not an all-clear."
CLOSED = "Reports you can't open for this client aren't counted here, whatever they hold."


def report_href(tenant_id: int, key: str, about: str, hide: frozenset[str]) -> str:
    """A report's page, following ``about``: the page of the one it's shown on, at its own tables."""
    main = registry.listed_as(key, hide)
    return f"/tenants/{tenant_id}/data/{main}?{urlencode({PARAM: about})}" + (f"#part-{key}" if main != key else "")


def _menu_order() -> list[str]:
    listed = [k for _key, _title, reports in registry.SECTIONS for k in reports]
    places = {k: i for i, k in enumerate(listed)}
    return sorted(
        data_reports.REPORTS, key=lambda k: (places.get(registry.main_of(k), len(places)), k != registry.main_of(k))
    )


def _readable(keys: list[str], opens: Opens, hide: frozenset[str]) -> list[str]:
    """Those of ``keys`` a reader may be told about: they open the report, the page it's shown on, and every other
    report it draws on, since what's kept was read from the whole of it."""
    return [
        k
        for k in keys
        if k not in hide and opens(k) and opens(registry.listed_as(k, hide)) and data_reports.fullest(k, opens)
    ]


def followed(data: dict, tenant_id: int, about: str, *, opens: Opens, hide: frozenset[str]) -> Followed:
    """What the index says about ``about`` to someone who opens the reports ``opens`` allows on this client. ``hide`` is
    the reports that aren't there for it. Every other report is dropped here, before anything is counted."""
    there = [k for k in _menu_order() if k not in hide]
    mine = _readable(there, opens, hide)
    name, held, words = _unpack(data["things"][_piece(about)]).get(about) or ["", {}, []]
    titles = {k: data_reports.REPORTS[k][0] for k in mine}
    out = Followed(about, name, closed=len(mine) < len(there))
    for key in mine:
        if key in held:
            rows, flagged, severity, reason = held[key]
            href = report_href(tenant_id, key, about, hide)
            out.named.append(Mention(key, titles[key], href, rows, flagged, severity, reason))
        elif key in CHECKED.get(kind_of(about), ()):
            if why := data["states"].get(key, "not read yet"):
                out.unchecked.append((titles[key], why))
            elif key not in words:
                out.checked.append(titles[key])
    return out


def add_to(page, found: Followed) -> None:
    """Put what the reports say on a thing's page (a ``Profile`` or an ``ObjectPage``), under the one list of what needs
    attention. A line the page has already opens the report it repeats, which then has no line of its own."""
    flagged = {m.key: m for m in found.flagged}
    said, lines = set(), []
    for a in page.attention:
        reports = next(
            (r for part, words, r in _SAID.get(kind_of(found.about), ()) if part == a.part and words in a.text), ()
        )
        mine = [flagged[k] for k in reports if k in flagged]
        said |= {m.key for m in mine}
        lines.append(replace(a, report=mine[0].title, href=mine[0].href) if mine else a)
    for m in found.flagged:
        if m.key not in said:
            more = f" And {m.flagged - 1} more." if m.flagged > 1 else ""
            lines.append(Attention(m.severity, m.reason + more, report=m.title, href=m.href))
    page.attention = sorted(lines, key=lambda a: SEVERITY_RANK.get(a.severity, 4))
    page.followed = found
    tile = attention_tile(page.attention, page.closed or found.closed)
    if not page.attention and (found.unchecked or found.waiting) and not (page.closed or found.closed):
        tile = replace(tile, foot="Nothing in what was checked", tone=None)
    page.tiles = [tile if t.part == "attention" else t for t in page.tiles]


# -- Whether other clients have the same thing ---------------------------------------------


def _app_ids(snap: TenantSnapshot) -> dict[str, str]:
    """The ID of each app from outside by the name the Apps report has for it, where only one goes by it."""
    ids: dict[str, set[str]] = {}
    for sp in snap.objects("app_consents", "service_principal") or []:
        if sp.get("displayName") and sp.get("appId"):
            ids.setdefault(str(sp["displayName"]), set()).add(str(sp["appId"]).lower())
    return {name: next(iter(found)) for name, found in ids.items() if len(found) == 1}


def _digest(what: str, *values: str) -> str:
    return blake2s("\x1f".join((what, *(v.strip().lower() for v in values))).encode(), digest_size=10).hexdigest()


def _marks(key: str, section: Section, row: list, apps: dict[str, str]) -> list[str]:
    """What a row has that another client could have exactly the same: digests, so nothing else reads as the same."""
    cells = {c: str(v).strip() for c, v in zip(section.columns, row, strict=False)}
    if key == "mailboxes" and section.title == "Forwarding":
        if cells.get("Outside the organisation") != "Yes":
            return []
        return [_digest("sent to", a) for a in set(_ADDRESS.findall(cells.get("Forwards to", "")))]
    if key == "inbox-rules" and section.title == "Rules that send mail elsewhere":
        if cells.get("Outside the organisation") != "Yes":
            return []
        return [_digest("sent to", a) for a in set(_ADDRESS.findall(cells.get("Sends to", "")))]
    if key == "inbox-rules" and section.title == "Rules to check":
        return [_digest("rule", cells["Rule"], cells["What it does"])] if cells.get("What it does") else []
    if key == "apps" and section.title == "Third-party apps with access":
        return [_digest("app", apps[cells["App"]])] if cells.get("App") in apps else []
    if key == "guests" and section.title == "Guest accounts" and "@" in cells.get("Guest", ""):
        return [_digest("guest", cells["Guest"])]
    return []


@dataclass
class Elsewhere:
    clients: list = field(default_factory=list)  # (name, the report there)
    behind: int = 0  # clients whose reports haven't been read for this yet

    def __bool__(self) -> bool:
        return bool(self.clients)


def marks_of(report: DataReport, section: Section, row: list, snap: TenantSnapshot) -> list[str]:
    key = section.part or report.key
    return _marks(key, section, row, _app_ids(snap) if key == "apps" else {})


def guest_marks(addresses: Iterable[str]) -> list[str]:
    """What another client has when one of these addresses is a guest there."""
    return [_digest("guest", a) for a in dict.fromkeys(addresses) if a and "@" in a]


def elsewhere(conn, marks: list[str], tenants: list, opens_on: Callable[[int], Opens], hidden: Callable) -> Elsewhere:
    """Which of ``tenants`` (other clients the reader sees) have one of these too. A client only counts where the reader
    can open the report there that has it."""
    out = Elsewhere()
    if not marks or not tenants:
        return out
    rows, held = Rows(conn, MARKS, [], datetime.now(UTC)), {}
    has, ids = " OR ".join("instr(data, ?)" for _ in marks), [t["id"] for t in tenants]
    for r in conn.execute(
        f"SELECT tenant_id, fingerprint, CASE WHEN {has} THEN data END AS data FROM summary_cache WHERE kind = ?"
        f" AND tenant_id IN ({','.join('?' * len(ids))})",
        (*marks, MARKS, *ids),
    ):
        rows.stored[r["tenant_id"]] = (r["fingerprint"], "")
        held[r["tenant_id"]] = json.loads(r["data"]) if r["data"] else {}
    for t in tenants:
        if not rows.current(t):
            out.behind += 1
            continue
        found = {k for m in marks for k in held[t["id"]].get(m, ())}
        if not found:
            continue
        opens, hide = opens_on(t["id"]), hidden(t["id"])
        if mine := _readable(sorted(found), opens, hide):
            out.clients.append((t["name"], f"/tenants/{t['id']}/data/{registry.listed_as(mine[0], hide)}"))
    return out
