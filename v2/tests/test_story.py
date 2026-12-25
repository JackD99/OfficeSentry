"""The story of one row (``reports/story.py``, ``web/story.py``): how long it has been like this, a policy's last 12
months, who got in while it was off, what came before and after, a day's other events and whose network it was, each
only for someone who can open the reports it's from."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import events, networks, store
from officesentry.reports import data_reports, rows, scheme_export, schemes, story, views
from officesentry.reports import schemes_cyber_essentials as _ce  # noqa: F401
from officesentry.web import graphs as graph_pages
from officesentry.web import story as pages
from tests import adminactivitydata as ad
from tests import devicedata as dd
from tests import graphdata as gd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_answers import BAD, device
from tests.test_graphs import with_role
from tests.test_happenings import NOW, _ca, _state, ago, run, signin, snapshot
from tests.test_happenings import history as _history

LEGACY = {
    "displayName": "Block old sign-ins",
    "state": "enabled",
    "conditions": {
        "users": {"includeUsers": ["All"], "excludeUsers": ["u-cat"]},
        "applications": {"includeApplications": ["All"]},
        "clientAppTypes": ["exchangeActiveSync", "other"],
    },
    "grantControls": {"operator": "OR", "builtInControls": ["block"]},
}
OFF, REPORT = {"state": "disabled"}, {"state": "enabledForReportingButNotEnforced"}


def night(db, tenant_id: int, at: datetime, **policies) -> int:
    found = {key: LEGACY | more for key, more in policies.items()}
    defaults = {"security_defaults": {"isEnabled": False}}
    run_id = run(db, tenant_id, "conditional_access", at, ca_policy=found, security_defaults=defaults)
    store.add_metric(db, run_id, tenant_id, "ca.policies_total", len(found))
    return run_id


def past(db, tenant_id: int, key: str = "p1", until: datetime = NOW, logged=None) -> story.Past:
    return story.policies(snapshot(db, tenant_id), [key], until, logged or {})[key]


# -- How long ------------------------------------------------------------------------------------------------------


def _device(db, tenant_id: int, at: datetime, state: str | None, **more) -> int:
    held = {"d1": {"complianceState": state, **more}} if state else {}
    return run(db, tenant_id, "devices", at, managed_device={"other": {"complianceState": "compliant"}, **held})


def _compliance(db, tenant_id: int, until: datetime = NOW) -> story.Past:
    return story.past(db, tenant_id, "devices", "managed_device", "d1", story._one(story._compliance), until=until)


def test_a_change_is_dated_by_the_two_reads_it_was_between(db, two_tenants):
    alpha, bravo = two_tenants
    for days, state in ((9, "noncompliant"), (8, "compliant"), (7, "compliant"), (6, "noncompliant"), (5, "unknown")):
        _device(db, alpha, ago(days), state)
    _device(db, alpha, ago(4), "noncompliant")
    found = _compliance(db, alpha)
    said = story._how_long("Compliance", found, NOW)
    assert said.words == "Not compliant since 3 Oct 2026 (6 days)"
    assert said.note.startswith(
        "Compliant before that. It changed between 2 and 3 Oct 2026. It was also like this from 30 Sep to 1 Oct 2026."
    )
    assert "Read on 2 of the 7 days since." in said.note  # the night it was unknown says nothing
    assert _compliance(db, bravo).spells == []


def test_what_was_there_from_the_first_read_may_be_older(db, two_tenants):
    alpha, _ = two_tenants
    for days in range(3, -1, -1):
        _device(db, alpha, ago(days), "noncompliant")
    said = story._how_long("Compliance", _compliance(db, alpha), NOW)
    assert said.words == "Not compliant since 6 Oct 2026 or earlier (at least 3 days)"
    assert said.note == "It was already like this when Office Sentry first looked."
    today = story._how_long("Compliance", _compliance(db, alpha, until=ago(2.9)), ago(2.9))
    assert today.words == "Not compliant since 6 Oct 2026 or earlier"  # not "at least less than a day"


def test_a_read_that_wasnt_whole_doesnt_say_something_had_gone(db, two_tenants):
    alpha, _ = two_tenants
    _device(db, alpha, ago(4), "noncompliant")
    partial = _device(db, alpha, ago(3), None)
    db.execute("UPDATE runs SET status = 'partial' WHERE id = ?", (partial,))
    run(db, alpha, "devices", ago(2))  # none of any kind: devices couldn't be read
    _device(db, alpha, ago(1), "noncompliant")
    assert [s.state for s in _compliance(db, alpha).spells] == ["Not compliant"]
    _device(db, alpha, ago(0.5), None)  # a whole read without it, though: it had gone
    _device(db, alpha, ago(0.2), "noncompliant")
    assert [s.state for s in _compliance(db, alpha).spells] == ["Not compliant", story.GONE, "Not compliant"]
    assert len(_compliance(db, alpha, until=ago(1.5)).spells) == 1  # as it stood that day


# -- A policy's last 12 months ---------------------------------------------------------------------------------------


def _a_policys_year(db, tenant_id: int) -> None:
    for days in range(40, -1, -1):
        state = REPORT if days > 30 else OFF if 10 >= days > 6 else {}
        night(db, tenant_id, ago(days), p1=state)
    change = "Update conditional access policy"
    _history(
        db,
        tenant_id,
        audits=[
            _ca("e1", ago(10.6), change, "p1", _state("disabled", "enabled")),
            _ca("e2", ago(6.4), change, "p1", _state("enabled", "disabled")),
        ],
    )


def test_a_year_says_when_it_was_on_and_except_when(db, two_tenants):
    alpha, _ = two_tenants
    _a_policys_year(db, alpha)
    snap = snapshot(db, alpha)
    assert story.in_place(past(db, alpha), NOW) == "On since 9 Sep 2026, except some or all of 28 Sep to 3 Oct 2026"
    logged = story.logged(snap, lambda key: True, NOW)
    exact = "On since 9 Sep 2026, except 29 Sep to 3 Oct 2026"
    assert story.in_place(past(db, alpha, logged=logged), NOW) == exact
    # Who can't open Admin activity gets what the nightly reads say, and so does a copy that's sent.
    assert story.logged(snap, lambda key: key != "admin-activity", NOW) == {} == story.logged(snap, None, NOW)


@pytest.mark.parametrize(
    ("states", "words"),
    [
        (((5, {}), (4, {})), "On since our records began, 4 Oct 2026"),
        (((400, {}), (1, {})), "On for all of the last 12 months"),
        (((5, {}), (4, OFF)), "Off since 5 Oct 2026, on before that"),
        (((5, OFF), (4, REPORT)), "Report-only since 5 Oct 2026"),
        (((60, {}), (59, OFF), (5, {})), "On since 4 Oct 2026 or earlier"),  # off for too long for an "except"
        (
            ((9, {}), (8, OFF), (7, {}), (6, OFF), (5, {}), (4, OFF), (3, {})),
            "On since our records began, 30 Sep 2026, except 3 times, the last some or all of 4 to 6 Oct 2026",
        ),
    ],
)
def test_a_year_in_words(db, two_tenants, states, words):
    for days, state in states:
        night(db, two_tenants[0], ago(days), p1=state)
    assert story.in_place(past(db, two_tenants[0]), NOW) == words


def test_a_policy_added_since_isnt_said_to_have_been_on_from_the_start(db, two_tenants):
    alpha, _ = two_tenants
    night(db, alpha, ago(5))  # none at all, which the count confirms
    night(db, alpha, ago(4), p1={})
    assert story.in_place(past(db, alpha), NOW) == "On since 5 Oct 2026"
    assert 'class="on"' in story.bar(past(db, alpha), NOW)


def test_the_strip_draws_what_wasnt_read_as_that(db, two_tenants):
    alpha, _ = two_tenants
    for days in (20, 19, 9, 8):
        night(db, alpha, ago(days), p1={})
    drawn = re.findall(r'class="(\w+)" x="([\d.]+)" y="0" width="([\d.]+)"', story.bar(past(db, alpha), NOW))
    assert drawn == [
        ("unread", "0.0", "345.0"),
        ("on", "345.0", "20.0"),
        ("unread", "346.0", "10.0"),
        ("unread", "357.0", "8.0"),
    ]


# -- Who got in ----------------------------------------------------------------------------------------------------


@pytest.fixture
def off(app, db, two_tenants):
    """The policy that blocks old sign-ins was off from 10.6 to 6.4 days ago, and Ann and Cat got in with one."""
    alpha, _ = two_tenants
    now = datetime.now(UTC).replace(microsecond=0)
    back = lambda days: now - timedelta(days=days)  # noqa: E731
    for days in range(20, -1, -1):
        night(db, alpha, back(days), p1=OFF if 10 >= days > 6 else {})
    imap = {"clientAppUsed": "IMAP4", "autonomousSystemNumber": 64498}
    people = {f"u-{n}": {"userPrincipalName": f"{n}@x.com", "userType": "Member"} for n in ("ann", "bob", "cat")}
    run(db, alpha, "users", back(0.1), user=people)
    run(db, alpha, "admin_roles", back(0.1), role_assignment={})
    signed = [
        signin(1, back(9), "ann", "GB") | imap,
        signin(2, back(8), "ann", "GB") | imap,
        signin(3, back(8), "cat", "GB") | imap,  # the policy leaves Cat out
        signin(4, back(8), "bob", "GB", 50126) | imap,  # didn't get in
        signin(5, back(8), "bob", "GB"),  # not an old protocol
        signin(6, back(3), "bob", "GB") | imap,  # it was back on
    ]
    base, key = events.root(db), events.tenant_key(db, alpha, create=True)
    events.add_signins(base, key, signed)
    change = "Update conditional access policy"
    changes = [("e1", 10.6, "disabled", "enabled"), ("e2", 6.4, "enabled", "disabled")]
    log = [_ca(n, back(days), change, "p1", _state(new, old)) for n, days, new, old in changes]
    events.add_audits(base, key, log)
    for source in ("signins", "audits"):
        lo, hi = int(back(100).timestamp()), int(now.timestamp())
        events.save_coverage(db, alpha, events.Coverage(source, lo, hi))
    db.commit()
    return store.get_tenant(db, alpha)


def _was_off(db, tenant, opens) -> pages.Off:
    snap, now = snapshot(db, tenant["id"]), datetime.now(UTC)
    found = past(db, tenant["id"], until=now, logged=story.logged(snap, opens, now))
    gaps = story.ended(found, now - story.YEAR)
    assert len(gaps) == 1
    return pages._gap(snap, opens, now, "p1", found, gaps[0])


def test_who_got_in_while_a_policy_was_off(db, off):
    said = _was_off(db, off, lambda key: True)
    assert said.words.startswith("Off from ") and said.words.endswith("(4 days). It's back on.")
    assert said.by == "Turned off by admin@x.com, back on by admin@x.com."
    assert said.got_in == "One person it covers signed in twice with an old protocol meanwhile."
    assert said.people == ["ann@x.com: twice, IMAP4"] and not said.note


def test_who_got_in_needs_the_report_that_lists_them(db, off):
    said = _was_off(db, off, lambda key: key != "legacy-auth")
    assert said.words and not (said.got_in or said.people or said.note)
    nightly = _was_off(db, off, lambda key: key != "admin-activity")
    assert "some or all of" in nightly.words and not nightly.by  # no names from a report that's closed
    assert nightly.people == ["ann@x.com: twice, IMAP4"]


@pytest.mark.parametrize("each", [True, False])
def test_who_got_in_without_mfa_is_named_only_to_who_sees_each_sign_in(db, off, monkeypatch, each):
    monkeypatch.setattr(pages, "can", lambda what, tenant_id: each and what == "reports.activity")
    now = datetime.now(UTC)
    base, key = events.root(db), events.tenant_key(db, off["id"])
    asked = {"authenticationRequirement": "singleFactorAuthentication"}
    events.add_signins(base, key, [signin(7, now - timedelta(days=5), "bob", "GB") | asked])
    policy = LEGACY | {"grantControls": {"operator": "OR", "builtInControls": ["mfa"]}}
    policy["conditions"] = LEGACY["conditions"] | {"clientAppTypes": ["all"]}
    said = pages.Off("")
    pages._who_got_in(
        said, snapshot(db, off["id"]), lambda key: True, policy, now - timedelta(days=5.5), now - timedelta(days=4)
    )
    assert said.got_in == "One person it covers signed in once without being asked for MFA meanwhile."
    assert [p.startswith("bob@x.com: once") for p in said.people] == ([True] if each else [])


def test_a_missing_sign_in_log_isnt_an_all_clear(db, off):
    now = int(datetime.now(UTC).timestamp())
    events.save_coverage(db, off["id"], events.Coverage("signins", now - 86400, now))
    said = _was_off(db, off, lambda key: True)
    assert not said.got_in and said.note == "There's no sign-in log for then, so who signed in isn't known."
    events.save_coverage(db, off["id"], events.Coverage("signins", now - 8 * 86400 - 3600, now))
    said = _was_off(db, off, lambda key: True)
    assert said.note == "Some of the sign-in log for then is missing, so there may be more."


# -- On the page ---------------------------------------------------------------------------------------------------


def _page(client, tenant, key: str, table: str, name: str) -> str:
    url = f"/tenants/{tenant['id']}/data/{key}"
    page = client.get(url).get_data(as_text=True)
    found = re.findall(rf'href="[^"]*row=({table}\.\w+)"[^>]*>([^<]*(?:<wbr>[^<]*)*)</a>', page)
    code = next(c for c, words in found if name in words.replace("<wbr>", ""))
    return client.get(f"{url}?row={code}", headers={"X-Requested-With": "row"}).get_data(as_text=True)


def test_the_team_sees_a_policys_year_and_a_clients_own_people_dont(client, db, off, full_client_portal):
    make_user(db, "boss", all_tenants=True)
    make_user(db, "theirs", role="client", tenants=[off["id"]])
    with_role(db, "narrow", {"reports.security"}, off)
    url = f"/tenants/{off['id']}/data/conditional-access"
    login(client, "boss")
    page = client.get(url).get_data(as_text=True)
    assert story.COLUMN in page and 'class="in-place"' in page and "The policies were read" in page
    panel = _page(client, off, "conditional-access", "policies", "Block old sign-ins")
    assert "ann@<wbr>x.com: twice" in panel or "ann@x.com: twice" in panel
    csv = client.get(f"{url}.csv").get_data(as_text=True)
    assert story.COLUMN in csv and "On since our records began" in csv and "In the strips" not in csv
    client.post("/logout")
    login(client, "theirs")
    theirs = client.get(url)
    assert story.COLUMN not in theirs.get_data(as_text=True)


def test_the_pages_of_a_device_and_a_person_say_how_long(client, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [device(1, **BAD)])
    seed_tenant(db, alpha)
    make_user(db, "boss", all_tenants=True)
    make_user(db, "theirs", role="client", tenants=[alpha])
    with_role(db, "people", {"reports.people"}, {"id": alpha})
    login(client, "boss")
    page = client.get(f"/tenants/{alpha}/devices/m1").get_data(as_text=True)
    assert "How long it's been like this" in page and "Not compliant since" in page and "or earlier" in page
    page = client.get(f"/tenants/{alpha}/users/u1").get_data(as_text=True).partition('class="lasting"')[2]
    assert "Global Administrator" in page and "Held since" in page
    client.post("/logout")
    login(client, "people")  # who can't open the reports about roles or MFA
    page = client.get(f"/tenants/{alpha}/users/u1").get_data(as_text=True)
    assert "Held since" not in page and "MFA set up</dt>" not in page.partition('class="lasting"')[2]
    client.post("/logout")
    login(client, "theirs")
    assert "How long it's been like this" not in client.get(f"/tenants/{alpha}/devices/m1").get_data(as_text=True)


def test_before_and_after_keeps_to_what_the_reader_opens(app, db, off, monkeypatch):
    now = datetime.now(UTC)
    when = f"{now - timedelta(days=8):%Y-%m-%d %H:%M}"
    section = data_reports.Section("Changes", ["When (UTC)", "Who", "IP address"], compare=False)
    section.add([when, "ann@x.com", "192.0.2.10"], person="u-ann")
    rule = {"mailboxId": "u-ann", "mailbox": "ann@x.com", "displayName": "Copy", "isEnabled": True}
    run(db, off["id"], "inbox_rules", now - timedelta(days=9))
    run(db, off["id"], "inbox_rules", now - timedelta(days=8.5), inbox_rule={"other": rule | {"mailboxId": "u-bob"}})
    run(db, off["id"], "inbox_rules", now - timedelta(days=7.5), inbox_rule={"r1": rule})
    monkeypatch.setattr(pages, "is_staff", lambda: True)

    def told(opens) -> pages.Story | None:
        monkeypatch.setattr(pages, "opens_on", lambda tenant_id: opens)
        row = rows.Details("Changes", "changes", "x", report="custom", section=section, cells=section.rows[0])
        with app.test_request_context():
            from flask import g

            g.db = db
            said = pages.shown(off, row)
            g.pop("db")  # the test's own, which the end of the request would close
            return said

    every = told(lambda key: True)
    assert [h.title for h in every.around.meanwhile] == ['Inbox rule "Copy" first seen']
    assert "Of 2 sign-ins, only what stands out is listed." in every.around.looked.checked
    assert every.networks == [("192.0.2.10", "Example Hosting, a hosting company")]
    closed = told(lambda key: key not in ("inbox-rules", "sign-ins"))
    assert not closed.around.after and not closed.around.meanwhile and not closed.networks
    assert "inbox rules" not in closed.around.looked.checked and "2 sign-ins" not in closed.around.looked.checked
    assert "you can't open them for this client" in closed.around.looked.missing
    monkeypatch.setattr(pages, "is_staff", lambda: False)
    assert told(lambda key: True) is None


def test_a_day_on_a_graph_leaves_out_its_own_report_and_closed_ones(app, db, off, monkeypatch):
    on = (datetime.now(UTC) - timedelta(days=6.4)).date()
    snap = snapshot(db, off["id"])

    def others(own: str, opens, each: bool = True) -> pages.OtherEvents:
        monkeypatch.setattr(pages, "opens_on", lambda tenant_id: opens)
        monkeypatch.setattr(pages, "can", lambda capability, tenant_id: each)
        with app.test_request_context():
            return pages.other_events(snap, on, own)

    changes = [h.title for h in others("sign-ins", lambda key: True).events if h.report == "admin-activity"]
    assert len(changes) == 1
    own = others("admin-activity", lambda key: True)
    assert not [h for h in own.events if h.report == "admin-activity"] and "can't open" not in own.looked.missing
    closed = others("sign-ins", lambda key: key != "admin-activity")
    assert not closed.events and "can't open" in closed.looked.missing
    assert "can't open" in others("admin-activity", lambda key: True, each=False).looked.missing
    assert graph_pages.Shown("/x").others is None


# -- In an evidence pack ---------------------------------------------------------------------------------------------


def test_an_evidence_pack_says_whether_the_policies_were_on_all_year(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, ca=[gd.CA_MFA_ALL, gd.CA_BLOCK_LEGACY])
    tenant = store.get_tenant(db, alpha)
    r = schemes.assess(db, tenant, "cyber-essentials")
    assert [p.name for p in r.all_year.policies] == ["Block legacy auth", "Require MFA for all users"]
    text = scheme_export.to_text(r)
    assert "WERE THESE POLICIES ON ALL YEAR?" in text and "- Block legacy auth: On since our records began" in text
    assert scheme_export.to_xlsx(r)
    without = schemes.assess(db, tenant, "cyber-essentials", held_back={"legacy_auth_blocked"})
    assert [p.name for p in without.all_year.policies] == ["Require MFA for all users"]


# -- Whose network ---------------------------------------------------------------------------------------------------


def test_the_list_of_networks_ships_and_names_them():
    assert networks.owner(15169) == networks.Network(15169, "Google LLC", True)
    assert networks.owner(2856).words == "British Telecommunications Limited"
    assert networks.owner(64496).name == "Example Broadband"
    for nothing in (None, 0, -1, True, "15169", 4_200_000_000):
        assert networks.owner(nothing) is None
    assert networks._list().count(b"\n") > 50_000


def test_a_row_keeps_its_address_when_its_year_moves(db, off, app):
    section = data_reports.Section("Policies", ["Policy", "State"])
    section.add(["Same name", "On"])
    section.add(["Same name", "Off"])
    before = rows.codes(section)
    section.columns = [*section.columns, story.COLUMN]
    for row in section.rows:
        row.append(story.Strip("On since 1 Oct 2026", "<svg></svg>"))
    assert rows.codes(section) == before
    assert views._kind([row[-1] for row in section.rows]) == "text"
    assert ad.ADMIN
