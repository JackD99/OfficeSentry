"""Seats to bill: who and what counts, when a count isn't known, months kept as they were billed, and who sees what was
agreed. The data is collected the way the worker does it, from Microsoft simulated at the HTTP level."""

import csv
import io
import json
import re
import zipfile
import zlib
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import pytest

from officesentry import (
    client_settings,
    permissions,
    retention,
    roles,
    seat_records,
    seats,
    store,
    support,
    tenant_groups,
)
from officesentry.lifecycle import REDACTED, delete_tenant
from officesentry.reports import seat_tables
from tests.conftest import login, make_user
from tests.seatdata import World, ago, collect, entra, intune, person

PRICE = "4321.99"  # an agreed price and number that turn up nowhere by chance
AGREED = 77123


@pytest.fixture
def alpha(db, two_tenants):
    """Alpha, collected today with the default World: 3 people, 4 computers, 2 shared mailboxes."""
    assert set(collect(db, two_tenants[0], at=datetime.now(UTC) - timedelta(hours=2)).values()) == {"succeeded"}
    return store.get_tenant(db, two_tenants[0])


@pytest.fixture
def boss(db, client):
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    return client


def this_month() -> str:
    return seats.month_of(datetime.now(UTC))


def counted(db, tenant, month=None, now=None, **rules):
    """The client's lines by its rules, or by ``rules`` with every line on."""
    r = seats.Rules(**{"lines": seats.LINES, **rules}) if rules else seats.rules(db, tenant["id"])
    return seats.count(db, tenant, month or this_month(), r, seat_records.choices(db, tenant["id"]), now)


def left_out(line) -> dict:
    return {i.name: i.reason for i in line.left_out}


def names(line) -> list:
    return [i.name for i in line.counted]


def set_rule(db, name, value, tenant_id=None):
    if tenant_id:
        client_settings.save(db, tenant_id, f"seats.{name}", value, "boss")
    else:
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (f"seats.{name}", value))


def page(client, url, status=200) -> str:
    resp = client.get(url)
    assert resp.status_code == status, resp.get_data(as_text=True)[:500]
    return unescape(resp.get_data(as_text=True))


def rows_of(resp) -> list[dict]:
    return list(csv.DictReader(io.StringIO(resp.get_data(as_text=True).lstrip("\ufeff"))))


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def digest_on(html: str) -> str:
    return re.search(r'name="digest" value="(\w+)"', html)[1]


def save_agreed(client, tenant_id, month=None, **fields):
    data = {"from_month": month or this_month(), **{k.replace("_", "-"): str(v) for k, v in fields.items()}}
    return client.post(f"/tenants/{tenant_id}/seats/agreed", data=data, follow_redirects=True)


def record(client, tenant_id, month=None, **data):
    month = month or this_month()
    html = page(client, f"/tenants/{tenant_id}/seats?month={month}&count=now")
    data = {"month": month, "digest": digest_on(html), **data}
    return unescape(
        client.post(f"/tenants/{tenant_id}/seats/record", data=data, follow_redirects=True).get_data(as_text=True)
    )


# -- Who and what counts --------------------------------------------------------------------------------


def test_every_account_is_counted_or_left_out_with_a_reason(db, alpha):
    people = counted(db, alpha)[seats.PEOPLE]
    assert people.count == 3 and names(people) == ["Ann Ash", "Bob Birch", "Cat Cole"]
    assert left_out(people) == {
        "Break Glass": "service",
        "Dan Dale": "blocked",
        "Eve Elm": "unlicensed",
        "Fay Fern": "unlicensed",
        "Guy Gale": "guest",
        "Info Desk": "shared",
        "Room One": "shared",
        "svc-backup": "service",
    }
    assert len(people.items) == len(World().users)
    why = {i.name: i.why for i in people.items}
    assert why["Eve Elm"] == "Only free licences" and why["Fay Fern"] == "No licence"
    assert why["Cat Cole"] == seats.NO_NAME  # a licence we can't name is no reason to leave anyone out
    assert all(i.reason in seats.REASONS and i.why for line in counted(db, alpha).values() for i in line.items)


def test_a_member_from_another_organisation_isnt_counted_as_staff(db, two_tenants):
    """An outside account can be set up as a member, and its sign-in name changed to one of the client's own."""
    world = World()
    world.users += [
        person("Hal Holm", "sku-bp", upn="hal_other.example#EXT#@seats.example"),
        person("Ivy Iles", "sku-bp", externalUserState="Accepted"),
    ]
    collect(db, two_tenants[0], world, at=datetime.now(UTC) - timedelta(hours=2))
    tenant = store.get_tenant(db, two_tenants[0])
    people = counted(db, tenant)[seats.PEOPLE]
    assert people.count == 3 and [left_out(people)[n] for n in ("Guy Gale", "Hal Holm", "Ivy Iles")] == ["guest"] * 3
    why = {i.name: i.why for i in people.items}
    assert why["Hal Holm"] == why["Ivy Iles"] == "Set up as a member, but signs in with another organisation's account"
    assert counted(db, tenant, guests=True)[seats.PEOPLE].count == 6


def test_every_computer_is_counted_once_or_left_out_with_a_reason(db, alpha):
    computers = counted(db, alpha)[seats.COMPUTERS]
    assert names(computers) == ["MacBook Pro", "MacBook Pro", "PC-ANN", "PC-BOB"] and computers.phones == 1
    assert left_out(computers) == {
        "PC-ANN": "duplicate",
        "PC-HOME": "personal",
        "PC-OFF": "disabled",
        "PC-OLD": "stale",
        "Printer": "unknown",
        "SRV-01": "server",
    }
    assert len(computers.items) + computers.phones == len(World().entra)


def test_a_server_that_is_only_called_windows_isnt_charged_for_as_a_computer(db, two_tenants):
    server = {**entra("SRV-02"), "operatingSystemVersion": "10.0.26100.32522"}
    collect(db, two_tenants[0], World(entra=[entra("PC-1"), server], intune=[]))
    computers = counted(db, store.get_tenant(db, two_tenants[0]))[seats.COMPUTERS]
    assert names(computers) == ["PC-1"] and left_out(computers) == {"SRV-02": "server"}


