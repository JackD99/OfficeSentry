"""Rows for the file and phone entries that are for staff alone: how each person and each number uses the phones, and
shared files whose names look like passwords or keys. ``staff_joined.py`` has the entries.

Each is marked as being about one person (``registry.source``): never a client's own people's, never sent, never for
every client at once, never as it was on an earlier day, and opening one is written in the activity log. Calls about
people are kept for a few months and no longer, and a file's name can hold the password itself.

The same words sort shared files with other telling names (pay, passports, contracts), which anybody who opens Shared
files may see.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

from ... import phone_calls as calls
from ... import phone_numbers as phones
from ...snapshot import TenantSnapshot
from ...text import day
from ..data_reports import DataReport, Section, _date
from ..phone_calls import _cost, _direct_only, _held, _minutes, _money, _sum, _why_not
from ..phone_numbers import _why_not as _no_numbers
from ..registry import source
from ..sharepoint import NOT_KNOWN, _item_cell, _location
from .files_tables import FILES, IDENTITY, People, names, outside, outside_edit, shared, tail

CALLS = "reports.calls"
ABOUT_ONE_PERSON = {"staff_only": True, "across": False, "dated": False, "recorded": True, "kept": False}


# -- Phone calls ---------------------------------------------------------------------------------------


class _Calls:
    """The months whose totals about people are held, or ``report.unavailable`` set."""

    def __init__(self, snap: TenantSnapshot, now: datetime, report: DataReport):
        self.recent: list[str] = []
        if why := _why_not(snap, calls.status(snap)):
            report.unavailable = why
            return
        self.months = {m: rows[""] for m, rows in calls.by_month(snap, calls.MONTH).items() if "" in rows}
        self.people = calls.by_month(snap, calls.PERSON)
        self.recent = _held(self.months, self.people, calls.first_month_kept(snap.conn, snap.tenant["id"], now))
        if not self.recent:
            report.unavailable = "Who made the calls isn't known: no month of calls has been read yet."
            return
        covered = [self.months[m] for m in self.recent]
        self.since = day(f"{self.recent[0]}-01")
        self.traced = not _direct_only(covered)
        self.cost = _cost(covered)
        self.usual = next((c for c, v in self.cost.items() if v), next(iter(self.cost), ""))
        self.whole = not any(m.get("cut") for m in covered)
        self.numbered = self.whole and all(m.get("numbers") for m in covered)  # read against the client's own numbers
        if not self.whole:
            report.notes.append("There were more calls than Office Sentry reads in a month, so some couldn't be read.")


@source(
    "phone-call-people",
    "Phone calls by person",
    "How much each person uses the phone, how often they call abroad, and who has a number and never calls.",
    ("phone_calls", "phone_numbers", "users", "user_details"),
    needs=(CALLS, IDENTITY),
    **ABOUT_ONE_PERSON,
)
def phone_call_people(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    read = _Calls(snap, now, report)
    if not read.recent:
        return
    people = People(snap)
    held: Counter | None = None
    if not _no_numbers(snap, phones.status(snap)):
        held = Counter(
            n.user["_id"].lower()
            for n in phones.numbers(snap)
            if n.user is not None and n.row.get("use") == phones.PERSON
        )
    accounts = {uid.lower(): u for uid, u in people.by_id.items()}
    totals: dict[str, list[dict]] = {}
    for month in read.recent:
        for who, row in read.people.get(month, {}).items():
            totals.setdefault(who, []).append(row)
    others = totals.pop(calls.NOBODY, [])
    table = Section(
        "Phone calls by person",
        [
            "Person",
            "Account",
            "Department",
            "Numbers",
            "Calls made",
            "Calls received",
            "Minutes",
            "Calls abroad",
            "Cost",
        ],
        intro=f"Calls with outside numbers since {read.since}, by everyone who made one or has a number. "
        "Microsoft can take two days to list a call."
        + ("" if read.usual else " Your phone company bills these calls, so Microsoft has no cost for them.")
        + (" Those of auto attendants and call queues aren't here." if others else ""),
        empty="Nobody has a phone number, and nobody made a call.",
        needs=("phone_calls", "phone_numbers", "users"),
        about=("Person",),
        compare=False,
    )

    def told(n) -> object:
        """None is only none when every month was read whole."""
        return n if n or read.whole else NOT_KNOWN

    lines = []
    for uid in totals.keys() | (held or {}).keys():
        rows, user = totals.get(uid, []), accounts.get(uid)
        stored = rows[-1] if rows else {}
        who = (user or {}).get("userPrincipalName") or stored.get("upn") or stored.get("name") or NOT_KNOWN
        abroad = int(_sum(rows, "abroad"))
        cost = _money(_cost(rows), read.usual) if read.usual else NOT_KNOWN if rows else ""
        lines.append(
            (
                (-_sum(rows, "minutes"), str(who).lower()),
                [
                    who,
                    people.account(user) if user else people.status(who),
                    people.department(user),
                    NOT_KNOWN if held is None else held[uid],
                    told(int(_sum(rows, "made"))),
                    told(int(_sum(rows, "received"))),
                    told(_minutes(rows)),
                    told(abroad) if read.traced or not rows else NOT_KNOWN,
                    cost,
                ],
            )
        )
    for _, line in sorted(lines, key=lambda x: x[0]):
        table.add(line)
    tail(report, table, people=people)


@source(
    "phone-number-calls",
    "Calls on each phone number",
    "How many calls each of the client's own phone numbers had, and which had none.",
    ("phone_calls", "phone_numbers", "users"),
    needs=(CALLS, "reports.tenant"),
    **ABOUT_ONE_PERSON,
)
def phone_number_calls(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    read = _Calls(snap, now, report)
    if not read.recent:
        return
    if why := _no_numbers(snap, phones.status(snap)):
        report.unavailable = why
        return
    used, full = calls.by_month(snap, calls.NUMBER), phones.show_full(snap.conn)
    table = Section(
        "Calls on each phone number",
        ["Number", "Calls", "Used for", "Used by", "Provided by", "City", "State"],
        intro=f"Calls in and out since {read.since}."
        + ("" if full else " Numbers are part-hidden on purpose.")
        + " A quiet number may still be needed, for a lift or an alarm: ask before you give it back.",
        empty="No Teams phone numbers.",
        needs=("phone_calls", "phone_numbers"),
        about=("Number",),
        compare=False,
    )

    def had(n: phones.Number) -> int:
        return sum(int(used.get(m, {}).get(n.id, {}).get("calls") or 0) for m in read.recent)

    for count, n in sorted(((had(n), n) for n in phones.numbers(snap)), key=lambda f: -f[0]):
        table.add(
            [
                phones.shown(n.number, full),
                count if count or read.numbered else NOT_KNOWN,
                n.use,
                n.holder,
                n.kind,
                n.row.get("city") or "",
                n.state,
            ]
        )
    tail(report, table)


# -- Files with telling names ------------------------------------------------------------------------------

SITE_MOST, CLIENT_MOST = 10, 100  # names that look like passwords, on one page
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
# As well, "Payroll2026" and "HRPasswords". Tried beside the name as it's written, where "P45" is one word.
_JOINED = re.compile(r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])|(?<=[A-Z])(?=[A-Z][a-z])")
_WORDS = re.compile(r"[^\W_]+")
# Each kind's words, whole and in order. A name says what a file may be, never what's in it.
SECRET = (
    "password", "passwords", "passwd", "pwd", "passcode", "passcodes", "passphrase", "credential", "credentials",
    "logins", "login details", "log in details", "private key", "secret key", "client secret", "api key", "api keys",
    "recovery key", "recovery keys", "bitlocker key", "bitlocker keys", "recovery codes", "backup codes",
)  # fmt: skip
SECRET_FILES = (".kdbx", ".kdb", ".pfx", ".p12", ".pem", ".ppk", ".jks", ".ovpn", ".1pux")
TELLING = {
    "Bank details": (
        "bank details", "bank statement", "bank statements", "sort code", "account number", "credit card",
        "card details",
    ),
    "Pay": (
        "payroll", "payslip", "payslips", "pay slip", "pay slips", "salary", "salaries", "wage", "wages", "p45", "p60",
        "p11d", "bonus", "bonuses", "pay review",
    ),
    "Identity": (
        "passport", "passports", "driving licence", "driving license", "drivers license", "birth certificate", "visa",
        "right to work", "national insurance", "social security", "dbs",
    ),
    "Health": ("medical", "sick note", "sick notes", "fit note", "fit notes", "sickness", "occupational health"),
    "Staff matters": (
        "disciplinary", "grievance", "redundancy", "dismissal", "settlement agreement", "appraisal", "appraisals",
    ),
    "Contracts": ("contract", "contracts", "nda", "ndas", "non disclosure", "tender", "tenders"),
}  # fmt: skip


def _spoken(name: str) -> str:
    """A file's name as words with a space either side of each: "HR_PayrollMay.xlsx" is " hr payroll may xlsx ".
    One with a number or capitals run together is there twice, the second time with those apart."""
    parted = _CAMEL.sub(" ", name)
    return " | ".join(
        f" {' '.join(_WORDS.findall(text))} ".casefold() for text in dict.fromkeys((parted, _JOINED.sub(" ", parted)))
    )


def _word_in(name: str, words: tuple[str, ...]) -> str:
    said = _spoken(name)
    return next((w for w in words if f" {w} " in said), "")


def looks_secret(name) -> str:
    """The word or ending that makes a file's name look like a password's or a key's, or ""."""
    if not isinstance(name, str):
        return ""
    lower = name.casefold()
    return _word_in(name, SECRET) or next((e for e in SECRET_FILES if lower.endswith(e)), "")


