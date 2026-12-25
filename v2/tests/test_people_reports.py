"""The two documents about people: one person's PDF in short (``profile.brief``) and everyone at a client in one
(``reports/everyone.py``). Short must never mean something went missing without a word, a figure must be the one its
own page has, and neither may tell a reader what they can't open."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from officesentry import client_portal, store
from officesentry.reports import data_reports, everyone, people_first
from officesentry.reports import profile as profiles
from officesentry.reports.data_reports import Many, Section, everything
from officesentry.reports.profile.base import Attention, Part, Profile
from tests import usagedata as ud
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.test_collectors import SKUS, USERS
from tests.test_people_and_leavers import EMAIL_ONLY, _xlsx_text, person, reader, seed

STANDARD = {
    **SKUS[0],
    "skuId": "sku-standard",
    "skuPartNumber": "O365_BUSINESS_PREMIUM",
    "servicePlans": [],
}
SETUP = "Add app role assignment to service principal"


@pytest.fixture
def alpha(db, two_tenants):
    seed(db, two_tenants[0])
    return two_tenants[0]


def whole(db, tenant_id: int, **kw) -> everyone.Everyone:
    return everyone.build(db, store.get_tenant(db, tenant_id), **kw)


def profile_with(*tables: Section, key: str = "activity") -> Profile:
    part = Part(key, "Admin activity", tables=list(tables))
    return Profile(
        {"id": 1, "name": "Alpha"}, "u1", {}, datetime(2026, 10, 30, tzinfo=UTC), "Ann", "ann@x.com", parts=[part]
    )


# -- One person -----------------------------------------------------------------------------------------------


def changes(*rows: tuple[str, str, str, str], flags=None) -> Section:
    """Admin changes, newest first, as the page has them."""
    made = [[f"2026-10-{30 - n:02d} 09:00", *row] for n, row in enumerate(rows)]
    columns = ["When (UTC)", "Change", "By", "Target", "Detail"]
    return Section("Admin changes in the last 120 days", columns, made, list(flags or [None] * len(made)))


def test_repeated_admin_changes_are_one_line_that_counts_them():
    rows = [(SETUP, "ann@x.com", f"App {n % 2}", f"Permission.{n}") for n in range(20)]
    rows.insert(5, ("Reset password", "bob@x.com", "Ann", ""))
    (table,) = profiles.brief(profile_with(changes(*rows))).wide
    assert [r[:4] for r in table.rows] == [
        [SETUP, "ann@x.com", 20, "2026-10-30 09:00"],
        ["Reset password", "bob@x.com", 1, "2026-10-25 09:00"],
    ]
    assert table.rows[0][-1] == "Permission.0, Permission.1, Permission.2 and 17 more"
    assert table.cut == "All 21 changes, with the same change by the same person joined."


def test_a_change_to_review_is_never_the_one_left_out():
    rows = [(f"Change {n}", "ann@x.com", "", "") for n in range(20)]
    brief = profiles.brief(profile_with(changes(*rows, flags=[None] * 19 + ["high"])))
    (table,) = brief.wide
    assert table.rows[0][0] == "Change 19" and table.flags[0] == "high" and len(table.rows) == 8
    assert table.cut.startswith("20 changes in all. These are 8 of them")
    assert brief.shortened == ["Admin changes in the last 120 days (20 rows)"]


def test_the_same_change_by_two_people_is_two_lines():
    (table,) = profiles.brief(profile_with(changes((SETUP, "a@x.com", "", ""), (SETUP, "b@x.com", "", "")))).wide
    assert [r[1] for r in table.rows] == ["a@x.com", "b@x.com"] and not table.cut


def timeline(*events: tuple[str, str | None]) -> Section:
    """Oldest first, as the page has it."""
    rows = [[f"{n + 1} Oct 2026", "Sign-in", words] for n, (words, _) in enumerate(events)]
    return Section("Timeline", ["When", "Area", "What happened"], rows, [flag for _, flag in events])


def test_the_timeline_keeps_what_is_worth_a_look_newest_first():
    events = [("Risky", "high"), *[(f"Changed {n}", None) for n in range(12)], ("Abroad", "medium")]
    lately = profiles.brief(profile_with(timeline(*events, ("Abroad", "medium")), key="timeline")).lately
    assert [r[2] for r in lately.rows] == ["Abroad (2 times, this is the latest)", "Risky"]
    assert lately.rows[0][0] == "15 Oct 2026"
    assert lately.cut == "15 events in all. These are the ones worth a look, newest first."


def test_the_worst_event_stays_however_old_it_is():
    events = [("Stolen", "critical"), *[(f"Abroad {n}", "medium") for n in range(20)]]
    lately = profiles.brief(profile_with(timeline(*events), key="timeline")).lately
    assert len(lately.rows) == 8 and lately.rows[-1][2] == "Stolen"
    assert lately.cut == "21 events in all. These are the 8 to look at first, of 21 worth a look, newest first."


def test_a_quiet_timeline_shows_its_newest():
    lately = profiles.brief(profile_with(timeline(*[(f"Changed {n}", None) for n in range(12)]), key="timeline")).lately
    assert [r[2] for r in lately.rows] == [f"Changed {n}" for n in range(11, 3, -1)]
    assert "12 events in all. These are the newest" in lately.cut


def test_a_long_table_keeps_its_worst_rows_and_says_so():
    table = Section("Devices", ["Device"], [[f"PC-{n}"] for n in range(12)], [None] * 11 + ["high"])
    brief = profiles.brief(profile_with(table))
    ((cut,),) = [b.tables for b in brief.blocks if b.tables]
    assert cut.rows[-1] == ["PC-11"] and len(cut.rows) == 8
    assert cut.cut == "8 of 12 shown, the ones to review first." and brief.shortened == ["Devices (12 rows)"]


def test_every_part_of_the_page_is_somewhere_in_the_document(db, alpha):
    """In full, cut with a count, empty or not checked, but always named."""
    for uid in ("u1", "p1", "p5"):
        profile = profiles.build(db, store.get_tenant(db, alpha), uid, opens=everything)
        brief = profiles.brief(profile)
        assert brief.attention == profile.attention
        named = {b.title for b in brief.blocks} | {t for t, _ in brief.nothing + brief.unchecked}
        named |= {p.title for p in profile.parts if p.key == "timeline" and brief.lately}
        for part in profile.parts:
            assert part.title in named or any(t.title in {w.title for w in brief.wide} for t in part.tables), part.title
        shown = [*([brief.lately] if brief.lately else []), *(t for b in brief.blocks for t in b.tables), *brief.wide]
        for table in shown:
            assert table.cut or len(table.rows) == len(table.uncut.rows), table.title


def test_everything_to_act_on_says_what_to_do(db, alpha):
    told = 0
    for uid in ("u1", "u2", "p1", "p2", "p3", "p5"):
        for item in profiles.build(db, store.get_tenant(db, alpha), uid, opens=everything).attention:
            assert item.todo, item.text
            assert item.found and not item.found.endswith(item.todo), item.text
            told += 1
    assert told > 10


def test_what_to_do_is_said_once():
    in_text = Attention("high", "The mailbox forwards. Turn it off.", todo="Turn it off.")
    apart = Attention("high", "The mailbox forwards.", todo="Turn it off.")
    assert (in_text.found, in_text.says_more) == ("The mailbox forwards.", "")
    assert (apart.found, apart.says_more) == ("The mailbox forwards.", "Turn it off.")


def test_the_pdf_says_what_to_do_and_leaves_out_nothing_quietly(client, db, alpha, monkeypatch):
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)  # the PDF's own HTML
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/users/p1.pdf").get_data(as_text=True).replace("<wbr>", "")
    assert "What to do" in page and "priya@home.example" in page and "Priya Shah" in page
    assert client.get(f"/tenants/{alpha}/users/nobody.pdf").status_code == 404


# -- Everyone -------------------------------------------------------------------------------------------------


def test_the_figures_are_the_ones_their_own_pages_have(db, alpha):
    tenant = store.get_tenant(db, alpha)
    report = whole(db, alpha)
    rows, tiles = profiles.directory(db, tenant)
    first = data_reports.build(db, tenant, "people-first", opens=everything)
    figure = next(t for t in first.tiles if t.label == everyone.FIRST_FIGURE)
    assert [(t.label, t.value) for t in report.tiles] == [
        (figure.label, figure.value),
        *((t.label, t.value) for t in tiles),
    ]
    assert figure.value == len(report.first.rows) == sum(bool(line.first) for line in report.lines) > 0
    assert Counter(line.row.id for line in report.lines) == Counter(r.id for r in rows)
    members = [r for r in rows if r.enabled and r.kind != "Guest"]
    assert sum(n for _, n, _ in report.mfa) == len(members)
    assert sum(n for _, n, _ in report.seen) == report.can_sign_in == sum(r.enabled for r in rows)


def test_a_line_says_what_the_persons_own_page_says(db, alpha):
    tenant = store.get_tenant(db, alpha)
    for line in whole(db, alpha).lines:
        parts = {p.key: p for p in profiles.build(db, tenant, line.row.id, opens=everything).parts}
        held = [str(r[0]) for t in parts["licences"].tables for r in t.rows]
        assert list(line.licences.parts) == held, line.row.name
        devices = [f for t in parts["devices"].tables if "Devices" in t.title or t.title == "Managed" for f in t.flags]
        if devices:
            assert line.devices == len(devices), line.row.name


def test_a_small_client_has_everybody_and_a_big_one_the_ones_to_look_at(db, alpha):
    report = whole(db, alpha)
    assert report.everybody and report.listed == report.lines and not report.listed_note
    quiet = replace(report.lines[0], first="", flag=None, device_problems=0)
    quiet.row = replace(quiet.row, findings=0, mfa_tone="ok", roles=Many([]))
    noisy = replace(quiet, flag="high", first="Something looks wrong now")
    report.lines = [quiet] * 1000 + [noisy] * 130
    assert len(report.listed) == everyone.LINES and all(line is noisy for line in report.listed)
    assert "1,130 accounts" in report.listed_note and "the 100 to look at first of 130" in report.listed_note
    assert "the other 1,000" in report.listed_note
    assert len(report.as_report().sections[-1].rows) == 1130  # the spreadsheet has everybody


def test_the_people_named_are_cut_with_a_count(db, alpha):
    report = whole(db, alpha)
    report.first = Section(everyone.FIRST_FIGURE, ["Name"], [[n] for n in range(60)], ["high"] * 60)
    assert len(report.named.rows) == everyone.FIRST and report.named.cut.startswith("The first 25 of 60")


def test_what_was_not_read_is_never_a_clean_answer(db, two_tenants):
    alpha, bravo = two_tenants
    assert whole(db, bravo) is None  # nothing collected
    seed(db, alpha)
    db.execute(
        "DELETE FROM runs WHERE collector IN ('mfa_registration', 'conditional_access', 'admin_roles', 'devices')"
    )
    report = whole(db, alpha)
    assert {t.label: t.value for t in report.tiles}["No MFA at all"] == "Not checked"
    assert not any(words == "Protected" for words, _, _ in report.mfa)
    assert all(line.devices is None for line in report.lines)
    assert any("Somebody could be missing" in n for n in report.notes)
    assert any("Which device is whose isn't known" in n for n in report.notes)


def _documents(client, tenant_id: int) -> dict[str, str]:
    pdf, book = (client.get(f"/tenants/{tenant_id}/users.{kind}") for kind in ("pdf", "xlsx"))
    assert (pdf.status_code, book.status_code) == (200, 200)
    return {"pdf": pdf.get_data(as_text=True).replace("<wbr>", ""), "xlsx": _xlsx_text(book.data)}


@pytest.fixture
def as_html(monkeypatch):
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)


def test_a_report_you_cannot_open_is_left_out(client, db, alpha, as_html):
    reader(db, "all", alpha, role="team_leader")
    reader(db, "noemail", alpha, "reports.email", role="team_leader")
    for who, sees in (("all", True), ("noemail", False)):
        login(client, who)
        for kind, text in _documents(client, alpha).items():
            assert "Priya Shah" in text and ("priya@home.example" in text) is sees, (who, kind)
            assert sees or not any(words in text for words in EMAIL_ONLY), kind
        client.post("/logout")


def test_a_clients_own_people_get_only_what_is_shared(client, db, alpha, as_html):
    make_user(db, "clare", role="client", tenants=(alpha,))
    login(client, "clare")
    choice = client_portal.Choice(frozenset(), frozenset(), frozenset())
    client_portal.save(db, choice, "admin", tenant_id=alpha)
    for kind in ("pdf", "xlsx"):
        assert client.get(f"/tenants/{alpha}/users.{kind}").status_code in (403, 404)
    client_portal.save(db, replace(choice, pages=frozenset({"users"})), "admin", tenant_id=alpha)
    for kind, text in _documents(client, alpha).items():
        assert "Priya Shah" in text and "Something looks wrong now" not in text, kind
        assert people_first.TODO not in text, kind
        assert "can&#39;t open" not in text and "can't open" not in text, kind  # nor which reports there are
        assert "shared with you" in text, kind


@pytest.mark.parametrize(
    ("shared", "costs", "devices"),
    [((), False, False), (("licences",), True, False), (("subscriptions",), True, False), (("devices",), False, True)],
)
def test_costs_and_devices_come_only_with_a_report_that_has_them(client, db, alpha, as_html, shared, costs, devices):
    db.execute("INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 18.4, '2026')")
    db.commit()
    everybody = whole(db, alpha)
    assert any(line.cost for line in everybody.lines) and any(line.devices for line in everybody.lines)
    make_user(db, "clare", role="client", tenants=(alpha,))
    login(client, "clare")
    choice = client_portal.Choice(frozenset({"users"}), frozenset(shared), frozenset())
    client_portal.save(db, choice, "admin", tenant_id=alpha)
    text = _documents(client, alpha)
    assert ("A month</th>" in text["pdf"], "Licences / month" in text["xlsx"]) == (costs, costs)
    assert ("Devices</th>" in text["pdf"], "Devices with problems" in text["xlsx"]) == (devices, devices)
    amounts = {str(line.cost) for line in everybody.lines if line.cost}
    assert any(amount in text["pdf"] for amount in amounts) is costs
    assert all(t.count("shared with you") >= 1 and "left out, because" not in t for t in text.values())


@pytest.fixture
def priced(db, alpha):
    """The licence Priya and Sam have, at £18.40 a month."""
    db.execute("INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 18.4, '2026')")
    db.commit()
    return alpha


def _about_one_person(client, db, tenant_id: int) -> dict[str, str]:
    """Everywhere one person's licences are listed: their page and its copies, the leaver checklist, a finding."""
    page = f"/tenants/{tenant_id}/users/p1"
    seen = {}
    urls = {"page": page, "leaver": f"{page}?leaver=1", "pdf": f"{page}.pdf", "signoff": f"{page}/leaver.pdf"}
    for name, url in urls.items():
        answer = client.get(url)
        assert answer.status_code == 200, name
        seen[name] = answer.get_data(as_text=True).replace("<wbr>", "")
    seen["xlsx"] = _xlsx_text(client.get(f"{page}.xlsx").data)
    found = db.execute(
        "SELECT id FROM findings WHERE tenant_id = ? AND rule_key = 'phishing_training' AND object_id = 'p4'",
        (tenant_id,),
    ).fetchone()
    answer = client.get(f"/tenants/{tenant_id}/findings/{found['id']}")
    assert answer.status_code == 200
    seen["finding"] = answer.get_data(as_text=True)
    return seen


