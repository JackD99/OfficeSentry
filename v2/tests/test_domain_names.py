"""Domain names: which name and registry are asked about, what's kept of an answer, and what it means (nothing here is
sent; ``test_domain_lookups.py`` is about the requests)."""

import json
import re
from datetime import timedelta
from urllib.parse import urlsplit

import pytest

from officesentry import domain_lookups, store, upcoming
from officesentry import domain_names as names
from officesentry.reports import data_reports, domain_registration
from tests import domaindata as dd

TODAY = dd.at().date()


# -- The lists that ship with the release --


def test_every_registry_is_a_plain_https_address():
    for ending, url in names.registries().items():
        parts = urlsplit(url)
        assert parts.scheme == "https" and url.endswith("/"), url
        assert parts.netloc == parts.hostname and not parts.query and not parts.fragment, url  # no port, no sign-in
        assert re.fullmatch(r"[a-z0-9.-]+\.[a-z0-9-]+", parts.hostname) and not parts.hostname.endswith("."), url
        assert not re.fullmatch(r"[0-9.]+", parts.hostname), url
        assert ".." not in parts.path and re.fullmatch(r"[a-z]{2,}|xn--[a-z0-9-]+", ending), ending


def test_the_common_registries_are_there():
    held = names.registries()
    assert {"com", "net", "org", "info", "biz", "uk", "fr", "io", "me", "us"} <= held.keys()
    assert not names.NO_DATES & held.keys()  # they never give a date, so asking would only tell them something
    assert "ie" not in held and "example" not in held and "kg" not in held  # .kg only offers plain http


@pytest.mark.parametrize(
    ("name", "asked"),
    [
        ("contoso.com", "contoso.com"),
        ("MAIL.Contoso.co.uk.", "contoso.co.uk"),
        ("a.b.c.contoso.org", "contoso.org"),
        ("office.school.kent.sch.uk", "school.kent.sch.uk"),
        ("contoso.uk", "contoso.uk"),
        ("straße.com", "xn--strae-oqa.com"),  # not strasse.com, which is somebody else's
        ("mail\u3002contoso\uff0ecom", "contoso.com"),  # other scripts' full stops
        ("BÜCHER.com", "xn--bcher-kva.com"),
        ("uk.com", "uk.com"),  # the company's own name was registered like any other
    ],
)
def test_only_the_registered_name_is_asked_about(name, asked):
    found = names.lookup(name)
    assert (found.name, found.outcome) == (asked, names.WAITING) and found.url


@pytest.mark.parametrize(
    ("name", "outcome"),
    [
        ("contoso.ie", names.UNLISTED),
        ("co.uk", names.UNLISTED),
        ("contoso.uk.com", names.RESELLER),
        ("localhost", names.UNLISTED),
        ("", names.UNLISTED),
        ("müller.de", names.UNDATED_ENDING),
        ("mail.contoso.de", names.UNDATED_ENDING),
        ("contoso.nl", names.UNDATED_ENDING),
        ("..", names.UNLISTED),
        ("a..com", names.UNLISTED),
        ("..com", names.UNLISTED),
        ("contoso.com\n", names.UNLISTED),
        ("contoso.com/..", names.UNLISTED),
        ("xn--a.com", names.UNLISTED),
        ("a/../b.com", names.UNLISTED),
        ("contoso.com?x=.com", names.UNLISTED),
        ("evil.example#.com", names.UNLISTED),
        ("user@host.com", names.UNLISTED),
        ("a b.com", names.UNLISTED),
        ("contoso.com:8080", names.UNLISTED),
        ("a%2f.com", names.UNLISTED),
        ("-a.com", names.UNLISTED),
        ("a\n.com", names.UNLISTED),
        (f"{'a' * 64}.com", names.UNLISTED),
        (f"{'a.' * 130}com", names.UNLISTED),
    ],
)
def test_nobody_is_asked_about_the_rest(name, outcome):
    found = names.lookup(name)
    assert found.outcome == outcome and not found.url


def test_microsofts_own_names_are_known():
    assert names.microsofts("Contoso.onmicrosoft.com") and names.microsofts("a.mail.onmicrosoft.com")
    assert not names.microsofts("contoso.com") and not names.microsofts("notonmicrosoft.com")