def telling(name) -> tuple[str, str]:
    """What else a file's name says it may be, and the word that says so."""
    if isinstance(name, str):
        for kind, words in TELLING.items():
            if word := _word_in(name, words):
                return kind, word
    return "", ""


def _opened_to(item: dict) -> object:
    if item.get("exposure") == "anyone":
        return "Anyone with the link"
    return names(list(item.get("externalPeople") or []))


@source(
    "telling-names",
    "Shared outside, with telling names",
    "Files shared outside whose names look like pay, passports, contracts or other private papers.",
    ("shared_files",),
    needs=(FILES,),
)
def telling_names(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    items = shared(snap, now, report)
    if items is None:
        return
    table = Section(
        "Shared outside, with telling names",
        ["File or folder", "May be", "Word in its name", "Location", "Open to", "They can edit", "Shared by", "Shared"],
        intro="A name is a hint, not proof: open the file before you act. Only English words are looked for. Names "
        "that look like passwords or keys are listed separately, for staff.",
        empty="Nothing shared outside has a name like these.",
        needs=("shared_files",),
        about=("File or folder", "Location"),
        compare=False,
    )
    for i in sorted(items, key=lambda i: str(i.get("sharedAt") or ""), reverse=True):
        kind, word = telling(i.get("name"))
        if kind and outside(i) and not looks_secret(i.get("name")):
            table.add(
                [
                    _item_cell(i),
                    kind,
                    word,
                    _location(i),
                    _opened_to(i),
                    "Yes" if outside_edit(i, now) else "No",
                    i.get("sharedBy") or NOT_KNOWN,
                    _date(i.get("sharedAt")) or NOT_KNOWN,
                ],
                "medium" if i.get("exposure") == "anyone" else None,
            )
    tail(report, table)


@source(
    "secret-names",
    "Shared outside, named like passwords or keys",
    "Files shared outside whose names look like passwords, sign-in details or keys.",
    ("shared_files",),
    needs=(FILES,),
    **ABOUT_ONE_PERSON,
)
def secret_names(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    items = shared(snap, now, report)
    if items is None:
        return
    table = Section(
        "Shared outside, named like passwords or keys",
        ["File or folder", "Why it's here", "Location", "Open to", "They can edit", "Shared by", "Shared"],
        intro="A name is a hint, not proof. If it does hold a password, stop sharing it and change the password: "
        "somebody may already have it. Only English words are looked for.",
        empty="Nothing shared outside has a name like a password or a key.",
        needs=("shared_files",),
        about=("File or folder", "Location"),
        compare=False,
    )
    found = [(i, why) for i in items if outside(i) and (why := looks_secret(i.get("name")))]
    found.sort(key=lambda f: str(f[0].get("sharedAt") or ""), reverse=True)
    found.sort(key=lambda f: f[0].get("exposure") != "anyone")
    each: Counter = Counter()
    for i, why in found:
        place = _location(i) if i.get("personal") else i.get("siteUrl") or i.get("site")
        each[place] += 1
        if each[place] > SITE_MOST or len(table.rows) >= CLIENT_MOST:
            continue
        table.add(
            [
                _item_cell(i),
                f"Ends in {why}" if why.startswith(".") else f"Says “{why}”",
                _location(i),
                _opened_to(i),
                "Yes" if outside_edit(i, now) else "No",
                i.get("sharedBy") or NOT_KNOWN,
                _date(i.get("sharedAt")) or NOT_KNOWN,
            ],
            "high" if i.get("exposure") == "anyone" else "medium",
        )
    if len(found) > len(table.rows):
        report.notes.append(
            f"{len(found):,} files have names like these. This lists {len(table.rows):,}: at most {SITE_MOST} for each "
            f"site and {CLIENT_MOST} in all."
        )
    tail(report, table)