def test_shared_mailboxes_are_a_line_of_their_own(db, alpha):
    assert seats.MAILBOXES not in counted(db, alpha)  # not charged for unless the MSP says so
    set_rule(db, "lines", "people,mailboxes")
    lines = counted(db, alpha)
    assert set(lines) == {"people", "mailboxes"} and names(lines["mailboxes"]) == ["Info Desk", "Sales Team"]


@pytest.mark.parametrize(
    "rules,people,computers",
    [
        ({"people": "enabled"}, 5, 4),  # and Eve and Fay
        ({"blocked": True}, 4, 4),
        ({"guests": True}, 4, 4),
        ({"shared": True}, 4, 4),  # Info Desk holds a licence, Room One none
        ({"services": True}, 4, 4),
        ({"names": "ann, bob"}, 1, 4),
        ({"computers": "intune"}, 3, 2),
        ({"personal": True}, 3, 5),
        ({"servers": True}, 3, 5),
        ({"stale_days": 180}, 3, 4),
    ],
)
def test_each_rule_moves_the_count(db, alpha, rules, people, computers):
    lines = counted(db, alpha, **rules)
    assert (lines["people"].count, lines["computers"].count) == (people, computers)


def test_one_computer_in_two_records_counts_once_and_two_macs_twice(db, two_tenants):
    """A record that's old, disabled or a copy never takes a computer that's in use out of the count."""
    world = World(
        entra=[
            entra("PC-1", seen=300, ref="old"),
            entra("PC-1", ref="new"),
            entra("PC-2", enabled=False),
            entra("PC-3"),
        ],
        intune=[
            intune("PC-2", ref="again", device="other"),
            intune("RENAMED", serial="ABC12345", device="PC-3"),
            intune("PC-3-NEW", serial="ABC12345", device="unlisted", seen=2),
            intune("SAME-1", serial="To be filled by O.E.M.", device="s1"),
            intune("SAME-2", serial="To be filled by O.E.M.", device="s2"),
        ],
    )
    collect(db, two_tenants[0], world)
    computers = counted(db, store.get_tenant(db, two_tenants[0]))["computers"]
    assert names(computers) == ["PC-1", "PC-2", "RENAMED", "SAME-1", "SAME-2"]
    assert left_out(computers) == {"PC-1": "duplicate", "PC-2": "duplicate", "PC-3-NEW": "duplicate"}


def test_a_client_can_differ_and_a_value_that_cannot_be_read_is_skipped(db, alpha, two_tenants):
    set_rule(db, "guests", "1")
    set_rule(db, "guests", "0", alpha["id"])
    set_rule(db, "stale_days", "60")
    set_rule(db, "stale_days", "soon", alpha["id"])
    assert (seats.rules(db).guests, seats.rules(db, alpha["id"]).guests) == (True, False)
    assert seats.rules(db, alpha["id"]).stale_days == 60 and seats.rules(db, two_tenants[1]).guests
    assert seats.every_rules(db, two_tenants)[alpha["id"]] == seats.rules(db, alpha["id"])


# -- Not known, never lower -----------------------------------------------------------------------------


def only_problem(db, tenant, line, **rules):
    found = counted(db, tenant, **rules)[line] if rules else counted(db, tenant)[line]
    assert found.count is None and found.problem.endswith(".") and not found.items, (line, found.problem)
    return found


def test_nothing_collected_is_not_known(db, two_tenants):
    tenant = store.get_tenant(db, two_tenants[1])
    assert "hasn't been collected yet" in only_problem(db, tenant, "people").problem
    assert only_problem(db, tenant, "computers").known is None


@pytest.mark.parametrize("source,path", [("users", "/users"), ("tenant_profile", "/subscribedSkus")])
def test_a_failed_collection_is_not_known_and_says_what_it_was(db, alpha, source, path):
    assert collect(db, alpha["id"], World(fail=(path,)), only=[source]) == {source: "failed"}
    found = only_problem(db, alpha, "people")
    assert "couldn't be collected on" in found.problem and found.known == 3 and found.known_on
    assert counted(db, alpha)["computers"].count == 4  # what it doesn't rest on is still known


def test_a_refused_part_is_not_known(db, alpha):
    """Microsoft refusing Intune ends a collection as finished, with its computers missing."""
    collect(db, alpha["id"], World(refuse=("/deviceManagement/managedDevices",)), only=["devices"])
    found = only_problem(db, alpha, "computers")
    assert "Intune" in found.problem and found.known == 4
    assert counted(db, alpha)["people"].count == 3


def test_a_collection_cut_short_is_not_known(db, alpha):
    db.execute("UPDATE runs SET truncated = 1 WHERE tenant_id = ? AND collector = 'users'", (alpha["id"],))
    assert "was cut short on" in only_problem(db, alpha, "people").problem


def test_an_empty_answer_is_not_known(db, alpha):
    collect(db, alpha["id"], World(users=[]), only=["users"])
    assert "came back empty" in only_problem(db, alpha, "people").problem
    collect(db, alpha["id"], World(skus=[]), only=["users", "tenant_profile"])
    assert "licence list came back empty" in only_problem(db, alpha, "people").problem


def test_old_data_is_not_known(db, two_tenants):
    collect(db, two_tenants[0], at=datetime.now(UTC) - timedelta(days=9))
    tenant = store.get_tenant(db, two_tenants[0])
    for line in ("people", "computers"):
        assert "too long ago to say" in only_problem(db, tenant, line).problem


def test_a_mailbox_list_that_failed_stops_the_people_count_only_when_it_matters(db, alpha):
    """Without it a shared mailbox's account would pass for a person."""
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, 'mailboxes', 'failed', 'manual', ?, ?)",
        (alpha["id"], ago(0), ago(0)),
    )
    assert "mailboxes" in only_problem(db, alpha, "people").problem
    assert counted(db, alpha, shared=True)["people"].count == 4


def test_a_part_that_does_not_matter_leaves_the_count_known(db, alpha):
    """Accounts still arrive in full when their sign-in dates are refused (they need Entra ID P1)."""
    db.execute("UPDATE runs SET status = 'partial' WHERE tenant_id = ? AND collector = 'users'", (alpha["id"],))
    assert counted(db, alpha)["people"].count == 3


# -- Past months ----------------------------------------------------------------------------------------


def end_of(month: str, days_before: float = 0.5) -> datetime:
    return seats.month_end(month) - timedelta(days=days_before)


