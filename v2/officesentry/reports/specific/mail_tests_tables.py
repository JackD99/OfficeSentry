"""Phishing tests by person, month and department: who fell for which, who reports them, who was never sent one, and the
training that followed. The phishing training report has each test and each person's totals."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

from ... import clouds, phishing
from ...devices import iso_day, parse_ts
from ...permission_batch import waiting_text
from ...snapshot import TenantSnapshot
from ...values import as_text
from ..data_reports import DataReport, Section
from ..phishing_training import FAILED, NOT_COLLECTED, UNLICENSED
from ..registry import source
from .mail_tables import ADMIN, BOTH, NOT_KNOWN, _Known

LEFT = "Left"


@source(
    "phishing-test-people",
    "Phishing tests, by person and by month",
    "Who fell for or reported each phishing test, how each month and department did, and the training given.",
    (phishing.COLLECTOR, "users", "user_details", "admin_roles"),
    needs=BOTH,
)
def phishing_test_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := clouds.missing(clouds.of(snap.tenant), phishing.COLLECTOR):
        out.unavailable = why
        return
    status = phishing.status(snap)
    if status is None:
        out.unavailable = NOT_COLLECTED
        return
    state = status.get("state")
    if state != "read":
        waiting = waiting_text(snap.tenant["name"], [phishing.PERMISSION])
        out.unavailable = {"waiting": waiting, "unlicensed": UNLICENSED}.get(state, FAILED)
        return
    known, ran, people = _Known(snap), phishing.simulations(snap), phishing.people(snap)
    who = {p.id.lower(): p for p in people}
    unread = [s for s in ran if not isinstance(s.get("people"), int)]
    older = status["total"] - len(ran) if isinstance(status.get("total"), int) else 0
    if unread:
        out.notes.append("The results of some tests couldn't be read, so people who fell for one may be missing.")
    if older > 0:
        out.notes.append(f"Only the newest {phishing.NEWEST} tests of the year are read, so older ones aren't counted.")
    results = snap.objects(phishing.COLLECTOR, "phishing_result") or []
    known.departments = known.departments or {}
    out.sections = [
        _each(known, ran, who, results),
        _by_month(ran),
        _by_department(known, people, results),
        _last_tested(known, ran, results, whole=not unread and older <= 0),
        _training(known, people, status.get(phishing.TRAINING) == "read"),
    ]
    if status.get(phishing.TRAINING) != "read":
        out.notes.append("The training people were given couldn't be read.")


def _user(known: _Known, *names) -> dict | None:
    return next((u for n in names if n and (u := known.users.get(n) or known.names.person(n)[1])), None)


def _department(known: _Known, user: dict | None) -> str:
    return known.department(user) if known.snap.has("user_details") else NOT_KNOWN


def _each(known: _Known, ran: list[dict], who: dict, results: list[dict]) -> Section:
    table = Section(
        "What people did in each test",
        ["Person", "Department", "Account", "Test", "Sent", "Fell for it", "Fell on", "Clicked", "Reported"]
        + ["Admin", "Admin roles"],
        intro="Everybody who clicked, fell for or reported a test. Fell for it is going further than the click, such "
        "as typing a password.",
        empty="Nobody clicked, fell for or reported a test.",
        needs=(phishing.COLLECTOR, "users"),
        about=("Person", "Test"),
        optional=("Admin", "Admin roles"),
    )
    tests = {s["_id"]: s for s in ran}
    rows = [r for r in results if r.get("simulation") in tests]
    rows.sort(
        key=lambda r: (as_text(tests[r["simulation"]].get("launched")), r.get("compromised") is True), reverse=True
    )
    for r in rows:
        did = [r.get(k) is True for k in ("compromised", "clicked", "reported")]
        if not any(did):
            continue
        test = tests[r["simulation"]]
        user = _user(known, r.get("userId"), r.get("email"))
        person = who.get((as_text(r.get("userId")) or as_text(r.get("email"))).lower())
        table.add(
            [
                person.label if person else as_text(r.get("email")) or as_text(r.get("name")),
                _department(known, user),
                known.account(user),
                as_text(test.get("name")) or "Unnamed simulation",
                iso_day(test.get("launched")),
                did[0],
                iso_day(r.get("compromisedAt")),
                did[1],
                did[2],
                known.admin(user),
                known.admin_roles(user),
            ],
            "medium" if did[0] else None,
            person=user["_id"] if user else None,
        )
    known.mark(table, ADMIN | {"users": ("Account",), "user_details": ("Department",)})
    return table


def _share(part: int, whole: int) -> str:
    share = phishing.share(part, whole)
    return "" if share is None else f"{share:g}%"


def _by_month(ran: list[dict]) -> Section:
    table = Section(
        "Results by month",
        ["Month", "Tests", "Emails sent", "Fell for it", "Share who fell", "Reported", "Share who reported"],
        intro="By the month each test was sent. Tests whose results couldn't be read are left out.",
        empty="No phishing tests in the last 12 months.",
        needs=(phishing.COLLECTOR,),
    )
    months: dict[str, Counter] = defaultdict(Counter)
    for s in ran:
        if isinstance(s.get("people"), int):
            counts = {k: s.get(k) or 0 for k in ("people", "compromised", "reported")}
            months[iso_day(s["launched"])[:7]].update(tests=1, **counts)
    for month, n in sorted(months.items(), reverse=True):
        fell, reported = n["compromised"], n["reported"]
        shares = _share(fell, n["people"]), _share(reported, n["people"])
        table.add([month, n["tests"], n["people"], fell, shares[0], reported, shares[1]])
    return table


def _by_department(known: _Known, people: list[phishing.Person], results: list[dict]) -> Section:
    table = Section(
        "Results by department",
        ["Department", "People tested", "Fell for one", "Share who fell", "Reported one", "Share who reported"],
        intro="People who still work here, by the department on their account.",
        empty="Nobody who works here now has been tested.",
        needs=(phishing.COLLECTOR, "users", "user_details"),
    )
    found: dict[str, Counter] = defaultdict(Counter)
    for p in people:
        if p.sent and not p.left:
            department = _department(known, _user(known, p.id, p.email)) or "No department"
            found[department].update(people=1, fell=int(p.fell > 0), reported=int(p.reported > 0))
    for department, n in sorted(found.items(), key=lambda d: (-d[1]["fell"] / d[1]["people"], d[0].lower())):
        fell, reported = n["fell"], n["reported"]
        table.add([department, n["people"], fell, _share(fell, n["people"]), reported, _share(reported, n["people"])])
    known.mark(table, {"user_details": ("Department",)})
    return table


def _last_tested(known: _Known, ran: list[dict], results: list[dict], whole: bool) -> Section:
    table = Section(
        "When each person was last tested",
        ["Person", "Department", "Account created", "Tests", "Last test", "Never tested", "Reported one", "Admin"],
        intro="Everybody with a licence who can sign in, and the tests of the last 12 months.",
        empty="No licensed people were found.",
        needs=(phishing.COLLECTOR, "users"),
        about=("Person",),
        optional=("Admin",),
    )
    sent = {s["_id"]: iso_day(s["launched"]) for s in ran}
    mine: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        if (user := _user(known, r.get("userId"), r.get("email"))) and r.get("simulation") in sent:
            mine[user["_id"]].append(r)
    for user in sorted(known.users.values(), key=lambda u: as_text(u.get("userPrincipalName")).lower()):
        if not phishing._is_staff(user):
            continue
        got = mine.get(user["_id"], [])
        table.add(
            [
                user.get("userPrincipalName"),
                _department(known, user),
                iso_day(user.get("createdDateTime")),
                len(got),
                max((sent[r["simulation"]] for r in got), default=""),
                "No" if got else "Yes" if whole else NOT_KNOWN,
                "Yes" if any(r.get("reported") is True for r in got) else "No" if got and whole else
                NOT_KNOWN if got or not whole else "Never tested",
                known.admin(user),
            ],
            person=user["_id"],
        )  # fmt: skip
    known.mark(table, {"admin_roles": ("Admin",), "user_details": ("Department",)})
    return table


def _training(known: _Known, people: list[phishing.Person], read: bool) -> Section:
    table = Section(
        "Training given",
        ["Person", "Department", "Training", "Status", "Given on", "Finished on", "Days taken", "Account"],
        intro="Training people were given after a phishing test.",
        empty="No training has been given." if read else "Not known: the training list couldn't be read.",
        needs=(phishing.COLLECTOR, "users"),
        about=("Person", "Training"),
    )
    rows = [(p, t) for p in people for t in p.trainings]
    for p, t in sorted(rows, key=lambda r: (iso_day(r[1].get("assigned")), r[0].label.lower()), reverse=True):
        given, done = parse_ts(t.get("assigned")), parse_ts(t.get("completed"))
        finished = t.get("status") == phishing.DONE
        user = _user(known, p.id, p.email)
        table.add(
            [
                p.label,
                _department(known, user),
                as_text(t.get("name")) or "Unnamed training",
                phishing.TRAINING_STATUS.get(t.get("status"), NOT_KNOWN),
                iso_day(t.get("assigned")),
                iso_day(t.get("completed")) if finished else "",
                max((done - given).days, 0) if finished and given and done else "",
                LEFT if p.left else "Active",
            ],
            person=user["_id"] if user else None,
        )
    known.mark(table, {"user_details": ("Department",)})
    return table
