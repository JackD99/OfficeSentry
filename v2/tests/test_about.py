"""Following one thing through the reports (``reports/about.py``, ``web/follow.py``): which reports name a person, a
device, a group or a site, each report with only their rows, and which other clients have the same thing. Above all,
nobody learns from any of it what a report they can't open holds."""

import re
from datetime import UTC, datetime, timedelta
from html import unescape
from urllib.parse import quote, unquote

import pytest

from officesentry import backups, lifecycle, roles, store
from officesentry.reports import about, data_reports, defaults, precomputed, registry, views
from officesentry.reports.data_reports import Chart, DataReport, Many, PageLink, Section, Tile, UserLink
from officesentry.snapshot import TenantSnapshot
from officesentry.web.access import report_capability
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_roles import role_user, store_user

ANN = "users/u1"
STRIP = 'class="follow-strip"'
LINES = 'class="in-reports"'


@pytest.fixture
def alpha(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return two_tenants[0]


def _index(db, tenant_id: int) -> tuple[about.Index, dict]:
    index = about.build(db, store.get_tenant(db, tenant_id))
    return index, index.data()


def _seen(data, tenant_id, what, opens=data_reports.everything, hide=frozenset()) -> about.Followed:
    return about.followed(data, tenant_id, what, opens=opens, hide=hide)


def _links(html: str) -> list[str]:
    """Every link on a page to a report that follows something."""
    return [unescape(h) for h in re.findall(r'href="([^"]*/data/[^"]*[?&](?:amp;)?about=[^"]*)"', html)]


def _switch(client, username: str) -> None:
    client.post("/logout")
    login(client, username)


# -- What the reports say -------------------------------------------------------------------


def test_every_count_is_the_rows_its_report_shows(db, alpha):
    """For every person, device, group and site, and every report that names them."""
    tenant, (index, data) = store.get_tenant(db, alpha), _index(db, alpha)
    snap = TenantSnapshot(db, tenant)
    built = {k: data_reports.build(db, tenant, k, snap=snap, opens=data_reports.everything) for k in index.states}
    assert {about.kind_of(w) for w in index.things} == set(about.KINDS)
    for what in index.things:
        href, found = about.asked(alpha, what), _seen(data, alpha, what)
        assert found.name
        rows = {k: sum(len(s.rows) for s in about.only(r, href).sections) for k, r in built.items()}
        assert {m.key: m.rows for m in found.named} == {k: n for k, n in rows.items() if n}
        for m in found.named:
            assert m.flagged <= m.rows and bool(m.flagged) == bool(m.reason) == bool(m.severity)


def test_only_keeps_its_rows_and_drops_what_counts_the_client():
    ann, bob = UserLink("ann@x.com", "/tenants/1/users/u1"), UserLink("bob@x.com", "/tenants/1/users/u2")
    both = Many(["ann@x.com", "bob@x.com"])
    both.hrefs = {"ann@x.com": ann.page_href, "bob@x.com": bob.page_href}
    people = Section("People", ["Who", "What"], intro="2 of 40 people.", chart=Chart("What"), folded=True)
    for who, flag in ((ann, "high"), (bob, None), (ann, None)):
        people.add([who, "x"], flag, key=str(who), person="p")
    lists = Section("Lists", ["Name", "Who"], rows=[["All", both]], flags=[None], intro="Lists here.")
    other = Section("Others", ["Who"], rows=[[bob]], flags=["high"])
    report = DataReport("mfa", "MFA", "", {"id": 1}, datetime.now(UTC), [people, lists, other], tiles=[Tile("All", 3)])
    report.chart, report.answer = "<svg>", data_reports.Answer(())
    kept = about.only(report, ann.page_href)
    assert [s.title for s in kept.sections] == ["People", "Lists"]
    first, second = kept.sections
    assert (len(first.rows), first.flags, first.keys, first.people) == (2, ["high", None], ["ann@x.com"] * 2, ["p"] * 2)
    assert (first.intro, first.chart, first.folded, second.intro) == ("", None, False, "Lists here.")
    assert not (kept.tiles or kept.highlights or kept.chart or kept.answer)
    assert len(report.sections) == 3 and report.tiles and len(people.rows) == 3  # the report itself is as it was
    assert about.only(report, "/tenants/1/users/u").sections == []  # another ID that starts the same


def test_a_long_list_names_somebody_without_being_about_them():
    def row(n: int, *cells):
        many = Many([f"p{i}" for i in range(n)])
        many.hrefs = {f"p{i}": f"/tenants/1/users/{i}" for i in range(n)}
        return [*cells, many]

    assert about._hrefs(row(3))[1] == about._hrefs(row(3))[0]
    assert about._hrefs(row(4))[1] == set() and len(about._hrefs(row(4))[0]) == 4
    site = PageLink("HR", "/tenants/1/sites/a")
    assert about._hrefs(row(2, site))[1] == {site.page_href}


def test_reports_not_read_in_full_are_never_called_checked(db, alpha):
    _index_, data = _index(db, alpha)
    every = [w for w in _index_.things if about.kind_of(w) == "users"]
    now = datetime.now(UTC)
    tenant = store.get_tenant(db, alpha)
    for what in every:
        found = _seen(data, alpha, what)
        named, why = {m.title for m in found.named}, dict(found.unchecked)
        assert not named & set(found.checked) and not set(why) & set(found.checked) and not named & set(why)
        for title in found.checked:
            key = next(k for k, r in data_reports.REPORTS.items() if r[0] == title)
            assert data["states"][key] == ""
    # A source that has gone old, or was never read, or that a report couldn't be built without.
    fresh = data_reports.build(db, tenant, "inbox-rules", opens=data_reports.everything)
    assert about._state(fresh, tenant, now) == ""
    assert about._state(fresh, tenant, now + timedelta(days=9)) == "last read 9 days ago"
    fresh.sources = [("Inbox rules", None)]
    assert about._state(fresh, tenant, now) == "not read yet"
    broken = data_reports.build(db, tenant, "inbox-rules", opens=data_reports.everything)
    broken.unavailable = "No."
    assert about._state(broken, tenant, now) == "couldn't be read"
    broken.unavailable, broken.gaps = None, "Some"
    assert about._state(broken, tenant, now) == "read in part"


def test_somebody_mentioned_in_words_is_not_said_to_be_left_out(db, alpha):
    """A report that writes a name it can't link is neither "names them" nor "doesn't name them"."""
    tenant = store.get_tenant(db, alpha)
    snap = TenantSnapshot(db, tenant)
    who = next(u for u in snap.objects("users", "user") if u["_id"] == "u1")
    for said in (f"Opened by {who['userPrincipalName']} at noon", f"{who['displayName']} (blocked)", "Somebody else"):
        index = about.Index(snap, datetime.now(UTC))
        report = data_reports.build(db, tenant, "inbox-rules", snap=snap, opens=data_reports.everything)
        report.sections = [Section("Rules to check", ["Mailbox", "Rule"], rows=[["x@y.example", said]], flags=[None])]
        index.add(report)
        found = _seen(index.data(), alpha, ANN)
        assert (report.title in found.checked) == (said == "Somebody else") and not found.named


def test_a_site_or_onedrive_named_as_where_a_file_is_counts_as_mentioned(db, alpha):
    tenant = store.get_tenant(db, alpha)
    snap = TenantSnapshot(db, tenant)
    index = about.Index(snap, datetime.now(UTC))
    name, site = next((n, h) for n, hrefs in index.words.items() for h in hrefs if "/sites/" in h)
    who = next(u for u in snap.objects("users", "user") if u["_id"] == "u1")
    index.words[name].add(data_reports.user_path(alpha, "u1"))  # and a mailbox goes by the same name
    for key, table, place, what in (
        ("copilot-ready", "Files shared with everyone", f"{name.title()} / Documents", about.about_of(site)),
        ("file-permissions", "Who can access what", f"OneDrive of {who['displayName']}", ANN),
    ):
        report = data_reports.build(db, tenant, key, snap=snap, opens=data_reports.everything)
        report.sections = [
            Section(table, ["File or folder", "Location"], rows=[["Budget.xlsx", place]], flags=["high"])
        ]
        index.add(report)
        found = _seen(index.data(), alpha, what)
        assert report.title not in found.checked and not found.named
        assert found.name == (who["displayName"] if what == ANN else "")  # never the cell, which says more


# -- Who learns what ------------------------------------------------------------------------


def test_what_a_closed_report_holds_changes_nothing_a_reader_is_told(db, alpha):
    """Exactly the same words whether a report the reader can't open names the person or not."""
    index, _ = _index(db, alpha)
    named = {m.key for m in _seen(index.data(), alpha, ANN).named}
    assert len(named) > 5
    for closed in named:
        opens = lambda key, closed=closed: key != closed  # noqa: E731
        told = _seen(index.data(), alpha, ANN, opens)
        held = index.things[ANN][1].pop(closed)
        assert _seen(index.data(), alpha, ANN, opens) == told and told.closed
        index.things[ANN][1][closed] = held
        assert closed not in {m.key for m in told.named}
        assert data_reports.REPORTS[closed][0] not in " ".join(told.lines)


def test_a_report_put_together_from_others_is_left_out_unless_all_of_them_open(db, alpha):
    index, data = _index(db, alpha)
    made = [k for k in data_reports.REPORTS if registry.DECLARED[k].draws_on]
    for key in made:
        index.things[ANN][1][key] = [1, 1, "high", "Something."]
    for key in made:
        for source in (*registry.DECLARED[key].draws_on, *registry.DECLARED[key].quietly):
            told = _seen(index.data(), alpha, ANN, lambda k, source=source: k != source)
            assert key not in {m.key for m in told.named}, (key, source)


def test_a_part_is_only_named_where_the_page_it_is_on_opens(db, alpha):
    _i, data = _index(db, alpha)
    for part in (k for k in data_reports.REPORTS if registry.main_of(k) != k):
        told = _seen(data, alpha, ANN, lambda k, part=part: k != registry.main_of(part))
        assert part not in {m.key for m in told.named} and data_reports.REPORTS[part][0] not in " ".join(told.lines)


@pytest.mark.parametrize("key", ["admin", "analyst", "first_line", "second_line"])
def test_every_report_named_on_a_page_opens_for_that_role(client, db, alpha, key):
    if key in ("admin", "analyst"):
        make_user(db, "person", role=key, all_tenants=True)
    else:
        role_user(db, "person", key, tenants=[alpha])
    login(client, "person")
    opened = 0
    for page in ("users/u1", "users/u2"):
        resp = client.get(f"/tenants/{alpha}/{page}")
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        assert LINES in html
        for href in set(_links(html)):
            assert client.get(href.partition("#")[0]).status_code == 200, href
            opened += 1
        shut = [k for k in data_reports.REPORTS if client.get(f"/tenants/{alpha}/data/{k}").status_code == 403]
        block = html[html.index(LINES) :].partition("</div>")[0]
        block = unescape(block)
        said = re.search(
            r"Not counted here, because you can't open (it|them): [^<]*|Reports you can't open [^<]*", block
        )
        named = block.replace(said.group(), "") if said else block  # the one line that says what's left out may name it
        for k in shut:
            assert data_reports.REPORTS[k][0] not in named, k
        assert bool(said) == bool(shut)
    assert opened > 3


def test_an_area_taken_away_takes_its_reports_off_the_page_and_the_strip(client, db, alpha):
    uid = role_user(db, "sl", "second_line", tenants=[alpha])
    login(client, "sl")
    before = {h.partition("?")[0].rsplit("/")[-1] for h in _links(client.get(f"/tenants/{alpha}/users/u1").text)}
    roles.set_overrides(db, "admin", store_user(db, uid), [roles.Override("reports.identity", alpha, False)])
    login(client, "sl")
    after = {h.partition("?")[0].rsplit("/")[-1] for h in _links(client.get(f"/tenants/{alpha}/users/u1").text)}
    gone = {k for k in before if report_capability(k) == "reports.identity"}
    assert gone and after and not {k for k in after if report_capability(k) == "reports.identity"}
    for key in after:
        strip = client.get(f"/tenants/{alpha}/data/{key}?about={quote(ANN, safe='')}").text.partition(STRIP)[2]
        for href in _links(strip.partition("</nav>")[0]):
            assert href.partition("?")[0].rsplit("/")[-1] in after


def test_a_client_account_gets_none_of_it(client, db, alpha, two_tenants, full_client_portal):
    make_user(db, "admin")
    login(client, "admin")
    assert LINES in client.get(f"/tenants/{alpha}/users/u1").text
    make_user(db, "their", role="client", tenants=[alpha])
    _switch(client, "their")
    resp = client.get(f"/tenants/{alpha}/users/u1")
    assert resp.status_code == 200 and LINES not in resp.text and "about=" not in resp.text
    url = f"/tenants/{alpha}/data/mfa"
    plain, followed = client.get(url).text, client.get(f"{url}?about={quote(ANN, safe='')}").text
    assert STRIP not in followed and 'class="tiles"' in followed
    assert followed.count("<tr") == plain.count("<tr")
    assert client.get(f"{url}.csv?about={quote(ANN, safe='')}").data == client.get(f"{url}.csv").data


def test_an_address_never_tells_who_somebody_is(client, db, alpha):
    """Someone who can't open a person's page, and follows an ID through a report that has no row about them."""
    uid = role_user(db, "sl", "second_line", tenants=[alpha])
    roles.set_overrides(db, "admin", store_user(db, uid), [roles.Override("reports.people", alpha, False)])
    login(client, "sl")
    who = next(u for u in TenantSnapshot(db, store.get_tenant(db, alpha)).objects("users", "user") if u["_id"] == "u1")
    tried = 0
    for key in data_reports.REPORTS:
        resp = client.get(f"/tenants/{alpha}/data/{key}?about={quote(ANN, safe='')}")
        if resp.status_code != 200 or "Nothing here names" not in resp.text:
            continue
        tried += 1
        strip = resp.text.partition(STRIP)[2].partition("</div>")[0]
        made_up = client.get(f"/tenants/{alpha}/data/{key}?about=users%2Fnobody").text.partition(STRIP)[2]
        assert "this person" in strip and who["displayName"] not in strip and "Back to" not in strip
        assert strip.partition("<nav")[0] == made_up.partition("<nav")[0]
    assert tried


# -- The report that follows ----------------------------------------------------------------


def test_every_report_opens_with_only_their_rows(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    found = _seen(_index(db, alpha)[1], alpha, ANN)
    for m in found.named:
        html = client.get(m.href.partition("#")[0]).get_data(as_text=True)
        assert STRIP in html and 'class="tiles"' not in html and 'class="answer"' not in html, m.key
        assert "Back to Ann" in html or f"Back to {found.name}" in html
    # A report that has nothing about them says so, and not that all is well.
    without = next(k for k in ("domains", "tenant-settings") if k not in {m.key for m in found.named})
    html = client.get(f"/tenants/{alpha}/data/{without}?about={quote(ANN, safe='')}").text
    assert "Nothing here names" in html and "not an all-clear" in html


def test_next_goes_through_every_flagged_report_once(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    flagged = _seen(_index(db, alpha)[1], alpha, ANN).flagged
    assert len(flagged) > 2
    href, seen = flagged[0].href, []
    while href:
        page = href.partition("#")[0]
        assert page not in seen
        seen.append(page)
        nav = client.get(page).text.partition(STRIP)[2].partition("</nav>")[0]
        href = next(iter(re.findall(r'class="next" href="([^"]+)"', nav)), "")
    assert set(seen) == {m.href.partition("#")[0] for m in flagged}


def test_filters_downloads_and_a_past_day_stay_with_them(client, db, alpha, monkeypatch):
    monkeypatch.setattr("officesentry.web.printing.export.to_pdf", lambda html, *a, **kw: html.encode())
    make_user(db, "admin")
    login(client, "admin")
    what = quote(ANN, safe="")
    url = f"/tenants/{alpha}/data/mfa"
    html = client.get(f"{url}?about={what}").get_data(as_text=True)
    mine = [unescape(h) for h in re.findall(rf'href="({url}[^"]*)"', html)]
    # Only "Show everyone", and the report's own place in the menu, leave them.
    assert {h for h in mine if f"about={ANN}" not in unquote(h)} == {url} and len(mine) > 3
    csv = next(h for h in mine if ".csv" in h)
    whole = client.get(unquote(csv).replace(f"about={ANN}", "")).get_data(as_text=True).splitlines()
    rows = client.get(csv).get_data(as_text=True).splitlines()
    assert 1 < len(rows) < len(whole) and all("ann@x.com" in r for r in rows[1:])
    pdf = client.get(f"{url}.pdf?about={what}").get_data(as_text=True)
    assert "Only what's about" in pdf and "ann@x.com" in pdf and "bob@x.com" not in pdf
    assert "headline figures" not in pdf
    today = datetime.now(UTC).date().isoformat()
    past = client.get(f"{url}?on={today}&about={what}").get_data(as_text=True)
    assert STRIP in past and "bob@x.com" not in past.partition(STRIP)[2]


def test_a_past_days_report_keeps_their_rows_too(db, alpha):
    """Names in a past day's report aren't links until it's followed."""
    tenant = store.get_tenant(db, alpha)
    at = datetime.now(UTC) + timedelta(minutes=1)
    report = data_reports.build(db, tenant, "mfa", as_of=at, opens=data_reports.everything)
    assert not about.only(report, about.asked(alpha, ANN)).sections
    about.link_past(TenantSnapshot(db, tenant, as_of=at), report)
    assert about.only(report, about.asked(alpha, ANN)).sections


def test_the_team_default_never_hides_a_row_their_page_counted(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    m = next(m for m in _seen(_index(db, alpha)[1], alpha, ANN).named if m.key == "mfa")
    rows = client.get(m.href).text.count("<tr")
    default = views.View.parse("omit=accounts-with-a-gap&omit=every-account").query()
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (defaults._key("mfa"), default))
    assert defaults.query(db, "mfa") == default
    assert client.get(m.href).text.count("<tr") == rows
    csv = client.get(f"/tenants/{alpha}/data/mfa.csv?section=1&about=users%2Fu1").get_data(as_text=True)
    assert "ann@x.com" in csv


@pytest.mark.parametrize(
    "bad", ["", "users", "users/", "mailboxes/x", "../2/users/u1", "users/a b", "users/a?b", "x/y"]
)
def test_an_address_that_cant_be_anybody_follows_nobody(client, db, alpha, bad):
    make_user(db, "admin")
    login(client, "admin")
    resp = client.get(f"/tenants/{alpha}/data/mfa?about={quote(bad, safe='')}")
    assert resp.status_code == 200 and STRIP not in resp.text
    assert about.asked(alpha, bad) == ""


def test_whoever_is_followed_is_always_on_the_reports_own_client(client, db, two_tenants, alpha):
    seed_tenant(db, two_tenants[1], mark="Zebedee")
    make_user(db, "one", role="analyst", tenants=[alpha])
    login(client, "one")
    for tried in (f"tenants/{two_tenants[1]}/users/u1", "users/u1"):
        assert "Zebedee" not in client.get(f"/tenants/{alpha}/data/mfa?about={quote(tried, safe='')}").text
    assert client.get(f"/tenants/{two_tenants[1]}/data/mfa?about=users%2Fu1").status_code in (403, 404)


# -- What's kept ----------------------------------------------------------------------------


def test_a_large_client_waits_for_the_worker(client, db, alpha, monkeypatch):
    monkeypatch.setattr(about, "LIVE", -1)
    make_user(db, "admin")
    login(client, "admin")
    html = client.get(f"/tenants/{alpha}/users/u1").text
    assert "still being worked out" in html and "Checked, and not named" not in html
    assert "Nothing needs attention" not in html
    assert db.execute("SELECT COUNT(*) FROM tasks WHERE kind = 'precompute' AND tenant_id = ?", (alpha,)).fetchone()[0]
    strip = client.get(f"/tenants/{alpha}/data/mfa?about=users%2Fu1").text.partition(STRIP)[2]
    assert "ann@x.com" in strip.partition("</div>")[0]
    precomputed.refresh(db, store.get_tenant(db, alpha))
    html = client.get(f"/tenants/{alpha}/users/u1").text
    assert "still being worked out" not in html and "reports that name Ann" in html


def test_the_worker_keeps_what_a_page_would_build(db, alpha):
    tenant = store.get_tenant(db, alpha)
    precomputed.refresh(db, tenant)
    kept, (_i, live) = about.read(db, tenant), _index(db, alpha)
    assert kept["states"] == live["states"]
    for what in _i.things:
        assert _seen(kept, alpha, what) == _seen(live, alpha, what)


def test_new_data_isnt_told_from_the_old(db, alpha):
    tenant = store.get_tenant(db, alpha)
    assert about.read(db, tenant)
    assert not about.wanted(db, tenant, datetime.now(UTC))
    db.execute("UPDATE runs SET finished_at = '2099-01-01T00:00:00Z' WHERE id = (SELECT MAX(id) FROM runs)")
    assert about.wanted(db, tenant, datetime.now(UTC))


def _kept(db) -> int:
    return db.execute("SELECT COUNT(*) FROM summary_cache WHERE kind LIKE 'about%'").fetchone()[0]


def test_removing_a_client_and_putting_a_backup_back_clear_it(cfg, db, alpha):
    tenant = store.get_tenant(db, alpha)
    about.read(db, tenant)
    assert _kept(db) == 2
    backups._forget_who_is_named(cfg.db_path)
    assert _kept(db) == 0
    about.read(db, tenant)
    lifecycle.delete_tenant(db, tenant, "admin")
    assert _kept(db) == 0


# -- Whether other clients have the same ------------------------------------------------------


@pytest.fixture
def many(db, connection_id, two_tenants):
    """Four clients with the same people, rules and apps, all read by the worker."""
    ids = [*two_tenants]
    ids += [store.create_tenant(db, n, f"{n}.onmicrosoft.com", connection_id) for n in ("Charlie", "Delta")]
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z'")
    for t in ids:
        seed_tenant(db, t)
        about.read(db, store.get_tenant(db, t))
    return ids


def _a_rule(client, tenant_id: int) -> str:
    html = client.get(f"/tenants/{tenant_id}/data/inbox-rules").get_data(as_text=True)
    return unescape(re.search(r'href="([^"]*row=rules-to-check\.[^"]*)"', html)[1])


def test_other_clients_counts_only_those_the_reader_opens(client, db, many):
    a, b, c, d = many
    uid = make_user(db, "three", role="analyst", tenants=[a, b, c])
    login(client, "three")
    row = _a_rule(client, a)
    html = client.get(row).get_data(as_text=True)
    said = html.partition("Your other clients")[2].partition("</section>")[0]
    assert "<strong>2</strong>" in said and "Bravo" in said and "Charlie" in said
    assert "Delta" not in html
    # The report taken away on one of them: it isn't counted, and nothing says that it was left out.
    capability = report_capability("inbox-rules")
    roles.set_overrides(db, "admin", store_user(db, uid), [roles.Override(capability, b, False)])
    login(client, "three")
    said = client.get(row).get_data(as_text=True).partition("Your other clients")[2].partition("</section>")[0]
    assert "<strong>1</strong>" in said and "Bravo" not in said


def test_other_clients_is_not_for_everyone(client, db, many, full_client_portal):
    a, b, *_ = many
    uid = make_user(db, "sees", role="analyst", tenants=[a, b])
    login(client, "sees")
    row = _a_rule(client, a)
    assert "Your other clients" in client.get(row).text
    roles.set_overrides(db, "admin", store_user(db, uid), [roles.Override("clients.compare", None, False)])
    login(client, "sees")
    assert "Your other clients" not in client.get(row).text
    make_user(db, "their", role="client", tenants=[a, b])
    _switch(client, "their")
    for url in (row, f"/tenants/{a}/users/u1"):
        assert "our other clients" not in client.get(url).text


def test_only_exact_values_are_the_same(db, alpha):
    def marks(key, title, **cells):
        section = Section(title, [k.replace("_", " ") for k in cells])
        return about._marks(key, section, list(cells.values()), {"Mailer": "app-1"})

    sent = {"Forwards_to": "Out@Mail.example", "Outside_the_organisation": "Yes"}
    assert marks("mailboxes", "Forwarding", **sent) == marks(
        "mailboxes", "Forwarding", **{**sent, "Forwards_to": "out@mail.example"}
    )
    assert not marks("mailboxes", "Forwarding", **{**sent, "Outside_the_organisation": "No"})
    rule = {"Rule": ".", "What_it_does": "body has invoice: delete"}
    one = marks("inbox-rules", "Rules to check", **rule)
    assert one and one != marks("inbox-rules", "Rules to check", **{**rule, "What_it_does": "body has wages: delete"})
    assert marks("apps", "Third-party apps with access", App="Mailer")
    assert not marks("apps", "Third-party apps with access", App="Unknown app")
    assert not marks("mfa", "Accounts with a gap", Account="ann@x.com")