def test_a_past_month_is_as_it_stood_at_its_end(db, two_tenants):
    last = seats.shift(this_month(), -1)
    tenant = store.get_tenant(db, two_tenants[0])
    collect(db, tenant["id"], at=end_of(last))
    collect(db, tenant["id"], World(users=World().users[1:]))
    assert counted(db, tenant, last)["people"].count == 3 and counted(db, tenant)["people"].count == 2
    before = counted(db, tenant, seats.shift(last, -1))["people"]
    assert before.count is None and before.problem


def test_a_past_month_steps_back_past_a_partial_collection(db, two_tenants):
    last = seats.shift(this_month(), -1)
    tenant = store.get_tenant(db, two_tenants[0])
    refused = World(refuse=("/deviceManagement/managedDevices",))
    collect(db, tenant["id"], at=end_of(last, 3))
    collect(db, tenant["id"], refused, only=["devices"], at=end_of(last, 1))
    found = counted(db, tenant, last)["computers"]
    assert found.count == 4 and found.as_of == end_of(last, 3).strftime("%Y-%m-%dT%H:%M:%SZ")
    # But not past the month's final week: that isn't how it ended.
    db.execute(
        "UPDATE runs SET finished_at = ? WHERE collector = 'devices' AND finished_at = ?",
        (end_of(last, 12).strftime("%Y-%m-%dT%H:%M:%SZ"), found.as_of),
    )
    assert "Intune" in only_problem_in(db, tenant, last)


def only_problem_in(db, tenant, month) -> str:
    found = counted(db, tenant, month)["computers"]
    assert found.count is None
    return found.problem


def test_who_was_added_and_who_is_gone_and_why(db, two_tenants):
    last = seats.shift(this_month(), -1)
    tenant = store.get_tenant(db, two_tenants[0])
    collect(db, tenant["id"], at=end_of(last))
    users = [u for u in World().users if u["displayName"] not in ("Ann Ash", "Bob Birch", "Eve Elm")]
    users += [person("Bob Birch", "sku-bp", enabled=False), person("Eve Elm", "sku-bp"), person("New Nora", "sku-bp")]
    machines = [e for e in World().entra if e["displayName"] != "PC-BOB"] + [entra("PC-BOB", ref="set-up-again")]
    collect(db, tenant["id"], World(users=users, entra=machines, intune=[intune("PC-ANN")]))
    found = seat_records.work_out(db, tenant, this_month())
    people = found.figures["people"]
    assert (people.count, people.before, people.added, people.gone) == (3, 3, 2, 2)
    assert {m.item.name for m in found.names.added["people"]} == {"Eve Elm", "New Nora"}
    assert {m.item.name: m.item.name in ("Ann Ash", "Bob Birch") for m in found.names.gone["people"]} == {
        "Ann Ash": True,
        "Bob Birch": True,
    }
    assert all(m.why for ms in (found.names.added, found.names.gone) for m in ms["people"])
    computers = found.figures["computers"]  # PC-BOB set up again is the same computer
    assert (computers.added, computers.gone) == (0, 0)


def test_a_month_is_the_install_s_month(db):
    assert seats.shift("2026-01", -1) == "2025-12" and seats.shift("2026-12", 1) == "2027-01"
    assert seats.shift("2026-03", -15) == "2024-12" and seats.month_words("2026-11") == "November 2026"
    assert seats.month_end("2026-02").strftime("%Y-%m-%d %H:%M:%S") == "2026-02-28 23:59:59"


# -- The page for one client ----------------------------------------------------------------------------


def test_the_page_leads_with_the_difference_from_what_was_agreed(db, alpha, boss):
    url = f"/tenants/{alpha['id']}/seats"
    assert "3 people and 4 computers." in text_of(page(boss, url))
    save_agreed(boss, alpha["id"], agreed_people=2, price_people="12.50", agreed_computers=5)
    html = text_of(page(boss, url))
    assert "1 more person and 1 fewer computer than agreed." in html
    assert "£37.50" in html  # three people at 12.50
    save_agreed(boss, alpha["id"], agreed_people=3, agreed_computers=4)
    assert "3 people and 4 computers, as agreed." in text_of(page(boss, url))


def test_the_page_lists_everyone_with_the_reason(db, alpha, boss):
    html = text_of(page(boss, f"/tenants/{alpha['id']}/seats"))
    for words in ("Ann Ash", "Dan Dale", "Blocked from signing in", "Looks like a service account, by its name"):
        assert words in html
    assert "People left out" in html and "Computers counted" in html
    assert "Entra" in html and "Everyone with a paid licence." in html


def test_a_count_that_is_not_known_says_so_on_the_page(db, alpha, boss):
    collect(db, alpha["id"], World(fail=("/users",)), only=["users"])
    save_agreed(boss, alpha["id"], agreed_people=2, price_people=10, agreed_computers=4, price_computers=5)
    html = text_of(page(boss, f"/tenants/{alpha['id']}/seats"))
    assert "The number of people isn't known." in html and "It was 3 on" in html
    assert "£20.00" in html and "Together" not in html  # the computers' amount, and no total without the people


def test_agreements_start_in_a_month_and_leave_earlier_ones(db, alpha, boss):
    this, tid = this_month(), alpha["id"]
    earlier = seats.shift(this, -2)
    save_agreed(boss, tid, earlier, agreed_people=10, price_people="9.99")
    save_agreed(boss, tid, agreed_people=12, price_people="9.99")
    save_agreed(boss, tid, agreed_people=12, price_people="9.99")  # the same again changes nothing
    found = seat_records.agreements(db, [tid])[tid]
    assert [(a.from_month, a.agreed, a.price_minor) for a in found] == [(this, 12, 999), (earlier, 10, 999)]
    at = {m: seat_records.in_force(found, "people", m) for m in (seats.shift(this, -3), earlier, seats.shift(this, -1))}
    assert [a and a.agreed for a in at.values()] == [None, 10, 10]
    boss.post(f"/tenants/{tid}/seats/agreed", data={"remove": found[0].id})
    assert [a.agreed for a in seat_records.agreements(db, [tid])[tid]] == [10]


