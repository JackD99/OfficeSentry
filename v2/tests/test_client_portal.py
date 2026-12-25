"""Client access is the intersection of account permissions, grants and the selected portal."""

import re
from contextlib import closing
from datetime import UTC, datetime
from html import unescape
from io import BytesIO
from urllib.parse import quote

from openpyxl import load_workbook

from officesentry import client_portal as portal
from officesentry import db as database
from officesentry import delivery, month_end, store, tenant_groups
from officesentry.checks import PROBLEM_NAMES
from officesentry.reports import group_page, mailbox_page, schemes, site_page
from officesentry.reports import profile as profiles
from officesentry.web import group_pages, mailboxes, people, site_pages
from tests.conftest import confirmed, login, make_user
from tests.seed import seed_tenant
from tests.test_roles import role_user


def test_upgrade_from_api_schema_preserves_existing_entitlements(tmp_path, monkeypatch):
    migrations = database.MIGRATIONS_DIR
    old = tmp_path / "before"
    old.mkdir()
    for script in migrations.glob("*.sql"):
        if int(script.name[:4]) <= 58:
            (old / script.name).write_bytes(script.read_bytes())
    with closing(database.connect(tmp_path / "upgrade.db")) as conn:
        with monkeypatch.context() as patch:
            patch.setattr(database, "MIGRATIONS_DIR", old)
            database.migrate(conn)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 58
        make_user(conn, "existing", role="client")
        database.migrate(conn)
        assert portal.stored(conn) == portal.EVERYTHING
        conn.execute("SELECT see_as FROM sessions")
        conn.execute("SELECT id FROM api_tokens")


def test_curation_and_group_intersection(client, db, two_tenants):
    a, b = two_tenants
    make_user(db, "owner")
    login(client, "owner")
    path = "/admin/client-portal"
    assert portal.default_portal(db).choice == portal.SUGGESTED
    form = {
        "action": "save",
        "pages": ["review", "grade"],
        "reports_mode": "pick",
        "reports": ["mfa", "admins"],
        "schemes_mode": "all",
    }
    # More than one client changes, so it asks first.
    assert confirmed(client, client.post(path, data=form), path, form).status_code == 302
    assert client.post(path, data=form | {"reports": "unknown"}).status_code == 400
    assert client.post(path + "?group=unknown", data=form).status_code == 404
    assert portal.for_tenant(db, b).shows_report("admins")
    for name, keys in [("One", ["mfa", "admins"]), ("Two", ["mfa", "guests"])]:
        gid = tenant_groups.create(db, {"name": name, "category": "tier", "description": ""}, "owner")
        tenant_groups.set_members(db, gid, [a])
        url = f"{path}?group={gid}"
        data = form | {"reports": keys}
        assert confirmed(client, client.post(url, data=data), url, data).status_code == 302
        assert name in client.get(url).text
    assert portal.for_tenant(db, a).choice.reports == {"mfa"}
    page = f"/tenants/{a}/client-portal"
    assert client.post(page, data=form | {"reports_mode": "all"}).status_code == 302
    assert portal.for_tenant(db, a).choice.reports is None
    drop = {"action": "inherit"}
    assert confirmed(client, client.post(page, data=drop), page, drop).status_code == 302
    assert portal.for_tenant(db, a).choice.reports == {"mfa"}


def test_direct_pages_and_downloads_respect_each_portal(client, db, two_tenants):
    a, b = two_tenants
    seed_tenant(db, a)
    seed_tenant(db, b)
    make_user(db, "reader", role="client", tenants=[a, b])
    portal.save(db, portal.Choice(frozenset(), frozenset({"mfa"}), frozenset()), "owner", tenant_id=a)
    login(client, "reader")
    home = client.get("/").text
    assert "Alpha Ltd" in home and "Bravo Inc" in home
    root = f"/tenants/{a}"
    page = client.get(root).text
    assert "Bravo Inc" not in page and "Open your monthly review" not in page
    assert "Ask a question" not in page and "Your grade" not in page
    assert client.get(root + "/data/mfa").status_code == 200
    for suffix in [
        "/report",
        "/report.pdf",
        "/findings",
        "/report-history",
        "/data/admins",
        "/data/admins.xlsx",
        "/evidence",
    ]:
        assert client.get(root + suffix).status_code == 404, suffix
    assert f'{root}/data/admins"' not in client.get(f"/reports?tenant={a}").text
    assert client.get(f"/tenants/{b}/data/admins").status_code == 200
    assert client.get(root + "/client-portal").status_code == 403
    assert client.post(root + "/client-portal/reply").status_code == 404


