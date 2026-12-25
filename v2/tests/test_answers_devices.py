"""What the device and app reports say under their titles (``reports.answers_devices``): from tables made here for what
each sentence can say, and from collected data for how they're wired to their reports."""

import re
from datetime import UTC, date, datetime, timedelta

import pytest

from officesentry import azure_view, enrolment, laptops, store
from officesentry.reports import (
    agents,
    answers,
    answers_devices,
    answers_tenant,
    autopilot,
    azure_backup,
    data_reports,
    installed_apps,
    intune_policies,
    laptop_protection,
    laptop_replacement,
    software_weaknesses,
    unused_apps,
    views,
)
from officesentry.reports.data_reports import Section
from officesentry.reports.matters import GLOBAL_ADMIN, HAS_LEFT, Matters
from tests.seed import seed_tenant
from tests.test_answers import rows_of

NOW = datetime(2026, 12, 24, 9, tzinfo=UTC)
SINCE = date(2026, 11, 24)
PEOPLE = Matters(
    marks={"u1": GLOBAL_ADMIN, "u2": GLOBAL_ADMIN, "u3": HAS_LEFT},
    names={"u1": "Ann", "u2": "Ben", "u3": "Cat", "u4": "Dan"},
)


COUNTED = re.compile(r"(?:(?:none of the|all|the) )?(\d[\d,]*)(?! (?:more|fewer))\b", re.IGNORECASE)


def assert_opens(made) -> None:
    """Every number in the answer opens exactly the rows it counts, and anything named opens its own row. A sum of
    money opens the rows it's made from, and "2 more Business Premium" the licence's row, which has the number."""
    for part in (*made.answer.first, *made.answer.then):
        if not part.rows:
            assert not re.search(r"\d+ (computer|device|account|people|person|app|licence)", part.text), part.text
            continue
        view, _ = views.part_view(made, part)
        whole = sum(len(s.rows) for s in made.sections if s.title in {r.table for r in part.rows})
        opened = rows_of(made, view.query()) if view.query() else whole
        if re.match(r"[£$€]", part.text):
            assert opened, part.text
            continue
        counted = COUNTED.match(part.text)
        both = part.text.lower().startswith(("both ", "neither "))
        assert opened == (int(counted[1].replace(",", "")) if counted else 2 if both else 1), (part.text, opened)


class Snap:
    """The part of a snapshot a sentence reads itself: the accounts."""

    as_of = None

    def __init__(self, users=()):
        self.users, self.memo = list(users), {}

    def objects(self, collector, kind):
        return self.users


def table(title: str, columns: str, *rows, **more) -> Section:
    """A table from ``(cells, key, flag, person)`` rows, each but the cells left out when not needed."""
    made = Section(title, columns.split("|"), **more)
    for cells, key, flag, person in ((*row, None, None, None)[:4] for row in rows):
        made.add(list(cells), flag, key=key, person=person)
    return made


def report(key: str, *sections: Section, facts=None, **more):
    return data_reports.DataReport(key, key, "", {"id": 1}, NOW, list(sections), facts=facts or {}, **more)


def say(now, old=None, *, matters=PEOPLE, decided=None, whole=True, users=(), snap=None) -> str:
    """What a report says, once every number in it is known to open the rows it counts."""
    opens = data_reports.everything if matters else None
    asked = answers.Asked(now, old, SINCE, matters, decided or {}, whole, opens)
    now.answer = answers.ANSWERS[now.key](asked, snap or Snap(users)) or None
    if not now.answer:
        return ""
    assert_opens(now)
    return now.answer.text


# -- Laptop protection ----------------------------------------------------------------------------------------------


def laptops_now(*states, notes=(), threats=()):
    """Computers as (state, whether antivirus is off, whose), called PC-1 and on."""
    every = table(
        laptop_protection.EVERY,
        "Computer|User|Protection",
        *(((f"PC-{i}", who, state), f"d{i}", None, who) for i, (state, _, who) in enumerate(states, 1)),
    )
    found = table(laptop_protection.FOUND, "Computer|What happened", *((t,) for t in threats))
    facts = {f"d{i}": {"state": s, "off": off} for i, (s, off, _) in enumerate(states, 1)}
    return report("laptop-protection", found, every, facts=facts, notes=list(notes))