@pytest.mark.parametrize("number,price", [("lots", ""), ("-1", ""), ("1.5", ""), ("9999999999", ""), ("5", "1.234")])
def test_a_number_or_price_that_cannot_be_used_saves_nothing(db, alpha, boss, number, price):
    resp = save_agreed(boss, alpha["id"], agreed_people=number, price_people=price, agreed_computers=4)
    assert "Nothing was saved." in resp.get_data(as_text=True)
    assert seat_records.agreements(db, [alpha["id"]])[alpha["id"]] == []


def test_prices_as_people_type_them():
    said = {"12.50": 1250, "£12.50": 1250, "12,50": 1250, "1,200": 120000, "": None, "0": 0}
    assert {raw: seat_records.parse_price(raw)[0] for raw in said} == said
    for raw in ("free", "-1", "1.234", "NaN", "Infinity", "1e99", "1E999999", ".", ",", "1.2.3", "١٢", "9" * 50):
        assert seat_records.parse_price(raw)[1], raw


def test_deciding_about_one_account_by_hand_beats_the_rules(db, alpha, boss):
    tid = alpha["id"]
    url = f"/tenants/{tid}/seats/item?line=people&key=id-info-desk"
    assert "Not counted as a person" in text_of(page(boss, url))
    data = {"line": "people", "key": "id-info-desk", "counts": "always", "note": "Agreed in March"}
    assert boss.post(f"/tenants/{tid}/seats/item", data=data).status_code == 302
    people = counted(db, alpha)["people"]
    assert people.count == 4 and "Info Desk" in names(people)
    html = text_of(page(boss, f"/tenants/{tid}/seats"))
    assert "Decided by hand" in html and "Agreed in March" in html
    boss.post(f"/tenants/{tid}/seats/item", data={**data, "key": "id-ann-ash", "counts": "never"})
    assert "Ann Ash" not in names(counted(db, alpha)["people"])
    # One that Microsoft no longer lists isn't counted, and can still be taken off the list.
    collect(db, tid, World(users=[u for u in World().users if u["displayName"] != "Info Desk"]))
    assert "Info Desk" not in names(counted(db, alpha)["people"])
    assert "no longer listed by Microsoft" in text_of(page(boss, f"/tenants/{tid}/seats"))
    assert "Not in Alpha Ltd's data now" in text_of(page(boss, url))
    boss.post(f"/tenants/{tid}/seats/item", data={**data, "counts": "rules"})
    assert set(seat_records.choices(db, tid)) == {("people", "id-ann-ash")}


def test_an_item_that_is_not_there_is_not_found(db, alpha, two_tenants, boss):
    for query in ("line=people&key=nobody", "line=cars&key=id-ann-ash", "line=people"):
        assert boss.get(f"/tenants/{alpha['id']}/seats/item?{query}").status_code == 404
    assert boss.get(f"/tenants/{alpha['id']}/seats/item").status_code == 302  # to the client's page
    assert boss.get(f"/tenants/{two_tenants[1]}/seats/item?line=people&key=id-ann-ash").status_code == 302


# -- Recording a month ----------------------------------------------------------------------------------


def test_a_recorded_month_stays_as_it_was_billed(db, alpha, boss):
    tid, month = alpha["id"], this_month()
    save_agreed(boss, tid, agreed_people=2, price_people=10)
    assert "Recorded" in record(boss, tid)
    collect(db, tid, World(users=[person("Zed Zeal", "sku-bp")], entra=[]))
    save_agreed(boss, tid, agreed_people=50, price_people=99)
    set_rule(db, "people", "enabled")
    set_rule(db, "lines", "people")
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('currency', 'USD')")
    html = text_of(page(boss, f"/tenants/{tid}/seats?month={month}"))
    assert "as recorded by boss on" in html and "Ann Ash" in html and "Zed Zeal" not in html
    assert "£30.00" in html and "Everyone with a paid licence." in html and "Computers counted" in html
    row = seat_records.overview(db, [alpha], month)[0]
    assert row.recorded and {k: f.count for k, f in row.figures.items()} == {"people": 3, "computers": 4}
    assert row.figures["people"].agreed == 2


def test_what_is_agreed_after_recording_is_compared_without_changing_the_month(db, alpha, boss):
    tid, month = alpha["id"], this_month()
    path = f"/tenants/{tid}/seats?month={month}"
    record(boss, tid)
    assert "Nothing agreed" in page(boss, path) and "agreed-since" not in page(boss, path)
    assert not seat_records.overview(db, [alpha], month)[0].agreed_since
    save_agreed(boss, tid, agreed_people=2, price_people=10)
    html = text_of(page(boss, path))
    assert "was changed after it was recorded" in html and "People: 2 agreed at £10.00 each a month 1 more" in html
    assert "Nothing agreed when recorded" in html
    assert "What's agreed changed since" in text_of(page(boss, f"/seats?month={month}"))
    row = seat_records.overview(db, [alpha], month)[0]
    assert row.agreed_since and row.figures["people"].agreed is None and row.figures["people"].count == 3
    assert "agreed-since" not in page(boss, f"{path}&count=now")
    record(boss, tid, reason="Agreed late")
    assert "agreed-since" not in page(boss, path) and "agreed-since" not in page(boss, f"{path}&version=1")


def test_recording_again_needs_a_reason_and_keeps_the_first(db, alpha, boss):
    tid, month = alpha["id"], this_month()
    record(boss, tid)
    collect(db, tid, World(users=World().users[1:]))
    assert "already recorded" in record(boss, tid)
    assert [r.version for r in seat_records.history(db, tid)] == [1]
    assert "Ann was billed by mistake" in record(boss, tid, reason="Ann was billed by mistake")
    assert [(r.version, r.figures["people"].count) for r in seat_records.history(db, tid)] == [(2, 2), (1, 3)]
    assert "Ann Ash" in page(boss, f"/tenants/{tid}/seats?month={month}&version=1")
    assert boss.get(f"/tenants/{tid}/seats?month={month}&version=3").status_code == 404


def test_recording_refuses_a_count_that_moved_since_the_page_was_opened(db, alpha, boss):
    tid = alpha["id"]
    was = digest_on(page(boss, f"/tenants/{tid}/seats"))

    def send():
        data = {"month": this_month(), "digest": was}
        return boss.post(f"/tenants/{tid}/seats/record", data=data, follow_redirects=True).get_data(as_text=True)

    # As many people as before, but not the same ones.
    collect(db, tid, World(users=[*World().users[1:], person("New Nora", "sku-bp")]))
    assert "changed since you opened the page" in send() and not seat_records.history(db, tid)
    collect(db, tid)
    save_agreed(boss, tid, agreed_people=9)
    assert "changed since you opened the page" in send() and not seat_records.history(db, tid)