def test_preview_is_read_only_scoped_and_session_local(client, app, db, two_tenants):
    a, b = two_tenants
    seed_tenant(db, a)
    make_user(db, "owner")
    other = app.test_client()
    for c in [client, other]:
        login(c, "owner")
    root = f"/tenants/{a}"
    page = root + "/client-portal"
    assert client.post(page + "/preview").status_code == 302
    home = client.get("/")
    assert "Back to staff" in home.text and "Bravo Inc" not in home.text
    assert "Ask a question" not in home.text
    assert client.get(root + "/report").status_code == 200
    assert client.get("/reports").status_code == 200
    assert client.get(f"/tenants/{b}/report").status_code == 404
    assert client.get("/admin/users").status_code == 404
    assert other.get("/admin/users").status_code == 200
    for url in [page, page + "/reply", "/admin/client-portal"]:
        assert client.post(url).status_code == 403
    assert client.post("/client-portal/exit").status_code == 302
    assert "See as this client" in client.get(page).text


def test_preview_rechecks_grants_and_never_adds_permissions(client, db, two_tenants):
    a, b = two_tenants
    uid = role_user(db, "tech", "second_line", tenants=[a])
    login(client, "tech")
    assert client.post(f"/tenants/{b}/client-portal/preview").status_code == 404
    assert client.post(f"/tenants/{a}/client-portal/preview").status_code == 302
    db.execute("DELETE FROM user_tenants WHERE user_id = ?", (uid,))
    assert client.get("/").status_code == 403
    assert "Alpha Ltd" not in client.get("/").text


def test_replies_visible_items_only_withdrawal_and_answers(client, app, db, two_tenants, monkeypatch):
    a, b = two_tenants
    seed_tenant(db, a)
    make_user(db, "reader", role="client", tenants=[a])
    make_user(db, "colleague", role="client", tenants=[a])
    make_user(db, "owner")
    login(client, "reader")
    path = f"/tenants/{a}/client-portal"
    item = re.search(r'name="item" value="([^"]+)"', client.get("/").text)[1]
    form = {"kind": "question", "item": item, "message": "<b>Please help</b>", "title": "Forged"}
    assert client.post(path + "/reply", data=form | {"item": "action:999999"}).status_code == 404
    assert client.post(path + "/reply", data=form | {"message": " "}).status_code == 400
    assert client.post(path + "/reply", data=form).status_code == 302
    r = portal.waiting(db, [a])[0]
    assert r["title"] != "Forged" and not portal.waiting(db, [b])
    other = app.test_client()
    login(other, "colleague")
    assert other.post(path + "/withdraw", data={"id": r["id"]}).status_code == 404
    staff = app.test_client()
    login(staff, "owner")
    assert "&lt;b&gt;Please help" in staff.get(path).text
    today = staff.get("/today").text
    assert path + "#replies" in today and "&lt;b&gt;Please help" in today
    from officesentry import home, store

    ledger = home.today(db, [store.get_tenant(db, a)])
    assert not any(e.kind == "reply" for e in ledger.entries)
    answer = {"id": r["id"], "answer": "Call us tomorrow"}
    assert staff.post(f"/tenants/{b}/client-portal/answer", data=answer).status_code == 404
    assert staff.post(path + "/answer", data=answer).status_code == 302
    assert "Call us tomorrow" in client.get("/").text and not portal.waiting(db, [a])
    assert path + "#replies" not in staff.get("/today").text
    assert client.post(path + "/withdraw", data=answer).status_code == 404
    monkeypatch.setattr(portal, "QUESTIONS_A_DAY", 1)
    assert client.post(path + "/reply", data=form).status_code == 429
    assert client.post(path + "/reply", data={"item": item, "kind": "done"}).status_code == 302
    done = portal.waiting(db, [a])[0]
    assert client.post(path + "/withdraw", data={"id": done["id"]}).status_code == 302
    assert not portal.waiting(db, [a])