# -- What's kept of an answer --


def test_people_in_an_answer_are_never_kept():
    kept = names.read(
        dd.answer("contoso.com", status=["client transfer prohibited", "Auto Renew Period"]), "contoso.com"
    )
    assert kept["registrar"] == "Example Registrar Ltd" and kept["statuses"] == [names.AUTO_RENEWED]
    assert kept["nameServers"] == ["ns1.dns.example", "ns2.dns.example"] and kept["registered"] == "2009-05-01"
    said = json.dumps(kept)
    assert "Priya" not in said and "tel:" not in said and "https:" not in said


def test_an_answer_about_another_name_is_refused():
    for bad in (dd.answer("other.com"), {}, [], None, "contoso.com", {"ldhName": 5}, {"errorCode": 404}):
        with pytest.raises(names.Unreadable):
            names.read(bad, "contoso.com")


def test_odd_answers_keep_what_can_be_read():
    odd = dd.answer("contoso.com")
    odd |= {
        "events": [None, {"eventAction": "expiration", "eventDate": 5}, {"eventAction": 3}, "x",
                   {"eventAction": "expiration", "eventDate": "9999-12-31T23:59:59-10:00"},
                   {"eventAction": "soft expiration", "eventDate": "2030-01-01T00:00:00Z"}],
        "entities": [{"roles": "registrar"}, {"roles": ["registrar"], "vcardArray": ["vcard", [None, ["fn"], 4]]}],
        "nameservers": [{"ldhName": "<b>x</b>"}, {"ldhName": None}, 7, {"ldhName": "NS1.Good.Example."}],
        "status": [None, 4, "client hold"],
    }  # fmt: skip
    kept = names.read(odd, "contoso.com")
    assert kept["expires"] is None and kept["registrar"] == "" and kept["statuses"] == ["client hold"]
    assert kept["nameServers"] == ["ns1.good.example"]


def test_a_registrars_name_is_cut_and_shows():
    kept = names.read(dd.answer("contoso.com", registrar="Good\u202eliveE\n\x00" + "x" * 5000), "contoso.com")
    assert len(kept["registrar"]) <= names.REGISTRAR_LENGTH and kept["registrar"].isprintable()


def test_the_date_is_the_registrys_in_utc():
    answer = dd.answer("contoso.fi", ends=None)
    answer["events"].append({"eventAction": "expiration", "eventDate": "2027-07-05T01:15:55+03:00"})
    assert names.read(answer, "contoso.fi")["expires"] == "2027-07-04"


# -- How it's kept from one lookup to the next --


def test_a_change_of_name_servers_is_noticed_once():
    row = dd.row("contoso.com", days_ago=8)
    assert row["nameServersChanged"] is None
    moved = names.read(dd.answer("contoso.com", servers=("ns1", "ns9")), "contoso.com")
    row = names.answered(row, dd.at(-1), moved)
    assert row["nameServersChanged"] == dd.at(-1).date().isoformat()
    assert row["nameServersBefore"] == ["ns1.dns.example", "ns2.dns.example"]
    # A registry that leaves them out of one answer hasn't said they changed, and the date stays put after that.
    for servers in ((), ("ns1", "ns9")):
        row = names.answered(row, dd.at(), names.read(dd.answer("contoso.com", servers=servers), "contoso.com"))
        assert row["nameServersChanged"] == dd.at(-1).date().isoformat() and len(row["nameServers"]) == 2


def test_a_failed_try_keeps_the_last_answer_and_its_date():
    before = dd.row("contoso.com", days_ago=8)
    row = names.failed(before, dd.at(), "busy")
    assert row["expires"] == before["expires"] and row["checkedAt"] == before["checkedAt"]
    r = names.renewal(row, TODAY)
    assert r.state == names.IN_DATE and "too many requests" in r.detail
    # Its last known date has gone by with no answer since: it may have been renewed, so it isn't said to have ended.
    row["expires"] = dd.at(-1).date().isoformat()
    r = names.renewal(row, TODAY)
    assert r.state == names.UNKNOWN and r.flag == "high"