def test_a_line_that_is_not_known_is_recorded_as_that(db, alpha, boss):
    collect(db, alpha["id"], World(fail=("/users",)), only=["users"])
    assert "People would be recorded as not known." in text_of(page(boss, f"/tenants/{alpha['id']}/seats"))
    record(boss, alpha["id"])
    kept = seat_records.history(db, alpha["id"])[0].figures
    assert kept["people"].count is None and "couldn't be collected" in kept["people"].problem
    assert kept["computers"].count == 4


def test_nothing_known_cannot_be_recorded(db, two_tenants, boss):
    tid = two_tenants[1]
    html = page(boss, f"/tenants/{tid}/seats")
    assert 'name="digest"' not in html and "/seats.pdf" not in html
    boss.post(f"/tenants/{tid}/seats/record", data={"month": this_month(), "digest": "x"})
    assert not seat_records.history(db, tid)


def test_months_out_of_range_are_not_found(db, alpha, boss):
    this = this_month()
    for month in (seats.shift(this, 1), seats.shift(this, -13), "2026-13", "soon", "2026-1"):
        for url in (f"/tenants/{alpha['id']}/seats", "/seats", "/seats.csv", f"/tenants/{alpha['id']}/seats.csv"):
            assert boss.get(f"{url}?month={month}").status_code == 404, (url, month)
        assert boss.post(f"/tenants/{alpha['id']}/seats/record", data={"month": month}).status_code == 404
    assert boss.post(f"/tenants/{alpha['id']}/seats/agreed", data={"from_month": "soon"}).status_code == 400
    assert boss.get(f"/tenants/{alpha['id']}/seats?month={seats.shift(this, -12)}").status_code == 200


def test_next_month_compares_with_what_was_recorded(db, two_tenants, boss):
    last = seats.shift(this_month(), -1)
    tid = two_tenants[0]
    collect(db, tid, at=end_of(last))
    record(boss, tid, last)
    set_rule(db, "people", "enabled")  # the rules changed after it was billed
    collect(db, tid)
    found = seat_records.work_out(db, store.get_tenant(db, tid), this_month())
    assert found.since == "recorded" and found.figures["people"].before == 3
    assert {m.item.name for m in found.names.added["people"]} == {"Eve Elm", "Fay Fern"}


# -- Every client ---------------------------------------------------------------------------------------


def test_every_client_leads_with_who_is_over(db, alpha, two_tenants, boss):
    save_agreed(boss, alpha["id"], agreed_people=1, price_people=10, agreed_computers=9)
    html = page(boss, "/seats")
    said = text_of(html)
    assert "1 client has more than was agreed. 1 client can't be counted in full." in said
    assert "comes to £20.00 a month" in said and "2 more" in said and "5 fewer" in said and "Not known" in said
    assert html.index("Alpha Ltd") < html.index("Bravo Inc")
    rows = re.findall(r'<tr data-name="([^"]+)"', page(boss, "/seats?show=over"))
    assert rows == ["alpha ltd"]
    assert re.findall(r'<tr data-name="([^"]+)"', page(boss, "/seats?show=unknown")) == ["bravo inc"]


def test_recording_the_ticked_clients(db, alpha, two_tenants, boss):
    tid, other = two_tenants
    html = page(boss, "/seats")
    assert f'name="tenants" value="{tid}"' in html
    assert f'name="tenants" value="{other}"' not in html  # nothing known, so nothing to tick
    digest = re.search(rf'name="digest-{tid}" value="(\w+)"', html)[1]
    data = {"month": this_month(), "tenants": [tid, other], f"digest-{tid}": digest, f"digest-{other}": "x"}
    said = unescape(boss.post("/seats/record", data=data, follow_redirects=True).get_data(as_text=True))
    assert "for 1 client." in said and "Not recorded" in said and "Bravo Inc." in said
    assert len(seat_records.history(db, tid)) == 1 and not seat_records.history(db, other)
    assert "Tick at least one client" in boss.post(
        "/seats/record", data={"month": this_month()}, follow_redirects=True
    ).get_data(as_text=True)


def test_a_number_that_only_looks_like_one_is_refused(db, alpha, boss):
    for odd in ("²", "9" * 5000, "-1", "x"):
        resp = boss.post("/seats/record", data={"tenants": odd}, follow_redirects=True)
        assert resp.status_code == 200 and "Tick at least one client" in resp.get_data(as_text=True)
        resp = boss.post(f"/tenants/{alpha['id']}/seats/agreed", data={"remove": odd}, follow_redirects=True)
        assert resp.status_code == 200 and "had already gone" in resp.get_data(as_text=True)


def test_the_stored_row_is_what_would_be_counted_now(db, alpha, boss):
    """All clients reads rows the worker made. Anything a count is made of must make a new one."""
    this = this_month()

    def same():
        stored = seat_records.overview(db, [alpha], this)[0]
        live = seat_records.overview(db, [alpha], this, rebuild=True)[0]
        assert stored == live
        return stored.figures["people"].count

    assert same() == 3
    set_rule(db, "guests", "1")
    assert same() == 4
    set_rule(db, "guests", "0", alpha["id"])
    assert same() == 3
    seat_records.choose(
        db, alpha["id"], seats.Item("id-eve-elm", "Eve Elm", "", False, "", ""), "people", True, "", "x"
    )
    assert same() == 4
    seat_records.forget(db, alpha["id"], "people", "id-eve-elm")
    assert same() == 3
    collect(db, alpha["id"], World(users=World().users[1:]))
    assert same() == 2
    collect(db, alpha["id"], World(fail=("/users",)), only=["users"])
    assert same() is None


def test_a_stored_row_does_not_outlive_its_data(db, alpha, boss):
    this = this_month()
    seat_records.overview(db, [alpha], this)
    later = datetime.now(UTC) + timedelta(days=seats.MAX_AGE_DAYS + 1)
    month = seats.month_of(later)
    row = seat_records.overview(db, [alpha], month, now=later)[0]
    assert row.figures["people"].count is None