def test_scheme_picker_and_downloads_are_curated(client, db, two_tenants):
    a, _ = two_tenants
    seed_tenant(db, a)
    make_user(db, "reader", role="client", tenants=[a])
    first, second = list(schemes.SCHEMES)[:2]
    portal.save(db, portal.Choice(frozenset(), frozenset(), frozenset({first})), "owner")
    login(client, "reader")
    root = f"/tenants/{a}/evidence"
    assert root + "/" + second not in client.get(root).text
    shown = client.get(root + "/" + first)
    assert shown.status_code == 200 and root + "/" + second not in shown.text
    assert client.get(root + "/" + second).status_code == 404
    assert client.get(root + "/" + second + ".pdf").status_code == 404


def test_preview_is_in_the_activity_log(client, db, two_tenants):
    a, _ = two_tenants
    make_user(db, "owner")
    login(client, "owner")
    client.post("/client-portal/exit")  # nothing to leave, so nothing to record
    client.post(f"/tenants/{a}/client-portal/preview")
    client.post("/client-portal/exit")
    rows = db.execute(
        "SELECT username, action, tenant_id FROM audit_log WHERE action LIKE 'client_preview%' ORDER BY id"
    )
    assert [tuple(r) for r in rows] == [("owner", "client_preview_started", a), ("owner", "client_preview_ended", a)]


def test_marking_done_is_limited_each_day_even_when_withdrawn(client, db, two_tenants, monkeypatch):
    a, _ = two_tenants
    seed_tenant(db, a)
    make_user(db, "reader", role="client", tenants=[a])
    login(client, "reader")
    path = f"/tenants/{a}/client-portal"
    form = {"kind": "done", "item": re.search(r'name="item" value="([^"]+)"', client.get("/").text)[1]}
    monkeypatch.setattr(portal, "DONE_A_DAY", 2)
    for _ in range(2):
        assert client.post(path + "/reply", data=form).status_code == 302
        assert client.post(path + "/withdraw", data={"id": portal.waiting(db, [a])[0]["id"]}).status_code == 302
    assert client.post(path + "/reply", data=form).status_code == 429
    assert client.post(path + "/reply", data=form | {"kind": "question", "message": "Still ask?"}).status_code == 302
    db.execute("UPDATE client_replies SET created_at = '2026-01-01T00:00:00Z'")
    assert client.post(path + "/reply", data=form).status_code == 302


def test_replies_drop_characters_nobody_sees():
    assert portal.plain("Pay \u202egnp.exe\u202c no\u200bw\ufeff\x85\x07!\r\nThanks") == "Pay gnp.exe now !\nThanks"
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    assert portal.plain(family) == family
    assert portal.plain("\u200b\u2066 \u2069") == ""


def test_a_choice_that_cannot_be_read_never_shows_more(client, app, db, two_tenants):
    """At any level it counts as an empty choice, not as none, which would let a wider one apply."""
    alpha, bravo = two_tenants
    group = tenant_groups.create(db, {"name": "Gold", "category": "Tier", "description": ""}, "admin")
    tenant_groups.set_tenant_groups(db, alpha, [group])
    narrow = portal.Choice(frozenset({"findings"}), frozenset(), frozenset())
    portal.save(db, portal.EVERYTHING, "admin")
    portal.save(db, portal.EVERYTHING, "admin", group_id=group)
    portal.save(db, narrow, "admin", alpha)
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    findings = f"/tenants/{alpha}/findings"
    assert client.get(findings).status_code == 200
    for damaged in ("", "{", "[]", "null"):
        db.execute("UPDATE client_portal SET shows = ? WHERE tenant_id = ?", (damaged, alpha))
        assert portal.for_tenant(db, alpha) == portal.Portal(portal.NOTHING, portal.OWN), damaged
        assert client.get(findings).status_code in (403, 404)
        assert client.get(f"/tenants/{alpha}").status_code == 200  # the home page always opens
    portal.clear(db, alpha)
    db.execute("UPDATE client_portal SET shows = '{' WHERE group_id = ?", (group,))
    assert portal.for_tenant(db, alpha) == portal.Portal(portal.NOTHING, portal.GROUPS, ("Gold",))
    db.execute("UPDATE client_portal SET shows = '{' WHERE tenant_id IS NULL AND group_id IS NULL")
    assert portal.for_tenant(db, bravo).choice == portal.NOTHING
    # The team is told, and saving again puts it right.
    make_user(db, "admin")
    staff = app.test_client()
    login(staff, "admin")
    assert "be read, so the clients it applies to see only the home page" in staff.get("/admin/client-portal").text
    portal.save(db, narrow, "admin")
    assert "be read, so" not in staff.get("/admin/client-portal").text