def _says_costs(text: str) -> bool:
    """The spreadsheet holds an amount as a number, so it's looked for without its sign too."""
    found = re.search(r"\b18\.40?\b|£|Cost / month|no price yet", text)
    return bool(found)


@pytest.mark.parametrize(("shared", "costs"), [((), False), (("licences",), True), (("subscriptions",), True)])
def test_one_persons_costs_come_only_with_a_report_that_has_them(client, db, priced, as_html, shared, costs):
    make_user(db, "clare", role="client", tenants=(priced,))
    choice = client_portal.Choice(frozenset({"users", "findings"}), frozenset(shared), frozenset())
    client_portal.save(db, choice, "admin", tenant_id=priced)
    login(client, "clare")
    for name, text in _about_one_person(client, db, priced).items():
        assert "1 licence" in text or "Business Premium" in text, name  # which licence it is stays
        assert _says_costs(text) is costs, name


def test_staff_who_cannot_open_the_licence_reports_see_no_costs(client, db, priced, as_html):
    reader(db, "all", priced, role="team_leader")
    reader(db, "nolicences", priced, "reports.tenant", role="team_leader")
    for who, sees in (("all", True), ("nolicences", False)):
        login(client, who)
        texts = _about_one_person(client, db, priced)
        assert {name: _says_costs(text) for name, text in texts.items()} == dict.fromkeys(texts, sees), who
        client.post("/logout")
    assert "you can&#39;t open" in texts["page"] and "Left out here" in texts["signoff"]