def test_a_group_narrows_the_page_and_the_file(db, alpha, two_tenants, boss):
    gid = tenant_groups.create(db, {"name": "Gold", "category": "", "description": ""}, "boss")
    tenant_groups.set_members(db, gid, [two_tenants[1]])
    text = boss.get(f"/seats.csv?group={gid}", follow_redirects=True).get_data(as_text=True)
    assert "Bravo Inc" in text and "Alpha Ltd" not in text
    assert re.findall(r'<tr data-name="([^"]+)"', page(boss, "/seats")) == ["bravo inc"]  # and it stays chosen


# -- Files ----------------------------------------------------------------------------------------------


def sheets(body: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        return " ".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xml"))


def test_a_clients_file_has_the_count_and_never_what_was_agreed(db, alpha, boss, monkeypatch):
    tid = alpha["id"]
    save_agreed(boss, tid, agreed_people=AGREED, price_people=PRICE)
    data = {"line": "people", "key": "id-fay-fern", "counts": "always", "note": "Secret remark"}
    boss.post(f"/tenants/{tid}/seats/item", data=data)
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)  # its print view: the same template
    said = [
        boss.get(f"/tenants/{tid}/seats.csv").get_data(as_text=True),
        sheets(boss.get(f"/tenants/{tid}/seats.xlsx").data),
        unescape(boss.get(f"/tenants/{tid}/seats.pdf").get_data(as_text=True)),
    ]
    for text in said:
        assert "Ann Ash" in text and "Fay Fern" in text and "Dan Dale" in text
        assert "Counted by hand" in text and "Secret remark" not in text and "set by boss" not in text
        for private in (str(AGREED), f"{AGREED:,}", PRICE, "4,321.99", "greed"):
            assert private not in text, private
    rows = list(csv.DictReader(io.StringIO(said[0].lstrip("\ufeff"))))
    assert sum(r["Counts as"] == "Person" and r["Counted"] == "Yes" for r in rows) == 4
    logged = db.execute("SELECT detail FROM audit_log WHERE action = 'report_downloaded' ORDER BY id").fetchall()
    assert [r["detail"] for r in logged] == [f"seats-to-bill.{ext}, {this_month()}" for ext in ("csv", "xlsx", "pdf")]


@pytest.mark.parametrize("keep", [False, True], ids=["counted", "recorded"])
def test_a_clients_file_has_no_staff_notes_in_what_changed(db, two_tenants, boss, monkeypatch, keep):
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)
    tid, last = two_tenants[0], seats.shift(this_month(), -1)
    collect(db, tid, at=end_of(last))
    collect(db, tid)

    def decide(key, counts):
        data = {"line": "people", "key": key, "counts": counts, "note": "Secret remark"}
        assert boss.post(f"/tenants/{tid}/seats/item", data=data).status_code == 302

    decide("id-bob-birch", "never")
    record(boss, tid, last)
    decide("id-bob-birch", "rules")
    decide("id-ann-ash", "never")
    if keep:
        assert "Recorded" in record(boss, tid)
    url = f"/tenants/{tid}/seats"
    team = text_of(page(boss, url))
    assert "Was left out: never counted, set by boss" in team and "Secret remark" in team
    changed = seat_tables.client_report(
        dict(store.get_tenant(db, tid)), this_month(), {}, moved_names(db, tid, keep), {}, private=False
    ).sections[0]
    why = {str(r[0]): r[3] for r in changed.rows}
    assert why == {"Bob Birch": "Was left out by hand", "Ann Ash": "Left out by hand"}
    for text in (
        boss.get(f"{url}.csv").get_data(as_text=True),
        sheets(boss.get(f"{url}.xlsx").data),
        unescape(boss.get(f"{url}.pdf").get_data(as_text=True)),
    ):
        assert "Ann Ash" in text and "Left out by hand" in text
        assert "ecret remark" not in text and "set by" not in text and "boss" not in text


def moved_names(db, tid, kept):
    if kept:
        return seat_records.names_of(db, seat_records.latest(db, [tid], this_month())[tid])
    return seat_records.work_out(db, store.get_tenant(db, tid), this_month()).names


def test_a_move_kept_without_words_for_a_client_gets_plain_ones(db, alpha):
    ann = seats.Item("id-ann-ash", "Ann Ash", "", True, "licensed", "Has a paid licence")
    stored = seat_records.Names(
        {"people": []}, {"people": []}, {"people": [seats.Move(ann, "Never counted, set by boss: Secret remark")]}
    )
    old = json.loads(zlib.decompress(stored.packed()))
    del old["gone"]["people"][0]["for_client"]
    names_ = seat_records.Names.unpacked(zlib.compress(json.dumps(old).encode()))
    report = seat_tables.client_report(dict(alpha), this_month(), {}, names_, {}, private=False)
    assert [r[3] for r in report.sections[0].rows] == ["Was counted the month before"]


def test_a_clients_file_says_what_is_not_known(db, alpha, boss):
    collect(db, alpha["id"], World(fail=("/users",)), only=["users"])
    rows = rows_of(boss.get(f"/tenants/{alpha['id']}/seats.csv"))
    person_ = [r for r in rows if r["Counts as"] == "Person"]
    assert [(r["Counted"], "couldn't be collected" in r["Why"]) for r in person_] == [("Not known", True)]


def test_the_file_of_every_client_has_the_agreed_numbers(db, alpha, two_tenants, boss):
    save_agreed(boss, alpha["id"], agreed_people=2, price_people="12.50")
    rows = rows_of(boss.get("/seats.csv"))
    mine, other = rows
    assert (mine["People"], mine["People agreed"], mine["People over agreed"]) == ("3", "2", "1")
    assert mine["Comes to a month"] == "37.5" and mine["Recorded"] == "No"
    assert other["People"] == "Not known" and "hasn't been collected yet" in other["Not known because"]
    assert boss.get("/seats.xlsx").data[:2] == b"PK"


# -- Who sees it ----------------------------------------------------------------------------------------

STAFF_URLS = ("/seats", "/seats.csv", "/seats.xlsx")
CLIENT_URLS = ("/tenants/{t}/seats", "/tenants/{t}/seats.csv", "/tenants/{t}/seats.xlsx", "/tenants/{t}/seats.pdf")
CHANGE_URLS = ("/tenants/{t}/seats/item?line=people&key=id-ann-ash", "/tenants/{t}/seats/rules")
POSTS = (
    "/tenants/{t}/seats/record",
    "/tenants/{t}/seats/agreed",
    "/tenants/{t}/seats/item",
    "/tenants/{t}/seats/rules",
)