def test_a_check_left_out_of_the_month_is_left_out_of_the_clients_findings(client, db, two_tenants, full_client_portal):
    """The Findings page, its downloads, a finding's own page and a findings view in the month's email agree with
    the portal home and the review. Staff still see everything, and so does the client next month."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    now = datetime.now(UTC)
    tenant = store.get_tenant(db, alpha)
    period = month_end.current_period("UTC")
    rows = db.execute("SELECT * FROM findings WHERE tenant_id = ? ORDER BY id", (alpha,)).fetchall()
    out, kept = rows[0], next(r for r in rows if r["rule_key"] != rows[0]["rule_key"])
    db.execute("UPDATE findings SET resolved_at = first_seen WHERE id = ?", (rows[-1]["id"],))
    month_end.leave_out(db, alpha, period, f"check:{out['rule_key']}", "admin")
    title, other = PROBLEM_NAMES[out["rule_key"]], PROBLEM_NAMES[kept["rule_key"]]
    left = sum(r["rule_key"] != out["rule_key"] for r in rows[:-1])

    def seen() -> tuple[str, str]:
        page = client.get(f"/tenants/{alpha}/findings").get_data(as_text=True)
        return unescape(page), client.get(f"/tenants/{alpha}/findings.csv").get_data(as_text=True)

    make_user(db, "admin")
    login(client, "admin")
    assert all(title in text for text in seen())
    assert client.get(f"/tenants/{alpha}/findings/{out['id']}").status_code == 200
    client.post("/logout")
    make_user(db, "reader", role="client", tenants=[alpha])
    login(client, "reader")
    assert all(title not in text and other in text for text in seen())
    assert len(seen()[1].strip().splitlines()) == left + 1
    for path in (f"/tenants/{alpha}/findings/%s", "/findings/%s/sheet"):
        assert client.get(path % out["id"]).status_code == 404
        assert client.get(path % kept["id"]).status_code == 200
    month_end.leave_out(db, alpha, period, f"check:{rows[-1]['rule_key']}", "admin")
    fixed = client.get(f"/tenants/{alpha}/findings/resolved.csv").get_data(as_text=True)
    assert PROBLEM_NAMES[rows[-1]["rule_key"]] not in fixed

    view = delivery.ScheduledView("findings", "Ours", "", "csv")
    month = month_end.report_context(db, alpha, period, staff=False)["month_end"]
    sent = delivery.view_report(db, tenant, view, now, month["hidden"])
    assert title not in {r[1] for s in sent.sections for r in s.rows}
    assert title in {r[1] for s in delivery.view_report(db, tenant, view, now).sections for r in s.rows}

    month_end.put_back(db, alpha, period)
    assert all(title in text for text in seen())


def test_a_check_left_out_of_the_month_is_left_out_of_what_changed(client, db, two_tenants, full_client_portal):
    """New and fixed findings, on the page and in its workbook, for a client account; staff still see them. (The
    CSV has no findings.)"""
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    db.execute("UPDATE runs SET finished_at = ? WHERE tenant_id = ?", ("2026-01-01T00:00:00Z", alpha))
    rules = [r["rule_key"] for r in db.execute("SELECT DISTINCT rule_key FROM findings WHERE tenant_id = ?", (alpha,))]
    new, fixed, kept = rules[:3]
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE findings SET resolved_at = ? WHERE tenant_id = ? AND rule_key = ?", (now, alpha, fixed))
    period = month_end.current_period("UTC")
    for key in (new, fixed):
        month_end.leave_out(db, alpha, period, f"check:{key}", "admin")
    month_end.leave_out(db, beta, period, f"check:{kept}", "admin")  # another client's month changes nothing here

    def seen() -> list[str]:
        page = unescape(client.get(f"/tenants/{alpha}/changes").get_data(as_text=True))
        book = load_workbook(BytesIO(client.get(f"/tenants/{alpha}/changes.xlsx").data))
        cells = [str(c) for sheet in book for row in sheet.iter_rows(values_only=True) for c in row if c is not None]
        return [page, "\n".join(cells)]

    make_user(db, "admin")
    login(client, "admin")
    assert all(PROBLEM_NAMES[key] in text for text in seen() for key in (new, fixed, kept))
    client.post("/logout")
    make_user(db, "reader", role="client", tenants=[alpha])
    login(client, "reader")
    assert all(PROBLEM_NAMES[key] not in text for text in seen() for key in (new, fixed))
    assert all(PROBLEM_NAMES[kept] in text for text in seen())
    left = db.execute(
        "SELECT COUNT(*) FROM findings WHERE tenant_id = ? AND rule_key NOT IN (?, ?)", (alpha, new, fixed)
    ).fetchone()[0]
    assert re.search(rf'<span>New findings</span>.*?<div class="value">{left}<', seen()[0])
    month_end.put_back(db, alpha, period)
    assert all(PROBLEM_NAMES[key] in text for text in seen() for key in (new, fixed))


def test_a_check_left_out_of_the_month_is_left_out_of_every_single_page_and_list(
    client, db, two_tenants, full_client_portal, monkeypatch
):
    """People, mailboxes, groups and sites: the page for one, its PDF and workbook, and the count in the list. Staff
    still see it, a preview of the portal agrees with the client, and other checks stay."""
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    out, kept = "guest_admins", "stale_users"
    period = month_end.current_period("UTC")
    month_end.leave_out(db, alpha, period, f"check:{out}", "admin")
    month_end.leave_out(db, beta, period, f"check:{kept}", "admin")  # another client's month changes nothing here
    kinds = {
        "users": (people, profiles.directory, "id"),
        "mailboxes": (mailboxes, mailbox_page.directory, "id"),
        "groups": (group_pages, group_page.directory, "id"),
        "sites": (site_pages, site_page.directory, "key"),
    }
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = {}  # kind -> the id of one thing with both a left-out finding and another
    db.execute("DELETE FROM findings WHERE tenant_id = ?", (alpha,))
    for kind, (_, directory, key) in kinds.items():
        row = directory(db, tenant)[0][0]
        rows[kind] = str(getattr(row, key))
        subject = getattr(row, "url", "") or getattr(row, "address", "") or row.name
        for rule in (out, kept):
            db.execute(
                "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen,"
                " last_seen) VALUES (?, ?, ?, 'high', ?, 'Something to fix', ?, ?)",
                (alpha, rule, f"{kind}:{getattr(row, key)}", subject, now, now),
            )
    printed = []
    for module, *_ in kinds.values():
        monkeypatch.setattr(module, "pdf_response", lambda *a, **kw: printed.append(kw) or "pdf")

    def seen(kind: str) -> list[tuple[bool, bool]]:
        """Whether the left-out check and the other one are on the page, the workbook and the PDF."""
        url = f"/tenants/{alpha}/{kind}/{quote(rows[kind], safe='')}"
        page = client.get(url)
        assert page.status_code == 200, kind
        book = load_workbook(BytesIO(client.get(f"{url}.xlsx").data))
        cells = [str(c) for sheet in book for row in sheet.iter_rows(values_only=True) for c in row if c is not None]
        assert client.get(f"{url}.pdf").status_code == 200
        given = printed.pop()  # a person's PDF is made from the short form of their page
        tables = [t for b in given["brief"].blocks for t in b.tables] if "brief" in given else given["report"].sections
        pdf = [str(c) for s in tables for row in s.rows for c in row]
        texts = (unescape(page.get_data(as_text=True)), "\n".join(cells), "\n".join(pdf))
        return [(PROBLEM_NAMES[out] in t, PROBLEM_NAMES[kept] in t) for t in texts]

    def counted(kind: str) -> int:
        """The findings counted in the list, all rows together."""
        page = client.get(f"/tenants/{alpha}/{kind}").get_data(as_text=True)
        return sum(
            int(n) for n in re.findall(r'data-label="Open findings"[^>]*>\s*<span class="pill[^>]*>(\d+)<', page)
        )

    make_user(db, "admin")
    login(client, "admin")
    everything = {kind: counted(kind) for kind in kinds}
    assert all(n >= 2 for n in everything.values()), everything
    for kind in kinds:
        assert seen(kind) == [(True, True)] * 3, kind

    client.post(f"/tenants/{alpha}/client-portal/preview")
    assert all(seen(kind) == [(False, True)] * 3 for kind in kinds)
    client.post("/client-portal/exit")
    client.post("/logout")

    make_user(db, "reader", role="client", tenants=[alpha])
    login(client, "reader")
    for kind in kinds:
        assert seen(kind) == [(False, True)] * 3, kind
        assert counted(kind) < everything[kind], kind
    month_end.put_back(db, alpha, period)
    for kind in kinds:
        assert seen(kind) == [(True, True)] * 3 and counted(kind) == everything[kind], kind


def _names_routes(client, tenant_id: int, page: str) -> bool:
    answer = client.get(f"/tenants/{tenant_id}/{page}")
    assert answer.status_code == 200, page
    return "routes-to-admin" in answer.text or "Routes to admin" in answer.text


def _routes_shown(client, tenant_id: int) -> dict[str, bool]:
    """Whether a client's own account comes across Routes to admin, by where it might."""
    page, home = f"/tenants/{tenant_id}/data/routes-to-admin", client.get(f"/tenants/{tenant_id}")
    menu = client.get(f"/tenants/{tenant_id}/data/mfa")
    assert home.status_code == menu.status_code == 200
    opens = {p: client.get(p).status_code for p in (page, f"{page}.csv", f"{page}.xlsx", f"{page}.pdf")}
    assert set(opens.values()) in ({200}, {404}), opens
    library = client.get(f"/tenants/{tenant_id}/data")
    return {
        "opens": opens[page] == 200,
        "home": "routes-to-admin" in home.text,
        "menu": "routes-to-admin" in menu.text,
        "library": "routes-to-admin" in library.text,
    }