def _nights(row: dict, name: str = "contoso.com") -> list[int]:
    """Which of the next 21 nights it's asked about, when every one of them it is asked gives the same answer."""
    asked = []
    for night in range(1, 22):
        now = dd.at(night)
        if names.due(name, row, now):
            asked.append(night)
            row = {**row, "triedAt": now.strftime(dd.ISO)}
    return asked


def test_a_name_is_asked_about_once_a_week_on_its_own_day():
    nights = _nights(dd.row("contoso.com", days_ago=0))
    assert len(nights) == 3 and {b - a for a, b in zip(nights, nights[1:], strict=False)} == {7}
    days = {dd.at(_nights(dd.row(f"name{n}.com", days_ago=0), f"name{n}.com")[0]).weekday() for n in range(60)}
    assert len(days) == 7  # a client's names don't go together


@pytest.mark.parametrize("row", [{"ends": 20}, {"ends": -2}, {"status": ["auto renew period"]}])
def test_a_name_that_matters_now_is_asked_about_every_night(row):
    assert len(_nights(dd.row("contoso.com", days_ago=0, **row))) == 21


def test_never_twice_in_twenty_hours():
    failed = names.failed(names.unasked(names.lookup("contoso.com"), ["contoso.com"]), dd.at(), "busy")
    for row in (dd.row("contoso.com", days_ago=0, ends=3), failed):
        assert not names.due("contoso.com", row, dd.at() + timedelta(hours=19))
        assert names.due("contoso.com", row, dd.at() + timedelta(hours=21))


def test_a_name_with_nobody_to_ask_is_never_due():
    row = names.unasked(names.lookup("contoso.ie"), ["contoso.ie"])
    assert not names.due("contoso.ie", row, dd.at(9999))
    assert names.due("contoso.com", names.unasked(names.lookup("contoso.com"), ["contoso.com"]), dd.at())


# -- What it means --


@pytest.mark.parametrize(
    ("row", "state", "flag"),
    [
        ({"ends": 300}, names.IN_DATE, None),
        ({"ends": 60}, names.ENDS, "medium"),
        ({"ends": 12}, names.ENDS, "high"),
        ({"ends": -3}, names.RAN_OUT, "high"),
        ({"ends": None}, names.NO_DATE, None),
        ({"ends": 362, "status": ["auto renew period"]}, names.EXTENDED, "medium"),
        ({"ends": 330, "status": ["redemption period", "pending delete"]}, names.RAN_OUT, "high"),
        ({"ends": 330, "status": ["redemption period"]}, names.RAN_OUT, "high"),
        ({"ends": 200, "status": ["client hold"]}, names.HELD, "high"),
    ],
)
def test_what_an_answer_means(row, state, flag):
    r = names.renewal(dd.row("contoso.com", **row), TODAY)
    assert (r.state, r.flag) == (state, flag) and r.detail


def test_no_date_is_ever_worked_out():
    for name, outcome in (
        ("contoso.ie", names.NO_LOOKUP),
        ("contoso.uk.com", names.NO_LOOKUP),
        ("a.com", names.NOT_YET),
    ):
        r = names.renewal(names.unasked(names.lookup(name), [name]), TODAY)
        assert (r.state, r.due, r.days, r.flag) == (outcome, None, None, None)
    r = names.renewal(names.unasked(names.lookup("contoso.de"), ["contoso.de"]), TODAY)
    assert (r.state, r.due, r.days) == (names.NO_DATE, None, None)


def test_not_found_isnt_proof_on_its_own():
    """A registry says the same of a name another one holds, so it takes two days and DNS having nothing either."""
    row = names.not_found(names.unasked(names.lookup("contoso.com"), ["contoso.com"]), dd.at(-1), in_dns=False)
    assert names.renewal(row, TODAY).state == names.UNKNOWN and names.renewal(row, TODAY).flag is None
    still = names.not_found(row, dd.at(), in_dns=True)
    assert names.renewal(still, TODAY).state == names.UNKNOWN
    gone = names.not_found(row, dd.at(), in_dns=False)
    r = names.renewal(gone, TODAY)
    assert (r.state, r.flag, r.due) == (names.NO_RECORD, "high", None)
    assert "register it" not in r.detail and "free" not in r.detail
    back = names.answered(gone, dd.at(), names.read(dd.answer("contoso.com"), "contoso.com"))
    assert names.renewal(back, TODAY).state == names.IN_DATE and back["missingSince"] is None