def role_user(db, name, key, **access):
    role = roles.by_key(db, key)
    uid = make_user(db, name, role=permissions.ROLE_COLUMN[role.kind], **access)
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (role.id, uid))
    return uid


def test_only_a_staff_role_that_bills_sees_it(db, app, alpha):
    boss = app.test_client()
    make_user(db, "boss", all_tenants=True)
    login(boss, "boss")
    save_agreed(boss, alpha["id"], agreed_people=AGREED, price_people=PRICE)
    for role in db.execute("SELECT key FROM roles WHERE key IS NOT NULL").fetchall():
        found = roles.by_key(db, role["key"])
        role_user(db, f"u-{found.key}", found.key, all_tenants=found.kind != permissions.CLIENT)
        if found.kind == permissions.CLIENT:
            db.execute(
                "INSERT INTO user_tenants (user_id, tenant_id) SELECT id, ? FROM users WHERE username = ?",
                (alpha["id"], f"u-{found.key}"),
            )
        c = app.test_client()
        login(c, f"u-{found.key}")
        sees, works = (cap in found.capabilities for cap in ("billing.view", "billing.manage"))
        assert not (found.kind == permissions.CLIENT and (sees or works))
        for url in (*CLIENT_URLS[:2], *STAFF_URLS[:2]):
            resp = c.get(url.format(t=alpha["id"]))
            assert (resp.status_code == 200) is sees, (found.key, url, resp.status_code)
        for url in CHANGE_URLS:
            assert (c.get(url.format(t=alpha["id"])).status_code == 200) is works, (found.key, url)
        if not works:
            for url in POSTS:
                assert c.post(url.format(t=alpha["id"])).status_code in (403, 404), (found.key, url)
        for url in ("/", f"/tenants/{alpha['id']}"):
            html = c.get(url, follow_redirects=True).get_data(as_text=True)
            assert ("Seats to bill" in html) is sees, (found.key, url)
            assert str(AGREED) not in html and PRICE not in html


def test_no_client_role_can_be_given_it():
    assert not {"billing.view", "billing.manage"} & permissions.CLIENT_KEYS
    for cap in ("billing.view", "billing.manage"):  # and of the staff ones, only those that look after an account
        assert {t.key for t in permissions.TEMPLATES if cap in t.capabilities} == {
            "administrator",
            "team_leader",
            "account_manager",
        }


def test_a_change_needs_the_client_too(db, app, alpha, two_tenants):
    """Someone who bills for one client can't reach another's, by the page or the ticked list."""
    role_user(db, "sam", "account_manager", tenants=(two_tenants[1],))
    c = app.test_client()
    login(c, "sam")
    for url in (*CLIENT_URLS, *CHANGE_URLS):
        assert c.get(url.format(t=alpha["id"])).status_code == 404
    for url in POSTS:
        assert c.post(url.format(t=alpha["id"])).status_code == 404
    resp = c.post("/seats/record", data={"month": this_month(), "tenants": [alpha["id"]], f"digest-{alpha['id']}": "x"})
    assert resp.status_code in (302, 403, 404) and not seat_records.history(db, alpha["id"])
    assert "Alpha Ltd" not in c.get("/seats", follow_redirects=True).get_data(as_text=True)


def test_taking_it_away_on_one_client_hides_that_client(db, app, alpha, two_tenants):
    uid = role_user(db, "sam", "account_manager", tenants=two_tenants)
    db.execute(
        "INSERT INTO user_access (user_id, tenant_id, capability, allow, created_at, created_by)"
        " VALUES (?, ?, 'billing.view', 0, ?, 'x')",
        (uid, alpha["id"], ago(0)),
    )
    c = app.test_client()
    login(c, "sam")
    for url in STAFF_URLS[:2]:
        said = c.get(url).get_data(as_text=True)
        assert "Bravo Inc" in said and "Alpha Ltd" not in said.split("client-switch")[0].replace("Switch client", ""), (
            url
        )
    assert [c.get(u.format(t=alpha["id"])).status_code for u in CLIENT_URLS] == [403] * 4
    data = {"month": this_month(), "tenants": [alpha["id"]], f"digest-{alpha['id']}": "x"}
    c.post("/seats/record", data=data)
    assert not seat_records.history(db, alpha["id"])


def test_an_update_gives_it_only_to_roles_still_as_they_came(db):
    sql = (Path(seats.__file__).parent / "migrations" / "0080_seats_to_bill.sql").read_text(encoding="utf-8")
    grants = "UPDATE roles" + sql.split("UPDATE roles", 1)[1]
    db.execute("UPDATE roles SET capabilities = '[\"export\"]', updated_at = NULL")
    db.execute("UPDATE roles SET updated_at = ? WHERE key = 'team_leader'", (ago(1),))
    db.executescript(grants)
    db.executescript(grants)  # nothing twice
    has = {r["key"]: json.loads(r["capabilities"]) for r in db.execute("SELECT key, capabilities FROM roles")}
    assert has.pop("account_manager") == ["export", "billing.view", "billing.manage"]
    assert all(caps == ["export"] for caps in has.values())


def test_what_was_agreed_is_on_these_pages_only(db, app, alpha, boss, cfg):
    """The activity log, the support package and every other place that shows stored things."""
    tid = alpha["id"]
    save_agreed(boss, tid, agreed_people=AGREED, price_people=PRICE)
    boss.post(
        f"/tenants/{tid}/seats/item",
        data={"line": "people", "key": "id-fay-fern", "counts": "always", "note": "Secret remark"},
    )
    record(boss, tid)
    private = (str(AGREED), f"{AGREED:,}", PRICE, "432199", "4,321.99", "Secret remark")
    log = " ".join(str(tuple(r)) for r in db.execute("SELECT * FROM audit_log"))
    assert "seats_agreed_changed" in log and "seats_recorded" in log and "seats_choice_changed" in log
    seat_records.refresh(db, alpha)
    elsewhere = [
        r["name"]
        for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE '%VIRTUAL%'")
        if r["name"] not in ("seat_agreements", "seat_choices", "seat_months")
    ]
    assert {"audit_log", "summary_cache"} <= set(elsewhere)
    for table in elsewhere:
        said = " ".join(str(tuple(r)) for r in db.execute(f"SELECT * FROM {table}"))
        assert not [p for p in private if p in said], table
    for url in ("/admin/audit", f"/tenants/{tid}", f"/search?q={AGREED}", "/upcoming", "/home/clients"):
        html = boss.get(url, follow_redirects=True).get_data(as_text=True).replace(f'value="{AGREED}"', "")
        assert not [p for p in private[1:] if p in html], url
    with zipfile.ZipFile(io.BytesIO(support.as_zip(support.build(db, cfg, include_identifiers=True)))) as z:
        said = " ".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())
    assert not [p for p in private if p in said]