def test_staff_are_told_which_columns_are_left_out(db, alpha):
    report = whole(db, alpha, opens=lambda key: key not in ("licences", "subscriptions", "devices", "people-first"))
    assert not any(line.cost or line.devices for line in report.lines)
    assert report.notes[0].startswith("Who needs attention is left out")  # the PDF says this one in the list's place
    assert any(n.startswith("Licence costs and devices are left out") for n in report.notes)


def test_other_clients_and_people_without_downloads_get_nothing(client, db, two_tenants, alpha):
    _, bravo = two_tenants
    reader(db, "onlyalpha", alpha, role="team_leader")
    reader(db, "noexport", alpha, "export", role="team_leader")
    login(client, "onlyalpha")
    for kind in ("pdf", "xlsx"):
        assert client.get(f"/tenants/{bravo}/users.{kind}").status_code == 404
        assert client.get(f"/tenants/{alpha}/users.{kind}").status_code == 200
    asked = db.execute("SELECT detail FROM audit_log WHERE action = 'report_downloaded' ORDER BY id").fetchall()
    assert [r[0] for r in asked] == ["users.pdf", "users.xlsx"]
    client.post("/logout")
    login(client, "noexport")
    assert client.get(f"/tenants/{alpha}/users.pdf").status_code == 403
    assert "users.pdf" not in client.get(f"/tenants/{alpha}/users").get_data(as_text=True)


