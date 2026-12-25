"""Leaving dates (leaving.py): a day and a note on somebody's page, Coming up until they go, and the morning after,
whoever looks after it hears if the account is still open. Only staff who can open People see any of it."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from officesentry import (
    client_portal,
    formatting,
    item_states,
    leaver_alerts,
    leaving,
    mailer,
    store,
    support,
    upcoming,
)
from officesentry.schedule import TickContext
from tests.conftest import login as sign_in
from tests.test_roles import role_user

ISO = "%Y-%m-%dT%H:%M:%SZ"
LEE, SUE, BOSS = (f"{n}ee00000-0000-4000-8000-00000000000{n}" for n in (1, 2, 3))
SKU = "cbdc14ab-d96c-4c30-b9f4-6ada7cdc1d46"
NOW = datetime.now(UTC)
TODAY = NOW.date()


def login(client, username) -> None:
    client.post("/logout")
    sign_in(client, username)


def read(db, tenant_id, collector, *objects, at: datetime | None = None, status="succeeded") -> None:
    """One stored read of (kind, id, data), begun and finished at ``at``."""
    when = (at or datetime.now(UTC)).strftime(ISO)
    run = db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, started_at, finished_at, object_count)"
        " VALUES (?, ?, ?, 'manual', ?, ?, ?, ?)",
        (tenant_id, collector, status, when, when, when, len(objects)),
    ).lastrowid
    for kind, object_id, data in objects:
        store.add_objects(db, run, kind, [(object_id, data)])


def user(uid, name, enabled=True, *skus):
    upn = f"{name.split()[0].lower()}@contoso.example"
    data = {"userPrincipalName": upn, "displayName": name, "userType": "Member"}
    return "user", uid, data | {"accountEnabled": enabled, "skuIds": list(skus)}


def accounts(db, tenant_id, lee: bool | None = True, at=None, status="succeeded") -> None:
    people = [user(SUE, "Sue Park"), user(BOSS, "Bo Reyes")]
    if lee is not None:
        people.append(user(LEE, "Lee Marsh", lee, SKU))
    read(db, tenant_id, "users", *people, at=at, status=status)


def items(db, tenant_id, now=None, leavers=lambda t: True) -> list[upcoming.Item]:
    found = upcoming.collect(db, [store.get_tenant(db, tenant_id)], now, leavers=leavers).items
    return [i for i in found if i.type == upcoming.LEAVER]


@pytest.fixture
def alpha(db, two_tenants):
    accounts(db, two_tenants[0])
    return two_tenants[0]


@pytest.fixture
def dana(db, alpha):
    """On the second line, at Alpha alone."""
    return role_user(db, "dana@msp.example", "second_line", tenants=[alpha])


def post(client, tenant_id, uid=LEE, day=None, **form):
    form = {"last_day": (day or TODAY + timedelta(days=4)).isoformat(), "note": "", "to": ""} | form
    return client.post(f"/tenants/{tenant_id}/users/{uid}/leaving", data=form, follow_redirects=True)


# -- The day ----------------------------------------------------------------------------------------------


def test_the_last_day_ends_at_midnight_where_the_msp_is():
    friday = date(2027, 1, 8)
    with formatting.using(formatting.Display(zone="America/Los_Angeles")):
        over = leaving.over_at(friday)
        assert over == datetime(2027, 1, 9, 8, tzinfo=UTC)
        began, now = over - timedelta(hours=1), over + timedelta(hours=1)
        # Saturday in UTC, and still Friday afternoon there.
        assert leaving.state(friday, True, True, began, True, began) == leaving.LEAVING
        assert leaving.state(friday, True, True, began, True, now) == leaving.UNCHECKED
        assert leaving.state(friday, True, True, over, True, now) == leaving.OPEN


@pytest.mark.parametrize(
    ("enabled", "found", "whole", "expected"),
    [
        (True, True, True, leaving.OPEN),
        (False, True, True, leaving.CLOSED),
        (None, True, True, leaving.UNCHECKED),  # Microsoft didn't say
        (None, False, True, leaving.GONE),
        (None, False, False, leaving.UNCHECKED),  # a read that was cut short proves nothing
    ],
)
def test_only_a_read_that_says_so_closes_it(enabled, found, whole, expected):
    after = leaving.over_at(TODAY - timedelta(days=1))
    now = after + timedelta(hours=3)
    assert leaving.state(TODAY - timedelta(days=1), enabled, found, after, whole, now) == expected


# -- Coming up --------------------------------------------------------------------------------------------


def test_coming_up_says_what_they_leave_behind(db, alpha):
    lee = "lee@contoso.example"
    read(db, alpha, "tenant_profile", ("subscribed_sku", SKU, {"skuId": SKU, "skuPartNumber": "SPB"}))
    box = {"PrimarySmtpAddress": "sales@contoso.example", "RecipientTypeDetails": "SharedMailbox"}
    right = {"mailboxId": "box", "mailbox": "sales@contoso.example", "User": lee}
    read(db, alpha, "mailboxes", ("mailbox", "box", box), ("mailbox_permission", "p", right))
    laptop = {"userPrincipalName": lee, "deviceName": "LT-LEE", "operatingSystem": "Windows"}
    read(db, alpha, "devices", ("managed_device", "d", laptop), ("intune_status", "s", {"available": True}))
    mine = {"displayName": "Sales", "isTeam": True, "examined": True, "enabledOwnerCount": 1, "owners": [{"upn": lee}]}
    shared = mine | {"displayName": "All", "enabledOwnerCount": 2}
    read(db, alpha, "groups", ("group", "g1", mine), ("group", "g2", shared))
    manager = {"manager": {"id": LEE}}
    read(db, alpha, "user_details", ("person", SUE, manager), ("person", BOSS, manager), ("person", LEE, {}))
    leaving.say(db, alpha, LEE, TODAY + timedelta(days=4), "", "dana")
    (item,) = items(db, alpha)
    assert (item.title, item.days, item.window) == ("Lee Marsh leaves", 4, upcoming.DAYS_7)
    assert item.detail == (
        "Leaves behind 1 licence, access to 1 other mailbox, 1 device, 1 team or group only they own and 2 people who "
        "report to them."
    )


def test_what_was_not_read_is_said(db, alpha):
    leaving.say(db, alpha, LEE, TODAY, "", "dana")
    assert "Not checked, because it couldn't be read: " in items(db, alpha)[0].detail


def test_they_are_still_there_the_day_after_only_while_the_account_is_open(db, alpha):
    """What the piece is for: nobody closed the account, and it shows up by itself."""
    last = TODAY - timedelta(days=1)
    over = leaving.over_at(last)
    accounts(db, alpha, at=over - timedelta(hours=2))
    leaving.say(db, alpha, LEE, last, "", "dana")
    (item,) = items(db, alpha)
    assert item.title == "Lee Marsh has left" and "isn't known" in item.detail and item.window == upcoming.NOW

    accounts(db, alpha, at=over)
    (item,) = items(db, alpha)
    assert item.title == "Lee Marsh has left and can still sign in" and item.severity == "high"

    accounts(db, alpha, lee=False)
    assert items(db, alpha) == []
    accounts(db, alpha, lee=True)  # somebody opened it again
    assert len(items(db, alpha)) == 1
    accounts(db, alpha, lee=None)
    assert items(db, alpha) == []


def test_a_stored_row_never_hides_a_date_set_since(db, alpha):
    assert items(db, alpha) == []  # stored
    leaving.say(db, alpha, LEE, TODAY, "", "dana")
    assert len(items(db, alpha)) == 1
    leaving.forget(db, alpha, LEE)
    leaving.say(db, alpha, SUE, TODAY, "", "dana")
    assert [i.title for i in items(db, alpha)] == ["Sue Park leaves"]


def test_nobody_is_named_unless_the_caller_says_who_may_see_it(db, alpha):
    leaving.say(db, alpha, LEE, TODAY, "", "dana")
    assert items(db, alpha, leavers=None) == [] and items(db, alpha, leavers=lambda t: False) == []


# -- The page --------------------------------------------------------------------------------------------


def test_setting_a_date_puts_it_on_the_page_coming_up_today_and_my_work(client, db, alpha, dana):
    login(client, "dana@msp.example")
    path = f"/tenants/{alpha}/users/{LEE}"
    assert client.get(path).get_data(as_text=True).count("Set a leaving date") == 1
    page = post(client, alpha, note="Sue takes over <mail>", to=str(dana)).get_data(as_text=True)
    assert "Leaves in 4 days." in page and "Sue takes over &lt;mail&gt;" in page
    assert "dana@msp.example looks after it." in page and 'id="part-reclaim"' in page
    for where in ("/upcoming", "/today", "/my-work"):
        assert "Lee Marsh leaves" in client.get(where).get_data(as_text=True), where
    logged = db.execute("SELECT detail FROM audit_log WHERE action = 'leaving_date_set'").fetchone()[0]
    assert "lee@contoso.example" in logged and "Sue" not in logged

    page = post(client, alpha, remove="1").get_data(as_text=True)
    assert "Set a leaving date" in page and "Leaves in" not in page
    assert "Lee Marsh leaves" not in client.get("/my-work").get_data(as_text=True)
    assert not db.execute("SELECT 1 FROM item_state").fetchone()


@pytest.mark.parametrize("day", ["", "friday", "2020-01-01", (TODAY + timedelta(days=400)).isoformat()])
def test_a_day_that_cannot_be_one_is_not_saved(client, db, alpha, dana, day):
    login(client, "dana@msp.example")
    assert "Pick a last day" in post(client, alpha, last_day=day, to=str(dana)).get_data(as_text=True)
    assert leaving.of_client(db, alpha) == []


def test_it_only_goes_to_somebody_who_can_open_the_clients_people(client, db, alpha, dana):
    accounts_only = role_user(db, "acc", "account_manager", tenants=[alpha])
    elsewhere = role_user(db, "elsewhere", "second_line", tenants=[])
    login(client, "dana@msp.example")
    for who in (accounts_only, elsewhere, 999, ""):
        assert "Pick who looks after it" in post(client, alpha, to=str(who)).get_data(as_text=True)
    post(client, alpha, to=str(role_user(db, "firsty", "first_line", tenants=[alpha])))
    # The menu on Coming up doesn't get round it, nor does naming the item under another kind.
    key = leaving.key_of(LEE)
    for named in (f"due:{upcoming.LEAVER}", f"due:{upcoming.TRIAL}"):
        form = {"key": named, "item": key, "to": str(accounts_only)}
        client.post(f"/tenants/{alpha}/work/hand", data=form)
    holder = db.execute("SELECT handed_to FROM item_state WHERE item_key = ?", (key,)).fetchone()[0]
    assert holder not in (accounts_only, None)
    login(client, "firsty")
    assert "Lee Marsh leaves" in client.get("/my-work").get_data(as_text=True)


def test_who_cannot_open_people_never_sees_it(client, db, alpha, dana):
    login(client, "dana@msp.example")
    post(client, alpha, to=str(dana))
    role_user(db, "acc", "account_manager", tenants=[alpha])
    login(client, "acc")
    for where in ("/upcoming", "/upcoming.csv", "/today", "/my-work", "/board"):
        resp = client.get(where)
        assert resp.status_code == 200 and "Lee Marsh" not in resp.get_data(as_text=True), where
    form = {"key": f"due:{upcoming.SUBSCRIPTION}", "item": leaving.key_of(LEE)}
    assert client.post(f"/tenants/{alpha}/work/in-hand", data=form).status_code == 404
    form["key"] = f"due:{upcoming.LEAVER}"
    assert client.post(f"/tenants/{alpha}/work/in-hand", data=form).status_code == 403
    login(client, "dana@msp.example")
    assert "Lee Marsh leaves" in client.get("/upcoming.csv").get_data(as_text=True)
    assert "Lee Marsh" not in client.get("/board").get_data(as_text=True)


def test_a_clients_own_people_see_nothing_of_it(client, db, alpha):
    leaving.say(db, alpha, LEE, TODAY, "Being let go", "dana")
    client_portal.save(db, client_portal.EVERYTHING, "admin")
    role_user(db, "theirs", "client_viewer", tenants=[alpha])
    login(client, "theirs")
    page = client.get(f"/tenants/{alpha}/users/{LEE}").get_data(as_text=True)
    assert "Lee Marsh" in page
    assert not any(said in page for said in ("Being let go", "leaving date", "Leaves today", "Before you close"))
    assert post(client, alpha).status_code == 403


def test_a_date_months_away_keeps_who_looks_after_it(client, db, alpha, dana):
    login(client, "dana@msp.example")
    post(client, alpha, day=TODAY + timedelta(days=200), to=str(dana))
    client.get("/today")  # which forgets who holds what isn't on Coming up any more
    assert db.execute("SELECT handed_to FROM item_state").fetchone()[0] == dana


def test_in_hand_or_snoozed_before_the_day_is_no_answer_after_it(db, alpha, dana):
    last = TODAY - timedelta(days=1)
    before, after = ((leaving.over_at(last) + timedelta(minutes=n)).strftime(ISO) for n in (-5, 5))
    leaving.say(db, alpha, LEE, last, "", "dana")
    said = {"in_hand_by": "dana", "snoozed_by": "dana", "snoozed_until": "2999-01-01T00:00:00Z", "handed_to": dana}
    item_states.keep(db, alpha, leaving.key_of(LEE), in_hand_at=before, snoozed_at=before, **said)
    row = item_states.of(item_states.load(db, [alpha]), items(db, alpha)[0])
    assert (row["in_hand_at"], row["snoozed_until"], row["handed_to"]) == (None, None, dana)
    item_states.keep(db, alpha, leaving.key_of(LEE), in_hand_at=after, snoozed_at=after)
    row = item_states.of(item_states.load(db, [alpha]), items(db, alpha)[0])
    assert row["in_hand_at"] == after and row["snoozed_until"]


# -- The morning after ------------------------------------------------------------------------------------


@pytest.fixture
def sent(app, db, vault, monkeypatch):
    """Runs the job, and gives what it emailed."""
    out, state = [], {"error": None}

    def send(conn, vault, email, *, once_key=None, tenant_id=None):
        if state["error"]:
            raise mailer.MailError(state["error"])
        out.append(email)
        return "smtp"

    monkeypatch.setattr(mailer, "send", send)
    monkeypatch.setattr(mailer, "is_configured", lambda s: True)

    def tick():
        out.clear()
        cfg = SimpleNamespace(base_url="https://portal.example")
        leaver_alerts.tick(TickContext(app=app, conn=db, vault=vault, cfg=cfg, now=datetime.now(UTC)))
        return list(out)

    tick.state = state
    return tick


def gone_yesterday(db, tenant_id, holder=None, by="dana@msp.example") -> None:
    leaving.say(db, tenant_id, LEE, TODAY - timedelta(days=1), "Being let go", by)
    if holder:
        item_states.keep(db, tenant_id, leaving.key_of(LEE), handed_to=holder)


def test_whoever_looks_after_it_is_told_once(db, alpha, dana, sent):
    firsty = role_user(db, "firsty@msp.example", "first_line", tenants=[alpha])
    accounts(db, alpha, at=leaving.over_at(TODAY - timedelta(days=1)) - timedelta(hours=1))
    gone_yesterday(db, alpha, firsty)
    assert sent() == []  # not read since they left
    accounts(db, alpha)
    (email,) = sent()
    assert (
        email.to == ["firsty@msp.example"]
        and "somebody who left" in email.subject
        and "Lee Marsh has left" in email.text
    )
    assert f"/tenants/{alpha}/users/{LEE}#leaving" in email.text and "Being let go" not in email.text + email.html
    accounts(db, alpha, at=datetime.now(UTC) + timedelta(seconds=5))
    assert sent() == []


def test_a_closed_account_tells_nobody_and_one_opened_again_does(db, alpha, dana, sent):
    accounts(db, alpha, lee=False)
    gone_yesterday(db, alpha)
    assert sent() == []
    accounts(db, alpha, at=datetime.now(UTC) + timedelta(seconds=5))
    assert [e.to for e in sent()] == [["dana@msp.example"]]


def test_an_email_that_failed_goes_after_the_next_read(db, alpha, dana, sent):
    gone_yesterday(db, alpha)
    sent.state["error"] = "The mail server refused"
    assert sent() == []
    sent.state["error"] = None
    assert sent() == []  # not every minute
    accounts(db, alpha, at=datetime.now(UTC) + timedelta(seconds=5))
    assert len(sent()) == 1


def test_who_lost_the_client_is_not_told_and_the_team_is(db, alpha, dana, sent):
    gone_yesterday(db, alpha, dana)
    db.execute("DELETE FROM user_tenants WHERE user_id = ?", (dana,))
    for address in ("help@msp.example", "dana@msp.example"):
        db.execute("INSERT INTO contacts (name, email, created_at) VALUES ('', ?, ?)", (address, NOW.strftime(ISO)))
    assert [e.to for e in sent()] == [["help@msp.example"]]


def test_a_paused_client_and_another_day_are_left_alone(db, alpha, dana, sent):
    gone_yesterday(db, alpha)
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (alpha,))
    assert sent() == []
    db.execute("UPDATE tenants SET enabled = 1 WHERE id = ?", (alpha,))
    leaving.say(db, alpha, LEE, TODAY + timedelta(days=2), "", "dana@msp.example")
    assert sent() == []


# -- Where a name could travel further ---------------------------------------------------------------------


def test_a_download_of_their_page_does_not_say_they_are_leaving(client, db, alpha, dana):
    login(client, "dana@msp.example")
    before = client.get(f"/tenants/{alpha}/users/{LEE}.xlsx").data
    post(client, alpha, to=str(dana))
    assert "part-reclaim" in client.get(f"/tenants/{alpha}/users/{LEE}").get_data(as_text=True)
    after, asked = (client.get(f"/tenants/{alpha}/users/{LEE}.xlsx{q}").data for q in ("", "?leaver=1"))
    assert sheets(before) == sheets(after) != sheets(asked)


def ticket(client, tenant_id, query="") -> str:
    """What *Copy for a ticket* at the top of their page copies."""
    page = client.get(f"/tenants/{tenant_id}/users/{LEE}{query}").get_data(as_text=True)
    return page.split('data-copy-text="', 1)[1].split('"', 1)[0]


def test_a_ticket_about_them_does_not_say_they_are_leaving(client, db, alpha, dana):
    login(client, "dana@msp.example")
    before = ticket(client, alpha)
    post(client, alpha, to=str(dana))
    assert "checklist" not in before and ticket(client, alpha) == before
    assert "The leaver checklist on the page lists them" in ticket(client, alpha, "?leaver=1")


def sheets(data: bytes) -> list[str]:
    return load_workbook(BytesIO(data)).sheetnames


def change(db, user_id, capability, allow, tenant_id=None) -> None:
    """One capability given to or taken from somebody, on one client or everywhere."""
    db.execute(
        "INSERT INTO user_access (user_id, capability, tenant_id, allow, created_at) VALUES (?, ?, ?, ?, '')",
        (user_id, capability, tenant_id, allow),
    )


def test_the_activity_log_names_them_only_to_who_opens_people(client, db, alpha, dana):
    login(client, "dana@msp.example")
    post(client, alpha, to=str(dana))
    client.post(
        f"/tenants/{alpha}/today/hand",
        data={"key": f"due:{leaving.KIND}", "item": leaving.key_of(LEE), "to": str(dana)},
    )
    change(db, dana, "activity_log.read", 1)
    pages = [client.get(f"/admin/activity{ext}").get_data(as_text=True) for ext in ("", ".csv")]
    assert all("lee@contoso.example" in p and "Lee Marsh leaves" in p for p in pages)
    change(db, dana, "reports.people", 0, alpha)
    for page in (client.get(f"/admin/activity{ext}").get_data(as_text=True) for ext in ("", ".csv")):
        assert "lee@contoso" not in page and "Lee Marsh" not in page and "Somebody leaving." in page


def test_a_support_package_does_not_name_them(client, cfg, db, alpha, dana):
    login(client, "dana@msp.example")
    post(client, alpha, to=str(dana))
    client.post(
        f"/tenants/{alpha}/today/hand",
        data={"key": f"due:{leaving.KIND}", "item": leaving.key_of(LEE), "to": str(dana)},
    )
    assert "Lee Marsh" in db.execute("SELECT detail FROM audit_log WHERE action = 'item_handed'").fetchone()[0]
    said = support.build(db, cfg).files["activity.json"].decode()
    assert "item_handed" in said and "Lee Marsh" not in said


# -- Keeping it --------------------------------------------------------------------------------------------


def test_a_date_goes_a_while_after_the_account_is_closed_and_not_before(db, alpha):
    leaving.say(db, alpha, LEE, TODAY - timedelta(days=100), "", "dana")
    leaving.say(db, alpha, SUE, TODAY - timedelta(days=5), "", "dana")
    assert leaving.prune(db, datetime.now(UTC)) == 0  # still open
    accounts(db, alpha, lee=False)
    assert leaving.prune(db, datetime.now(UTC)) == 1
    assert [w.user_id for w in leaving.of_client(db, alpha)] == [SUE]