# -- The report and Coming up --


@pytest.fixture
def held(db, two_tenants):
    dd.switch_on(db)
    irish = names.unasked(names.lookup("contoso.ie"), ["contoso.ie"])
    rows = {
        "fine.com": dd.row("fine.com"),
        "soon.co.uk": dd.row("soon.co.uk", ends=12, registrar="<b>Names</b> & Co"),
        "extended.net": dd.row("extended.net", ends=360, status=["auto renew period"]),
        "gone.org": dd.gone("gone.org"),
        "contoso.ie": irish,
        "nodate.de": names.unasked(names.lookup("nodate.de"), ["nodate.de"]),
    }
    dd.store_rows(db, two_tenants[0], rows)
    return two_tenants[0]


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "domain-names")


def test_the_report_leads_with_what_needs_someone(db, held):
    out = _report(db, held)
    table = out.sections[0]
    assert [str(r[0]) for r in table.rows][:3] == ["soon.co.uk", "gone.org", "extended.net"]
    by = {str(r[0]): r for r in table.rows}
    assert by["contoso.ie"][2] == by["contoso.ie"][3] == by["nodate.de"][2] == ""
    assert [t.value for t in out.tiles] == [6, 2, 1, 2]


def test_a_name_whose_servers_just_changed_is_flagged_on_its_row(db, two_tenants):
    """It was checked, so it isn't a note about what couldn't be."""
    dd.switch_on(db)
    day = lambda ago: dd.at(-ago).date().isoformat()  # noqa: E731
    rows = {
        "contoso.com": dd.row("contoso.com"),
        "moved.com": {**dd.row("moved.com"), "nameServersChanged": day(9)},
        "settled.com": {**dd.row("settled.com"), "nameServersChanged": day(60)},
        "soon.com": {**dd.row("soon.com", ends=12), "nameServersChanged": day(9)},
    }
    dd.store_rows(db, two_tenants[0], rows)
    out = _report(db, two_tenants[0])
    [table] = out.sections
    said = {str(r[0]): (flag, r[7]) for r, flag in zip(table.rows, table.flags, strict=True)}
    assert list(said) == ["soon.com", "moved.com", "contoso.com", "settled.com"] and not out.notes
    assert said["moved.com"] == ("medium", domain_registration.MOVED)
    assert said["soon.com"][0] == "high" and said["soon.com"][1].startswith(f"{domain_registration.MOVED} ")
    assert said["settled.com"] == said["contoso.com"] == (None, names.NOTHING_TO_DO)


def test_coming_up_lists_the_same_names(db, held):
    items = {i.title: i for i in upcoming.collect(db, [store.get_tenant(db, held)]).items if i.type == upcoming.DOMAIN}
    assert set(items) == {"soon.co.uk runs out", "gone.org isn't registered", "extended.net may not be paid for"}
    assert items["soon.co.uk runs out"].window == upcoming.DAYS_30
    extended = items["extended.net may not be paid for"]  # the date a year away isn't the one that matters
    assert extended.window == upcoming.DAYS_7 and extended.due is None


def test_switching_it_off_takes_both_away_at_once(db, held, two_tenants):
    t = store.get_tenant(db, held)
    assert any(i.type == upcoming.DOMAIN for i in upcoming.collect(db, [t]).items)  # and its row is stored
    store.enqueue_run(db, held, names.COLLECTOR)
    domain_lookups.switch(db, False, "admin")
    assert not db.execute("SELECT 1 FROM runs WHERE status = 'queued'").fetchone()
    assert not any(i.type == upcoming.DOMAIN for i in upcoming.collect(db, [t]).items)
    assert _report(db, held).unavailable and not domain_lookups.shown(db)


def test_a_client_can_be_left_out(db, held, two_tenants):
    dd.leave_out(db, held)
    domain_lookups.stop(db, held)
    assert _report(db, held).unavailable
    assert not any(i.type == upcoming.DOMAIN for i in upcoming.collect(db, [store.get_tenant(db, held)]).items)
    assert domain_lookups.shown(db, store.get_tenant(db, two_tenants[1])) and domain_lookups.shown(db)