def test_nothing_collected_offers_no_download(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    assert client.get(f"/tenants/{two_tenants[1]}/users.pdf").status_code == 404
    assert "users.pdf" not in client.get(f"/tenants/{two_tenants[1]}/users").get_data(as_text=True)


# -- Said the same everywhere ---------------------------------------------------------------------------------


def test_the_page_suggests_a_cheaper_licence_only_where_the_licence_report_does(db, two_tenants):
    """Ann is an admin and Gus is new: the report leaves both alone, so their pages do too."""
    alpha, _ = two_tenants
    tenant = store.get_tenant(db, alpha)
    standard = {"assignedLicenses": [{"skuId": STANDARD["skuId"]}]}
    staff = [
        person("s1", "Carol", userPrincipalName="carol@x.com", **standard),
        person("s2", "Dan", userPrincipalName="dan@x.com", **standard),
        person("s3", "Gus", userPrincipalName="gus@x.com", **{**standard, "createdDateTime": days_ago(3)}),
    ]
    active = [*ud.ACTIVE_USERS, ud.active_user("gus@x.com", ["MICROSOFT 365 BUSINESS STANDARD"], exchange=1)]
    seed_tenant(db, alpha, users=[*USERS, *staff], skus=[*SKUS, STANDARD], usage_kw={"active": active})
    prices = [("SPB", 18), ("O365_BUSINESS_PREMIUM", 10), ("O365_BUSINESS_ESSENTIALS", 5), ("EXCHANGESTANDARD", 3)]
    db.executemany("INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES (?, ?, '2026')", prices)

    def advised() -> set[str]:
        report = data_reports.build(db, tenant, "licence-rightsizing", opens=everything)
        moves = next(s for s in report.sections if s.title == "Could move to a cheaper licence")
        return {str(row[0]).lower() for row in moves.rows}

    def suggested() -> dict[str, str]:
        found = {}
        for user in [*USERS, *staff]:
            profile = profiles.build(db, tenant, user["id"], opens=everything)
            texts = [a.text for a in profile.attention if a.part == "usage"]
            if texts:
                found[profile.upn] = texts[0]
        return found

    assert set(suggested()) == advised() == {"carol@x.com", "dan@x.com"}
    assert (
        "Could move from Microsoft 365 Business Standard to Microsoft 365 Business Basic" in suggested()["carol@x.com"]
    )
    assert suggested()["dan@x.com"].startswith("Could do without Microsoft 365 Business Standard")
    db.execute("UPDATE sku_prices SET monthly_price = 10")  # a move that saves nothing isn't one
    assert set(suggested()) == advised() == {"dan@x.com"}


def test_a_list_fits_a_line():
    assert (
        everyone.few(["A"]) == "A"
        and everyone.few(["A", "B"]) == "A, B"
        and everyone.few(list("ABCD")) == "A and 3 more"
    )