WRONG = laptop_protection.ATTENTION[0]
OK = (laptops.PROTECTED, False, "u4")


def test_laptop_protection():
    then = laptops_now((WRONG, True, "u1"), (WRONG, False, "u4"), OK, (WRONG, False, "u4"), OK)
    now = lambda: laptops_now((WRONG, True, "u1"), OK, (WRONG, True, "u4"), (WRONG, False, "u4"), OK)  # noqa: E731
    since = "Since 24 November, antivirus has been switched off on one computer and one is protected again."
    assert (
        say(now(), then)
        == f"Of the 3 computers that need attention, one belongs to Ann, a Global Administrator. {since}"
    )
    assert say(now(), then, matters=None) == since  # a copy that's sent names nobody
    assert (
        say(now(), then, matters=Matters(names=PEOPLE.names)) == since
    )  # nor does it for whoever can't open who they are
    clean = laptops_now(OK, OK, notes=["3 Macs aren't covered here."])
    assert say(clean) == "Both Windows computers are protected. The 3 Macs can't be checked."
    assert not say(laptops_now(OK, OK), whole=False)
    threat = laptops_now(OK, OK, threats=[("PC-1", laptop_protection.OPEN[0])])
    assert say(threat) == "One threat still needs dealing with, on PC-1."
    assert say(threat, matters=None) == "One threat still needs dealing with, on one computer."


# -- Software weaknesses --------------------------------------------------------------------------------------------


def weak(software, devices, total=100, cut=False):
    """Software as (name, weaknesses closed, known attack), and how many attacks each device is open to and whose."""
    return report(
        "software-weaknesses",
        table(software_weaknesses.UPDATES, "Software", *(((name,), name) for name, *_ in software)),
        table(
            software_weaknesses.DEVICES,
            "Device|With a known attack",
            *(((f"PC-{i}", n), f"d{i}", None, who) for i, (n, who) in enumerate(devices)),
        ),
        facts={
            "software": {n: {"name": n, "fixes": f, "attack": a, "component": False} for n, f, a in software},
            "total": total,
            "cut": cut,
            "devices": {f"d{i}": "" for i in range(len(devices))},
        },
    )


def test_software_weaknesses():
    # One is open to none, and Defender knows nothing of another: neither is one of the 6.
    devices = [(2, "u1"), (1, "u3"), *[(1, "u4")] * 4, (0, "u4"), (software_weaknesses.NOT_KNOWN, "u1")]
    software = [("Microsoft Windows 11", 40, True), ("Zoom", 30, False)]
    first = "Updating Windows 11 would close 40% of the known weaknesses."
    whose = (
        "Of the 6 devices open to a known attack, one belongs to Ann, a Global Administrator and one to Cat, "
        "who has left."
    )
    assert say(weak(software, devices)) == f"{first} {whose}"
    assert say(weak(software, devices), matters=None) == first
    decided = {f"{answers_devices.ATTACK}|Microsoft Windows 11": ""}
    assert say(weak(software, devices), decided=decided).startswith("Updating Zoom would close 30%")
    assert say(weak(software, devices, cut=True)) == whose  # a share of part of the list isn't a share of it all
    then = weak([("Microsoft Windows 11", 40, False), ("Zoom", 30, False)], devices)
    since = "Since 24 November, Microsoft Windows 11 has a known attack."
    assert say(weak(software, devices), then, matters=None) == f"{first} {since}"
    assert say(weak([], [(0, "u4")] * 3, total=0)) == "Defender found no known weaknesses on all 3 devices."
    assert not say(weak([], [(0, "u4")] * 3, total=0), whole=False)


# -- Apps -----------------------------------------------------------------------------------------------------------


def test_installed_apps():
    def made(*remote, cut=False):
        rows = [((a, "Windows", 3), (a, "Windows")) for a in remote]
        apps = table(installed_apps.APPS, "App", *(((a,), a) for a in ("Chrome", "Zoom", "AnyDesk")))
        tools = table(installed_apps.REMOTE, "App|Platform|Devices", *rows)
        return report("installed-apps", tools, apps, facts={"cut": cut})

    assert say(made()) == "None of the 3 apps lets someone control a computer from elsewhere."
    assert not say(made(cut=True)) and not say(made(), whole=False)
    text = say(made("AnyDesk", "VNC"), made("VNC"))
    assert text == (
        "AnyDesk and VNC let someone control a computer from elsewhere. AnyDesk has appeared since 24 November."
    )
    assert say(made("AnyDesk", "VNC", "Ammyy")).startswith("3 apps let someone")