def test_every_change_is_in_the_activity_log_without_the_numbers(db, alpha, boss):
    tid = alpha["id"]
    save_agreed(boss, tid, agreed_people=AGREED)
    boss.post(f"/tenants/{tid}/seats/rules", data={"guests": "1", "stale_days": "same"})
    boss.post("/admin/seats", data={"stale_days": "60"})
    rows = db.execute(
        "SELECT action, tenant_id, detail FROM audit_log WHERE action LIKE 'seats_%' ORDER BY id"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("seats_agreed_changed", tid, f"People from {this_month()}"),
        ("seats_rules_changed", tid, "Guests: Counted"),
        ("seats_rules_changed", None, "Computers not seen lately: Left out after 60 days"),
    ]


# -- The rules' pages -----------------------------------------------------------------------------------


def test_the_rules_for_all_clients_and_for_one(db, alpha, two_tenants, boss):
    assert "What counts as a seat" in page(boss, "/admin/seats")
    boss.post("/admin/seats", data={"lines": "people", "people": "enabled", "names": " scanner ,, Kiosk"})
    assert seats.rules(db) == seats.Rules(lines=("people",), people="enabled", names="scanner, Kiosk")
    url = f"/tenants/{alpha['id']}/seats/rules"
    assert "Same as all clients (Anyone who can sign in)" in page(boss, url)
    boss.post(url, data={"people": "licensed", "names": "", "names_from": "own", "lines": "same"})
    assert seats.rules(db, alpha["id"]) == seats.Rules(lines=("people",), people="licensed", names="")
    assert seats.rules(db, two_tenants[1]).people == "enabled"
    html = text_of(page(boss, "/admin/seats"))
    assert (
        "Clients with their own rules for seats" in html
        and "Who counts as a person: Anyone with a paid licence" in html
    )
    boss.post(url, data={"people": "same", "names_from": "same"})
    assert not client_settings.own(db, alpha["id"], client_settings.SEAT_KEYS)
    assert boss.post(url, data={"people": "everyone"}).status_code == 400
    assert boss.post("/admin/seats", data={"people": "same"}).status_code == 400


def test_defaults_and_overrides_shows_the_rules_and_leaves_changing_them_to_their_page(db, alpha, boss):
    set_rule(db, "guests", "1", alpha["id"])
    html = page(boss, f"/tenants/{alpha['id']}/overrides")
    assert "What counts as a seat" in html and f"/tenants/{alpha['id']}/seats/rules" in html
    data = {"key": "seats.guests", "action": "save", "value": "0"}
    assert boss.post(f"/tenants/{alpha['id']}/overrides", data=data).status_code == 400


# -- How long it's kept ---------------------------------------------------------------------------------


def test_names_go_and_the_figures_stay(db, alpha, boss, cfg):
    tid = alpha["id"]
    save_agreed(boss, tid, agreed_people=2, price_people=10)
    record(boss, tid)
    old = seats.shift(this_month(), -3)
    db.execute("UPDATE seat_months SET month = ?", (old,))
    record(boss, tid)
    assert seats.prune_names(db, 3, dry_run=True) == 0 and seats.prune_names(db, 2, dry_run=True) == 1
    assert seats.prune_names(db, None) == 0 and seats.prune_names(db, 2) == 1
    assert [r.named for r in seat_records.history(db, tid)] == [True, False]
    html = text_of(page(boss, f"/tenants/{tid}/seats?month={old}"))
    assert "no longer kept" in html and "£30.00" in html and "Ann Ash" not in html
    text = boss.get(f"/tenants/{tid}/seats.csv?month={old}").get_data(as_text=True)
    assert "no longer kept" in text and "Ann" not in text


def test_deleting_a_client_deletes_all_of_it(db, alpha, boss):
    tid = alpha["id"]
    save_agreed(boss, tid, agreed_people=2)
    boss.post(f"/tenants/{tid}/seats/item", data={"line": "people", "key": "id-fay-fern", "counts": "always"})
    boss.post(f"/tenants/{tid}/seats/rules", data={"names": "olive", "names_from": "own"})
    boss.post("/admin/seats", data={"names": "everywhere"})  # for all clients, so it stays in the log
    record(boss, tid)
    seat_records.overview(db, [alpha], this_month())
    delete_tenant(db, alpha, "boss")
    for table in ("seat_agreements", "seat_choices", "seat_months"):
        assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    logged = db.execute("SELECT detail FROM audit_log WHERE action IN ('seats_choice_changed', 'seats_rules_changed')")
    assert [r["detail"] for r in logged] == [REDACTED, REDACTED, "Other names that aren't people: everywhere"]
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        said = " ".join(str(v) for row in db.execute(f'SELECT * FROM "{table}"') for v in tuple(row)).casefold()
        assert not [w for w in ("fay fern", "fay-fern", "fay.fern", "olive") if w in said], table


def test_the_retention_setting_reaches_the_names(db, alpha, boss, cfg):
    assert retention.load(db, cfg).seat_months == 25
    record(boss, alpha["id"])
    db.execute("UPDATE seat_months SET month = ?", (seats.shift(this_month(), -26),))
    assert retention.dry_run(db, retention.plan(db, cfg), cfg.timezone)["seat_months"] == 1
    assert not client_settings.own(db, alpha["id"], ["retention.seat_months"])
    client_settings.save(db, alpha["id"], "retention.seat_months", "30", "boss")
    assert retention.dry_run(db, retention.plan(db, cfg), cfg.timezone)["seat_months"] == 0