def test_routes_to_admin_is_only_shown_when_picked_by_name(client, app, db, two_tenants, monkeypatch):
    """Every report is what installs with client accounts were given on an upgrade: nobody chose this one."""
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: False)
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    portal.save(db, portal.EVERYTHING, "admin")
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    shown = _routes_shown(client, alpha)
    assert not any(shown.values()), shown
    assert not any(_names_routes(client, alpha, page) for page in ("schedules", "report-history", "changes"))
    assert not portal.for_tenant(db, alpha).shows_report("routes-to-admin")

    portal.save(db, portal.Choice(frozenset(), frozenset({"mfa", "routes-to-admin"})), "admin", alpha)
    shown = _routes_shown(client, alpha)
    assert shown["opens"] and shown["menu"], shown


def test_everything_and_a_list_never_add_up_to_routes_to_admin():
    """A client in two groups sees what both show, and "every report" doesn't show it."""
    every, picked = portal.EVERYTHING, portal.Choice(frozenset(), frozenset({"mfa", "routes-to-admin"}))
    assert every.narrowed(picked).reports == picked.narrowed(every).reports == {"mfa"}
    assert picked.narrowed(picked).reports == picked.reports
    keys = ("mfa", "routes-to-admin")
    assert portal.added(every, picked, keys, ()).reports == ("routes-to-admin",)
    assert portal.added(portal.NOTHING, every, keys, ()).reports == ("mfa",)


def test_the_settings_say_a_report_has_to_be_picked_by_name(client, db, two_tenants):
    portal.save(db, portal.EVERYTHING, "admin")
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/admin/client-portal").text
    assert "All, including future additions, but not Routes to admin" in page
    box = re.search(r'<input type="checkbox" name="reports" value="routes-to-admin"[^>]*>', page)[0]
    assert "checked" not in box and "data-by-name" in box
    assert "checked" in re.search(r'<input type="checkbox" name="reports" value="mfa"[^>]*>', page)[0]