def test_unused_apps_and_what_they_still_reach():
    def made(*apps):
        rows = [((n, "Yes", activity, perms), n, flag) for n, activity, perms, flag in apps]
        return report("unused-apps", table(unused_apps.APPS, "App|Enabled|Activity|Application permissions", *rows))

    idle = next(iter(unused_apps.UNUSED))
    old = ("Sync", idle, ["Mail.ReadWrite", "User.Read.All"], "medium")
    assert say(made(old, ("Other", "Active", [], None))) == (
        "Sync hasn't been used for over 90 days, and can still reach everyone's mail."
    )
    files = ("Files", idle, ["Files.Read.All"], "medium")
    assert "everyone's files" in say(made(old, files), decided={"Sync": ""})
    assert say(made(("A", "Active", [], None), ("B", "Active", [], None))) == (
        "Both apps that can sign in have been used lately or just added."
    )


def test_apps_with_access(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    tenant = store.get_tenant(db, two_tenants[0])
    made = answers.build(db, tenant, "apps", opens=data_reports.everything)
    if made.answer:
        assert_opens(made)
        assert "since" not in made.answer.text.lower()  # nothing to compare with yet


def test_ai_agents():
    def made(*rows, unread=0):
        rows = [((n, roles), n, "high" if roles else None) for n, roles in rows]
        return report("agents", table(agents.AGENTS, "Agent|Admin roles", *rows), facts={"unread": unread})

    then = made(("Helper", []))
    assert say(made(("Helper", []), ("Fixer", ["User Administrator"])), then) == (
        "“Fixer” has the User Administrator role. “Fixer” has been added since 24 November."
    )
    # Whoever made an agent, an app, a policy or a server named it, perhaps after somebody.
    assert say(made(("Helper", []), ("Fixer", ["User Administrator"])), then, matters=None) == (
        "One agent has the User Administrator role. One agent has been added since 24 November."
    )
    assert say(made(("A", []), ("B", []))).startswith("Neither agent has an admin role")
    assert not say(made(("A", []), ("B", []), unread=1))


# -- Enrolment, policies and replacement ----------------------------------------------------------------------------


def apple(kind, days, invalid=False):
    ends = NOW.date() + timedelta(days=days)
    rows = table(autopilot.APPLE, "What|Expires", ((enrolment.APPLE[kind], ends),))
    link = {"kind": kind, "ends": ends, "days": days, "invalid": invalid}
    return report("autopilot", rows, facts={"apple": [link]})


def test_autopilot_and_enrolment():
    assert say(apple(enrolment.PUSH, 20)) == (
        "The Apple push certificate runs out on 13 January. Intune then stops managing every iPhone, iPad and Mac."
    )
    assert say(apple(enrolment.PUSH, -2)).endswith("ran out on 22 December. Renew it before anything else.")
    assert "is no longer valid, Apple says" in say(apple(enrolment.APPS, 200, invalid=True))
    assert not say(apple(enrolment.PUSH, 200))
    computers = lambda *states: report(  # noqa: E731
        "autopilot", table(autopilot.COMPUTERS, "Computer|State", *(((f"PC-{i}", s),) for i, s in enumerate(states)))
    )
    assert say(computers(enrolment.SET_UP, enrolment.SET_UP)) == "Both Autopilot computers have been set up."
    assert not say(computers(enrolment.SET_UP, "Waiting"))


def policies(names, *, running=None, bare=(), idle=(), paused=(), parts=None):
    rings = [((n, "Quality" if n in paused else "No"), n) for n in ("Pilot", "Everyone")]
    covered = [((p,), None, "medium" if p in bare else None) for p in ("Windows", "iOS")]
    return report(
        "intune-policies",
        table(intune_policies.ATTENTION, "Policy|What to check", *(((n, intune_policies.UNASSIGNED),) for n in idle)),
        table(intune_policies.COVERAGE, "Platform", *covered),
        table(intune_policies.RINGS, "Ring|Paused", *rings),
        table(intune_policies.COMPLIANCE, "Policy", *(((n,), n) for n in names)),
        facts={
            "parts": parts or {"compliance": "read"},
            "running": {"Pilot": "Pilot" not in paused, "Everyone": "Everyone" not in paused},
        },
    )


def test_intune_policies():
    assert say(policies(["A", "B"], bare=["iOS"])) == "No compliance policy reaches the iOS devices enrolled here."
    assert say(policies(["A", "B"], bare=["iOS"], idle=["B"]), decided={"platform:iOS": ""}) == (
        "“B” is given to nobody, so it does nothing."
    )
    assert say(policies(["A", "B"])) == "Both policies are in use, and every platform here has a compliance policy."
    changed = say(policies(["A", "B"], paused=["Pilot"]), policies(["A"]))
    assert changed.endswith("Since 24 November, Pilot has been paused and one policy has been added.")
    assert "“C” has been removed" in say(policies(["A"], idle=["A"]), policies(["A", "C"]))
    assert "“" not in say(policies(["A"], idle=["A"]), policies(["A", "C"]), matters=None)
    # A part that couldn't be read then can't be compared with now.
    assert "Since" not in say(policies(["A", "B"]), policies(["A"], parts={"compliance": "failed"}))


def test_laptops_to_replace():
    def made(*rows):
        facts = {
            f"d{i}": {"when": w, "problems": p, "too_old": old, "model": m, "person": who}
            for i, (w, p, old, m, who) in enumerate(rows)
        }
        return report(
            "laptop-replacement",
            table(laptop_replacement.PLAN, "Laptop", *(((f"PC-{k}",), k) for k in facts)),
            facts=facts,
        )

    slow = (laptops.NOW, [laptops.SLOW], False, "Latitude", "u4")
    worst = (laptops.NOW, [laptops.CRASHING, laptops.FULL], True, "ThinkPad", "u1")
    assert say(made(slow, worst)) == "Start with Ann's ThinkPad: it can't run Windows 11 and keeps crashing."
    assert say(made(slow, worst), matters=None).startswith("Start with the ThinkPad: it")
    assert not say(made(worst, worst), matters=None)  # which one can't be said without saying whose
    assert say(made(slow, worst), decided={"d1": ""}).startswith("Start with Dan's Latitude: it is slow")
    later = ("Later", [], False, "Latitude", "u4")
    assert say(made(later, later)) == "Neither laptop needs replacing in the next 12 months."


# -- Azure ----------------------------------------------------------------------------------------------------------


def servers(*states):
    return report(
        "azure-backup",
        table(azure_backup.SERVERS, "Server|Backup", *(((f"SRV-{i}", s), f"s{i}") for i, s in enumerate(states))),
    )


def test_azure_backup():
    fine = azure_view.BACKED_UP
    assert say(servers(fine, fine)) and not say(servers(fine, fine), whole=False)
    assert say(servers(azure_view.NONE, fine)) == "SRV-0 has no backup in Azure."
    assert say(servers(azure_view.NONE, fine), matters=None) == "One server has no backup in Azure."
    assert not say(servers(azure_view.NONE, fine), decided={"s0": ""})
    assert say(servers(azure_view.BACKUP_FAILED, fine), servers(fine, fine)) == (
        "Since 24 November, SRV-0 has stopped being backed up."
    )


# -- All of them ----------------------------------------------------------------------------------------------------


HERE = {answers_devices.__name__, answers_tenant.__name__}


@pytest.mark.parametrize("key", [k for k, says in answers.ANSWERS.items() if says.__module__ in HERE])
def test_every_answer_on_collected_data(db, two_tenants, caplog, key):
    """Whatever the reader may open, a sentence is made without an error, every number in it opens its rows, and one
    for a copy that's sent has nobody's name."""
    seed_tenant(db, two_tenants[0])
    tenant = store.get_tenant(db, two_tenants[0])
    users = answers.TenantSnapshot(db, tenant).objects("users", "user")
    for opens in (data_reports.everything, lambda k: k == key, None):
        made = answers.build(db, tenant, key, opens=opens)
        if made.answer:
            assert_opens(made)
            if opens is not data_reports.everything:
                assert GLOBAL_ADMIN not in made.answer.text and HAS_LEFT.lower() not in made.answer.text
            if opens is None:
                assert not [u["displayName"] for u in users if u["displayName"] in made.answer.text]
    assert "failed" not in caplog.text
