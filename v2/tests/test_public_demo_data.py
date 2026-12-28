"""The public demo's own clients (scripts/demo_msp.py) and the container that makes them afresh every night
(deploy/public/demo.sh)."""

import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from contextlib import closing, redirect_stdout
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest

from officesentry import delivery, grades, month_end, store
from officesentry.config import load_config
from officesentry.db import connect
from officesentry.reports import (
    answers,
    data_reports,
    days,
    export,
    graphs,
    month_changes,
    monthly_review,
    names,
    rollups,
    summary,
    user_profile,
    views,
)
from officesentry.reports.profile.leaver_record import LAST_SIGN_IN
from officesentry.snapshot import TenantSnapshot
from officesentry.web import api, create_app, demo_tours, public_demo

V2 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(V2 / "scripts"))

import demo_data  # noqa: E402
import demo_msp  # noqa: E402
import demo_world  # noqa: E402
import screenshots  # noqa: E402
import website_example  # noqa: E402
from demo_sectors import SECTORS  # noqa: E402

from tests.conftest import login, make_user  # noqa: E402
from tests.figures import Figures, read  # noqa: E402
from tests.test_answers import assert_answer_opens_its_rows  # noqa: E402
from tests.test_api import issue  # noqa: E402

MICROSOFTS_OWN = ("Northwind Traders", "Fabrikam Dental Group", "Contoso Legal LLP")
# Between them: every licence the reports ask for, a copied-from-AD directory, the audit log add-on, somewhere
# in good shape and somewhere Exchange refuses. All thirty-two take two and a half minutes, which is the container's
# business, not every pull request's.
SOME = (*MICROSOFTS_OWN, "Pellbrook School Trust", "Wexmoor Wealth", "Vantrel Robotics", demo_msp.NO_EXCHANGE)
REMAKE = "If the demo is right, run python scripts/website_example.py in v2 and commit website/example.json."
REAL_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

# The first test to ask for the demo waits while its clients are made, which takes most of the usual two minutes.
pytestmark = pytest.mark.timeout(400)


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(demo_msp, "CLIENTS", [c for c in demo_msp.CLIENTS if c.name in SOME])
        patch.setattr(sys, "argv", ["demo_data.py", "--data-dir", str(folder), "--public"])
        with redirect_stdout(io.StringIO()) as said:
            demo_data.main()
    assert "Sign in as" not in said.getvalue()
    with closing(connect(load_config(data_dir=folder).db_path)) as db:
        yield db


def _tenants(db):
    return db.execute("SELECT * FROM tenants WHERE consented_at IS NOT NULL ORDER BY id").fetchall()


def test_the_clients_are_made_up_and_varied():
    clients = demo_msp.CLIENTS
    assert 25 <= len(clients) <= 40
    # The website links to the first three by number.
    assert tuple(c.name for c in clients[:3]) == MICROSOFTS_OWN
    assert max(Counter(c.name for c in clients).values()) == max(Counter(c.base for c in clients).values()) == 1
    assert {c.sector for c in clients} == set(SECTORS)
    assert len({c.plan for c in clients}) >= 5
    for c in clients:
        assert c.domain.endswith(".example")
        assert c.name in MICROSOFTS_OWN or c.tenant.endswith("demo")


def test_nobody_in_it_could_be_real(demo):
    """Every address is on a domain nobody can register, or in a tenant Microsoft or the demo made up."""
    made_up = re.compile(
        r"(\.example|\.onmicrosoft\.com|^example\.(com|org|net)|\.sharepoint\.com|^(\w+\.)*microsoft\.com)$"
    )
    ours = re.compile(r"^(northwindtraders|fabrikam|contoso|\w+demo)(-my|-admin)?$")
    domains, tenants = set(), set()
    for run, kind in [tuple(r) for r in demo.execute("SELECT DISTINCT run_id, kind FROM objects")]:
        text = json.dumps(store.run_objects(demo, run, kind), default=str)
        domains |= {a.rsplit("@", 1)[1].lower() for a in REAL_ADDRESS.findall(text)}
        tenants |= {m.lower() for m in re.findall(r"([\w-]+)\.(?:onmicrosoft|sharepoint)\.com", text)}
    assert domains and tenants
    assert not {d for d in domains if not made_up.search(d)}
    assert not {t for t in tenants if not ours.match(t)}


def test_nobody_in_it_is_an_admin(demo):
    users = {r["username"]: r for r in demo.execute("SELECT u.*, r.key FROM users u JOIN roles r ON r.id = u.role_id")}
    assert users[public_demo.USERNAME]["role"] == "analyst"
    assert demo.execute("SELECT value FROM settings WHERE key = ?", (public_demo.MARKER,)).fetchone()[0] == "1"
    assert not [name for name, u in users.items() if u["role"] == "admin" or u["key"] == "admin"]


def test_every_report_has_something_to_show(demo):
    hidden = data_reports.hidden(demo, None)
    assert hidden == {"azure-overview", "azure-backup", "azure-security"}  # not switched on in the demo yet
    empty = set(data_reports.REPORTS) - hidden
    for t in _tenants(demo):
        snap = TenantSnapshot(demo, t)
        for key in sorted(empty):
            report = data_reports.build(demo, t, key, snap=snap)
            if report and any(s.rows for s in report.sections):
                empty.discard(key)
    assert not empty


def _folder(demo) -> Path:
    return Path(demo.execute("PRAGMA database_list").fetchone()["file"]).parent


def _app(demo):
    cfg = load_config(data_dir=_folder(demo))
    cfg.testing = cfg.public_demo = True
    return create_app(cfg)


def test_the_newest_reports_differ_from_client_to_client(demo):
    """Their main figures come from each client's own data, not from the shared fixtures."""
    built = {
        (t["name"], key): data_reports.build(demo, t, key, opens=lambda k: True)
        for t in _tenants(demo)
        for key in (
            "people-first",
            "new-starters",
            "outside-organisations",
            "leavers",
            "email-threats",
            "microsoft-deadlines",
            "laptop-replacement",
            "laptop-protection",
            "copilot-ready",
            "software-weaknesses",
            "phone-numbers",
            "phone-calls",
        )
    }

    def figure(client: str, key: str, label: str):
        return next(tile.value for tile in built[client, key].tiles if tile.label == label)

    poor, good = "Fabrikam Dental Group", "Wexmoor Wealth"
    for key, label in (
        ("people-first", "People to look at first"),
        ("new-starters", "With something left to do"),
        ("outside-organisations", "To look at first"),
        ("leavers", "Leavers with something open"),
        ("email-threats", "Blocked links possibly opened"),
        ("microsoft-deadlines", "Affect this client"),
        ("laptop-replacement", "Replace now"),
        ("laptop-protection", "Computers needing attention"),
        ("copilot-ready", "Files shared with everyone"),
        ("software-weaknesses", "Known weaknesses"),
        ("phone-numbers", "Unused phone numbers"),
    ):
        assert figure(poor, key, label) > figure(good, key, label), key
    for key, label in (("email-threats", "Phishing caught"), ("laptop-protection", "Protected")):
        assert len({figure(name, key, label) for name in SOME if name != demo_msp.NO_EXCHANGE}) >= 5, key


def test_phone_calls_go_back_a_year(demo):
    fabrikam = next(t for t in _tenants(demo) if t["name"] == "Fabrikam Dental Group")
    report = data_reports.build(demo, fabrikam, "phone-calls", opens=lambda k: True)
    months = next(s for s in report.sections if s.title == "Month by month").rows
    assert len(months) >= 12
    made = [row[1] for row in months[1:]]  # this month has only begun
    assert min(made) > max(made) / 2  # each read in full


def test_the_homepages_finding_is_in_the_demo(demo):
    """The website's front page follows one account at Fabrikam and links to it here."""
    shown = json.loads((V2.parent / "website" / "example.json").read_text(encoding="utf-8"))
    finding = shown["finding"]
    page = _app(demo).test_client().get(finding["demo"]).get_data(as_text=True)
    assert shown["client"] in page and finding["account"] in page
    ours = demo.execute(
        "SELECT f.id FROM findings f JOIN tenants t ON t.id = f.tenant_id WHERE t.name = ? AND f.subject = ?"
        " AND f.rule_key = 'admin_mfa' AND f.severity = ? AND f.resolved_at IS NULL AND f.accepted_at IS NULL",
        (shown["client"], finding["account"], finding["severity"]),
    ).fetchall()
    assert len(ours) == 1


def test_the_settings_pages_are_filled_in(demo):
    """Each settings page a visitor opens reads like a real MSP's, with nothing saved there given away."""
    app = _app(demo)
    client, vault = app.test_client(), app.extensions["officesentry.vault"]
    secrets = [
        vault.decrypt(r["value"])
        for r in demo.execute("SELECT value FROM settings WHERE key LIKE '%\\_enc' ESCAPE '\\'")
    ]
    assert len(secrets) == 4  # the mail app's key, the webhook, and Autotask's two
    secrets.append(vault.decrypt(demo.execute("SELECT value_enc FROM service_keys").fetchone()[0]))  # Hudu's
    shows = {
        "/admin/users": "sam.lead",
        "/admin/roles": "Apprentice",
        "/admin/email": "reports@harbourit.example",
        "/admin/alerts": "findings.new via teams",
        "/admin/autotask": "Service desk",
        "/admin/documentation": "Contoso Legal LLP (#",
        "/admin/report-defaults": "Licence waste",
        "/admin/activity": "Break-glass account, reviewed",
        "/admin/branding": "Harbour IT service desk",
        "/admin/connections": "Harbour IT app",
        "/admin/defender": "Office Sentry reads Defender for Endpoint every night.",
        "/admin/status": "Everything is working.",
        "/admin/tenants": "Contoso Legal LLP",
        "/admin/prices": "895",
        "/tenants/3/overrides": "Alex, your account manager",
    }
    for url, text in shows.items():
        page = client.get(url).get_data(as_text=True)
        assert text in page, url
        assert not [s for s in secrets if s in page], url
        assert "PRIVATE KEY-----" not in page, url


def _rows_at(db, tenant, key, href) -> int:
    """How many rows the table an address opens is left with, on the day it's for."""
    parts = urlsplit(href)
    query = parse_qsl(parts.query)
    on = dict(query).get("on")
    as_of = graphs.end_of(date.fromisoformat(on)) if on else None
    report = data_reports.build(db, tenant, key, as_of=as_of)
    tables, view = views.table_slugs(report), views.View.parse(query)
    at = tables.index(parts.fragment.removeprefix("t-"))
    return len(views.rows_shown(report.sections[at], tables[at], view, report.generated_at.date()))


def test_every_step_of_a_graph_names_its_rows(demo):
    """Over every report with a line to open: what joined and left a figure comes to the step, and the link beside it
    opens as many rows as the line says."""
    links = {"link": lambda d: f"?step={d}", "on": lambda d: f"?on={d}" if d else ""}
    named = steps = 0
    for tenant in _tenants(demo):
        for key in data_reports.REPORTS:
            report, snap = data_reports.build(demo, tenant, key), TenantSnapshot(demo, tenant)
            if report.unavailable:
                continue
            draws = [*graphs.names(report).values(), *(["left"] if graphs.offer(report, snap) else [])]
            assert not (draws and data_reports.DECLARED[key].draws_on), key  # its lines count what a reader can't see
            for name in draws:

                def opened(step=None, report=report, snap=snap, name=name, tenant=tenant):
                    how = {"opens": data_reports.everything, "step": step, **links}
                    return graphs.open_graph(demo, tenant, report, snap, name, **how)

                for step in opened().steps:
                    g = opened(step.day)
                    steps += 1
                    if g.note:
                        assert key != "file-permissions" or g.note != graphs.UNEVEN  # its daily count is its table's
                        assert not g.came and not g.went
                        continue
                    named += 1
                    was, now = (int(n.replace(",", "")) for n in (step.was, step.now))
                    where = (tenant["name"], key, name, step.day)
                    assert now - was == g.joined - g.left, where
                    assert _rows_at(demo, tenant, key, g.rows) == now if g.rows else not now, where
    assert named > 0.9 * steps > 40


def test_every_day_opens_what_it_counts(demo):
    seen = set()
    for tenant in _tenants(demo):
        for key in days.DAYS:
            report, snap = data_reports.build(demo, tenant, key), TenantSnapshot(demo, tenant)
            found = days.build(report, snap)
            for d in found.days if found else ():
                if not d.read:
                    continue
                seen.add(key)
                if rows := found.rows_on(d.day):
                    n = _rows_at(demo, tenant, key, views.rows_link(report, rows))
                    assert (n > 0) == bool(d.base or d.extra) if key == "mail-flow" else n == d.base + d.extra
                else:
                    listed = days.signin_list(demo, tenant["id"], d.day)
                    assert sum(s.failed for s in listed) == d.extra
                    assert sum(s.result == "Signed in" for s in listed) == d.base
    assert seen == days.DAYS.keys()


def test_the_clients_differ_and_have_a_past(demo):
    letters = {t["name"]: grades.assess(demo, t).letter for t in _tenants(demo)}
    assert letters["Wexmoor Wealth"] == "A" and letters["Fabrikam Dental Group"] in "DE"
    since = {
        t["name"]: demo.execute(
            "SELECT julianday('now') - julianday(MIN(finished_at)) FROM runs WHERE tenant_id = ?", (t["id"],)
        ).fetchone()[0]
        for t in _tenants(demo)
    }
    assert since["Northwind Traders"] > 330
    for sql in (
        "SELECT COUNT(*) FROM findings WHERE resolved_at IS NOT NULL",
        "SELECT COUNT(*) FROM findings WHERE accepted_at IS NOT NULL",
        "SELECT COUNT(*) FROM report_reviews WHERE state = 'sent'",
        "SELECT COUNT(*) FROM issued_reports",
        "SELECT COUNT(*) FROM tenants WHERE consented_at IS NULL",  # one still to approve
    ):
        assert demo.execute(sql).fetchone()[0], sql


# Names that say different things in different places, and why nobody could take one for another.
APART = {
    "to review": "all clients: the rows of the report the page is about",
    "met": "our own standard's settings on one page and Microsoft's baseline on the other, as the pages are called",
    "couldn't be read": "the same two pages",
    "last read": "when each data source on its own page was read",
}
# Pages about one thing (a person, a check, a design), named after it, and the ones that do something
ONE_THING = re.compile(
    r"/(users|groups|mailboxes|devices|sites|findings|designs|evidence|email-this|report-history|check|happened)/."
    r"|/data/|/(refresh|share|cut-off|offboard|sign-in)$|\.(csv|xlsx|docx|txt|zip|json|png)$"
)
EVERY_CLIENT = (
    *("/", "/clients", "/changes", "/changes.pdf", "/seats", "/renewals", "/upcoming", "/admin/tenants"),
    *("/across/review", "/across/our-work", "/across/our-work.pdf", "/across/standard", "/across/microsoft-baseline"),
)


def test_one_name_gives_one_number(demo, tmp_path, monkeypatch):
    """Every report for every client, the pages, PDFs, emails and API answers about a client in a bad way and one in a
    good way, what the bad one's own people see, and every page that compares clients: a figure's name gives the same
    number wherever it's read. When this fails, either one of the pages counts wrongly or the two figures aren't the
    same thing and one needs a name that says so (then its old name goes in ``reports/names.py``)."""
    shutil.copytree(_folder(demo), tmp_path / "copy")  # the visitor's account opens less than the team's do
    monkeypatch.setattr(export, "_draw", lambda page, base: drawn.append(page) or b"%PDF-1.7")
    drawn: list[str] = []
    settings = {"require_mfa": "off", "secure_cookies": False, "extra": {"disable_csrf": True}}
    cfg = load_config(data_dir=tmp_path / "copy", testing=True, **settings)
    app, seen, emails = create_app(cfg), Figures(), 0
    clients = {t["name"]: t for t in _tenants(demo)}
    poor, good = clients["Fabrikam Dental Group"], clients["Wexmoor Wealth"]

    for name, t in clients.items():
        for key in data_reports.REPORTS:
            report = data_reports.build(demo, t, key, opens=data_reports.everything)
            for f in (*report.tiles, *report.highlights):
                seen.add(name, f.label, f.value, key)
                if f.trend:  # the line under it ends on it
                    seen.add(name, f.label, f.trend.last, f"{key}'s graph")

    with closing(connect(cfg.db_path)) as db:
        uid = make_user(db, "team", all_tenants=True)
        make_user(db, "theirs", role="client", tenants=(poor["id"],))
        db.commit()
        team, theirs = app.test_client(), app.test_client()
        login(team, "team")
        login(theirs, "theirs")

        def pages(who, start, inside):
            """Each page linked to from ``start`` that's ``inside``, and what's on it."""
            todo, read_ = list(start), set()
            while todo:
                url = re.split(r"[?#]", todo.pop())[0]
                if url in read_ or not inside(url):
                    continue
                read_.add(url)
                drawn.clear()
                resp = who.get(url)
                if resp.status_code == 200 and (drawn or resp.mimetype == "text/html"):
                    page = drawn[0] if drawn else resp.get_data(as_text=True)
                    yield url, page
                    todo += re.findall(r'href="(/[^"]*)"', page)
            assert len(read_) > 10

        for t, who, about in (
            (poor, team, poor["name"]),
            (good, team, good["name"]),
            (poor, theirs, f"{poor['name']}, as its own people see it"),
        ):
            base = f"/tenants/{t['id']}"
            start = [base] + [f"{base}/{pdf}.pdf" for pdf in ("report", "changes", "projects", "seats", "users")]
            for url, page in pages(
                who, start, lambda u, b=base: f"{u}/".startswith(f"{b}/") and not ONE_THING.search(u)
            ):
                for label, said in read(page)[0]:
                    seen.add(about, label, said, url)

        across = [*EVERY_CLIENT, *(f"/across/{key}" for key in data_reports.REPORTS)]
        for url, page in pages(team, across, set(across).__contains__):
            figures, rows = read(page)
            for label, said in figures:
                seen.add("every client", label, said, url)
            for name in clients:
                its = [row for row in rows if row and row[0][1].startswith(name)]
                for label, said in its[0][1:] if len(its) == 1 else ():  # not a list of its licences or renewals
                    if not label.startswith("Since "):  # how the page's own figure has moved
                        seen.add(name, label, said, url)

        for schedule in db.execute("SELECT * FROM email_schedules"):
            t = next((t for t in clients.values() if t["id"] == schedule["tenant_id"]), None)
            if t:
                email = delivery.build_report_email(app, db, schedule, t, [], attach=False)
            elif schedule["tenant_id"] is None:
                email = delivery.digest_builder(schedule)(app, db, schedule, [], attach=False)
            else:
                continue  # one still to approve
            emails += 1
            for label, said in read(email.email.html)[0]:
                seen.add(t["name"] if t else "every client", label, said, f"the email {email.email.subject!r}")
        assert emails > 3

        _, header = issue(db, uid)
        for name, t in clients.items():
            answer = app.test_client().get(f"/api/v1/clients/{t['id']}", headers=header).get_json()["data"]
            for f in answer["figure_details"]:
                money = isinstance(f["value"], dict)
                said = f["value"]["amount"] if money else f"{f['value']}{f['unit'] if f['unit'] == '%' else ''}"
                seen.add(name, f["label"], said, "the API")
    clashes = seen.clashes(APART)
    assert not clashes, "\n".join(clashes)


def test_a_renamed_figure_keeps_its_address_and_its_api_name(demo):
    """``names.FIGURES``: each is what a report calls a figure now, a bookmarked graph still opens by the old name, and
    the API's column still has it, with nothing else in the report taking it."""
    clients, seen, graphed = _tenants(demo), set(), 0
    for key, renamed in names.FIGURES.items():
        for t in clients:
            report = data_reports.build(demo, t, key, opens=data_reports.everything)
            figures = [*report.tiles, *report.highlights]
            seen |= {(key, f.label) for f in figures if f.label in renamed}
            kept = [names.kept_as(key, f.label) for f in figures]
            assert len(set(kept)) == len(kept), (key, kept)
            for f in figures:
                if f.label in renamed and (address := graphs.names(report).get(id(f))):
                    assert address == views.slug(renamed[f.label])
                    graphed += 1
        data = rollups.build(demo, clients, key, opens=data_reports.everything)
        column = api._column_names(data)
        for new, old in renamed.items():
            if f"c:{new}" in column:
                assert column[f"c:{new}"] == views.slug(old).replace("-", "_"), (key, new)
    assert seen == {(key, new) for key, renamed in names.FIGURES.items() for new in renamed}
    assert graphed


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("sh") is None, reason="needs a Unix shell")
def test_the_container_swaps_in_new_data_each_night(tmp_path):
    """demo.sh with the clock, the portal and the data generator replaced: a new day is made beside the old one
    and then served, midnight only refreshes, and a night that fails keeps yesterday's."""
    tools, data, log, renewed = tmp_path / "bin", tmp_path / "data", tmp_path / "log", tmp_path / "renewed"
    tools.mkdir()
    data.mkdir()
    (data / "left over").write_text("", encoding="utf-8")
    hour = tmp_path / "hour"
    fake = {
        "date": f"import sys, datetime as d\nnow = d.datetime(2026, 1, 1) + d.timedelta(hours=int(open({str(hour)!r})"
        ".read()))\nprint((now - d.timedelta(hours=4 * ('-d' in sys.argv))).date())",
        "python": "import os, sys\nfolder = sys.argv[sys.argv.index('--data-dir') + 1]\n"
        f"what = 'refresh' if '--refresh' in sys.argv else 'make'\nfail = os.path.exists({str(tmp_path / 'fail')!r})\n"
        f"open({str(log)!r}, 'a').write(f'{{what}} {{os.path.basename(folder)}}\\n')\nsys.exit(1 if fail else 0)",
        "gunicorn": "import os, signal, time\nfolder = os.path.basename(os.environ['OFFICESENTRY_DATA_DIR'])\n"
        f"signal.signal(signal.SIGHUP, lambda *_: open({str(renewed)!r}, 'a').write(folder + '\\n'))\n"
        f"open({str(log)!r}, 'a').write('serve ' + os.path.basename(os.environ['OFFICESENTRY_DATA_DIR']) + '\\n')\n"
        f"while not os.path.exists({str(tmp_path / 'crash')!r}): time.sleep(0.05)",
    }
    for name, code in fake.items():
        (tools / name).write_text(f"#!{sys.executable}\n{code}\n", encoding="utf-8")
        (tools / name).chmod(0o755)
    hour.write_text("12", encoding="utf-8")
    env = os.environ | {"PATH": f"{tools}:{os.environ['PATH']}", "DEMO_DATA": str(data), "DEMO_TICK": "0.1"}
    script = subprocess.Popen(["sh", "deploy/public/demo.sh"], cwd=V2, env=env)  # noqa: S603, S607

    def until(*lines):
        for _ in range(200):
            seen = log.read_text(encoding="utf-8").split("\n")[:-1] if log.exists() else []
            if len(seen) >= len(lines):
                break
            assert script.poll() is None
            time.sleep(0.05)
        assert seen == list(lines)

    try:
        until("make a", "serve a")
        assert not (data / "left over").exists()
        hour.write_text("25", encoding="utf-8")  # 01:00
        until("make a", "serve a", "refresh a")
        hour.write_text("28", encoding="utf-8")  # 04:00
        first = ("make a", "serve a", "refresh a", "make b", "serve b")
        until(*first)
        (tmp_path / "fail").write_text("", encoding="utf-8")
        hour.write_text("52", encoding="utf-8")
        until(*first, "make a")
        (tmp_path / "fail").unlink()
        hour.write_text("76", encoding="utf-8")
        until(*first, "make a", "make a", "serve a")
        # Each night, before the new data is made, the portal's processes gave way to new ones, and with them the
        # memory a day of PDFs left them holding. Both together were more than the container has.
        assert renewed.read_text(encoding="utf-8").split() == ["a", "b", "b"]
        (tmp_path / "crash").write_text("", encoding="utf-8")
        assert script.wait(10) == 1  # Docker starts it again
    finally:
        script.kill()


def test_what_the_reports_say_matches_their_rows(demo):
    """Every number in a sentence under a report's title opens exactly the rows it counts, for clients in a good way
    and a bad one."""
    said = []
    for t in _tenants(demo):
        for key in answers.ANSWERS:
            report = answers.build(demo, t, key, opens=data_reports.everything)
            if report.answer:
                assert_answer_opens_its_rows(report)
                said.append(report.answer.text)
    assert any("belong" in s for s in said) and any("because" in s for s in said) and any("All " in s for s in said)


def test_a_leavers_record_is_in_an_order_that_can_happen(demo):
    """Nobody signs in or changes a password after their sign-in was blocked, and nothing is listed twice."""
    looked = 0
    for t in _tenants(demo):
        for user in TenantSnapshot(demo, t).objects("users", "user") or []:
            if user.get("accountEnabled") or user["_id"][0] not in "du" or user.get("userType") == "Guest":
                continue
            made = user_profile.leaver_sheet(demo, t, user["_id"], datetime.now(UTC), data_reports.everything).record
            theirs = [s.at for s in made.steps if s.title in (LAST_SIGN_IN, "Password changed")]
            assert len(theirs) <= 2 and all(at <= made.blocked.at for at in theirs), (t["name"], user["displayName"])
            looked += 1
    assert looked


@pytest.mark.parametrize("hour", (0, 4, 9, 12, 16, 20, 23))
def test_a_leaver_signs_in_before_being_blocked_whenever_the_demo_is_made(monkeypatch, hour):
    """The demo is made again every night, and after a deploy at any hour."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 25, hour, 5, tzinfo=tz)

    monkeypatch.setattr(demo_world, "datetime", Clock)
    looked = 0
    for client in demo_msp.CLIENTS:
        world = demo_world.World(client, 0)
        blocked = {
            row["targetResources"][0]["id"]: row["activityDateTime"][:19]
            for row in world.audits(90)
            if row["activityDisplayName"] == "Disable account"
        }
        for p in world.leavers:
            user = world.user(p)
            for at in (user["signInActivity"]["lastSignInDateTime"], user["lastPasswordChangeDateTime"]):
                assert at[:19] < blocked[p.uid], (client.name, p.name)
            looked += 1
    assert looked


def test_secure_score_moved_as_much_on_every_page(demo):
    """The report knows every day and the other pages what was kept a month ago, so the demo keeps the same score."""
    compared = 0
    for t in _tenants(demo):
        moved = data_reports.build(demo, t, "secure-score", opens=data_reports.everything).facts
        figures = {f.key: f for f in month_changes.build(demo, t, 30).figures}
        if moved.get("pct_then") is None or (f := figures.get("secure_score.pct")) is None or f.delta is None:
            continue
        compared += 1
        assert f.delta == pytest.approx(moved["pct"] - moved["pct_then"], abs=0.15), t["name"]
    assert compared > 3


def test_a_shared_files_scan_is_dated_by_its_own_day(demo):
    """What Shared files says it read, on a day in the past, happened by then."""
    looked = 0
    for t in _tenants(demo):
        for run in demo.execute(
            "SELECT finished_at FROM runs WHERE tenant_id = ? AND collector = 'shared_files'", (t["id"],)
        ).fetchall():
            snap = TenantSnapshot(demo, t, as_of=datetime.fromisoformat(run["finished_at"]))
            for cursor in snap.objects("shared_files", "drive_cursor") or []:
                assert cursor["fullScanAt"] <= cursor["checkedAt"] <= run["finished_at"]
                looked += 1
    assert looked


def test_nobody_gets_in_the_old_way_where_a_policy_stops_them(demo):
    """Conditional Access can't say nobody signs in the old way beside a report that names somebody who does."""
    said = Counter()
    for t in _tenants(demo):
        stopped, used = (
            answers.build(demo, t, key, opens=data_reports.everything).answer
            for key in ("conditional-access", "legacy-auth")
        )
        if stopped and used:
            pair = "can't sign in the old ways" in stopped.text, "signed in the old way" in used.text
            assert pair != (True, True), t["name"]
            said[pair] += 1
    assert said[(True, False)] and said[(False, True)]


def test_the_website_shows_what_this_client_says_here(demo):
    """The website's front page says what the demo's own Fabrikam says in its review, finding and reports, and its
    link opens the account it names (scripts/website_example.py). The example reports and the pictures beside them
    come from these clients too (``screenshots.PUBLIC``), so no two of them disagree."""
    tenants = [dict(t) for t in _tenants(demo)]
    client = next(t for t in tenants if t["name"] == screenshots.SHOWCASE)
    shown = website_example.build(demo, client["id"])
    review = monthly_review.build(demo, client)
    words = summary.monthly(review)
    assert shown["review"]["headline"] == words.verdict.headline and shown["review"]["detail"] == words.verdict.detail
    # What the page says needs a decision is what the client's own review leads with.
    period = month_end.current_period("Europe/London")
    asked = summary.decisions(
        review, month_end.report_context(demo, client["id"], period, staff=False)["month_end"]["actions"]
    )
    assert asked.heading == summary.ASKED and asked.lead[0].title == shown["review"]["next_step"]
    figures = {k.key: k.value for k in review.kpis}
    assert dict(shown["review"]["figures"]) == {
        "Users with MFA": f"{figures['mfa.registered_pct']:g}%",
        "Licence waste / month": f"£{figures['waste']:,.2f}",
    }
    finding = shown["finding"]
    assert dict(finding["facts"])["MFA methods"] == "None" and finding["days"] > 0 and finding["meaning"]
    gaps = next(s for s in data_reports.build(demo, client, "mfa").sections if s.title == "Accounts with a gap")
    critical = [str(r[0]) for r, flag in zip(gaps.rows, gaps.flags, strict=True) if flag == "critical"]
    assert finding["demo"].startswith(f"/tenants/{client['id']}/data/mfa?") and critical == [finding["account"]]
    rows = {c["name"]: c["open"] for c in shown["clients"]}
    assert [c["name"] for c in shown["clients"]] == list(MICROSOFTS_OWN)
    for t in tenants[:3]:
        counts = monthly_review.build(demo, t).counts
        assert rows[t["name"]] == [counts[s] for s in ("critical", "high", "medium", "low")]
    saved = json.loads((V2.parent / "website" / "example.json").read_text(encoding="utf-8"))
    # The whole saved file, to the figure. Only the day it was made, and how many clients this short demo has, differ.
    assert saved.pop("managed") == len(demo_msp.CLIENTS) + 1  # and the one still to approve
    apart = {k: (saved.get(k), shown.get(k)) for k in saved.keys() | shown.keys() if saved.get(k) != shown.get(k)}
    apart = {k: v for k, v in apart.items() if k not in ("date", "managed")}
    assert not apart, f"The website's front page and the demo disagree. {REMAKE} {apart}"
    # The MFA guide follows the same client, so the accounts it names have the gaps it says they have.
    guide = (V2.parent / "website/pages/how-to/mfa-report.md").read_text(encoding="utf-8")
    named = set(re.findall(r"[\w.]+@fabrikam\.example", guide))
    assert finding["account"] in named and named <= {str(r[0]) for r in gaps.rows}


def test_the_front_pages_figures_are_on_the_demos_own_pages(demo):
    """What a visitor reads on the website is what the demo's pages say, as printed there."""
    saved, app = json.loads(website_example.FILE.read_text(encoding="utf-8")), _app(demo)
    visitor = app.test_client()

    def words(url):
        page = visitor.get(url).get_data(as_text=True)
        return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page.split("<main", 1)[1])).split())

    listed = re.sub(r" (critical|high|medium|low)(?= )", "", words("/"))  # each figure says which it is
    for client in saved["clients"]:
        counts = f" {' '.join(str(n) for n in client['open'])} "
        rows = [listed[m.start() :][:400] for m in re.finditer(re.escape(client["name"]), listed)]
        assert any(counts in r and client["secure_score"] in r and client["mfa"] in r for r in rows), client["name"]
    client = next(c for c in saved["clients"] if c["name"] == saved["client"])
    review = words(f"/tenants/{client['id']}/report")
    for said in (saved["review"]["headline"], saved["review"]["detail"], saved["review"]["next_step"]):
        assert said in review
    for name, figure in saved["review"]["figures"]:
        assert figure in review, name
    finding = demo.execute(
        "SELECT id FROM findings WHERE tenant_id = ? AND rule_key = ? AND severity = 'critical'"
        " AND resolved_at IS NULL",
        (client["id"], website_example.CHECK),
    ).fetchone()[0]
    sheet = words(f"/tenants/{client['id']}/findings/{finding}").split("Evidence", 1)
    assert f"open {saved['finding']['days']} days" in sheet[0]
    for name, fact in saved["finding"]["facts"]:
        assert fact in sheet[1], name


@pytest.mark.parametrize("hours", [0.5, 12, 23.5])
def test_the_figures_hold_until_the_demo_is_made_again(demo, hours):
    """The website is read at any hour, and the demo is as old as its last night: neither may be a day out."""
    tenant = demo.execute("SELECT id FROM tenants WHERE name = ?", (website_example.CLIENT,)).fetchone()[0]
    made = demo.execute("SELECT MAX(finished_at) FROM runs WHERE tenant_id = ?", (tenant,)).fetchone()[0]
    later = datetime.fromisoformat(made) + timedelta(hours=hours)
    saved = json.loads(website_example.FILE.read_text(encoding="utf-8"))
    shown = website_example.build(demo, tenant, later)
    assert shown["finding"] == saved["finding"] and shown["clients"] == saved["clients"]


def test_the_front_page_gives_no_dates_the_demo_would_outrun():
    """The demo's dates move every night, so the website says how long ago instead."""
    saved = json.loads(website_example.FILE.read_text(encoding="utf-8"))
    del saved["date"]  # when the example reports were made, and said beside them only
    assert not re.search(r"\b20\d\d\b", json.dumps(saved))
    for name in ("_finding.html", "_client_example.html"):
        words = (V2.parent / "website" / "templates" / name).read_text(encoding="utf-8")
        assert "collected on" not in words


def test_the_tours_follow_the_front_pages_client(demo):
    assert demo_tours.CLIENT == website_example.CLIENT == screenshots.SHOWCASE
    visitor = _app(demo).test_client()
    for key, tour in demo_tours.TOURS.items():
        assert 3 <= len(tour.stops) <= 4
        for n, stop in enumerate(tour.stops, 1):
            resp = visitor.get(f"/demo/tours/{key}/{n}", follow_redirects=True)
            page = html.unescape(resp.get_data(as_text=True))
            assert resp.status_code == 200 and stop.title in page and stop.text in page, (key, n)
            assert f"{n} of {len(tour.stops)}" in page
            if stop.jump:
                assert f'id="{stop.jump[1]}"' in page
    account = "breakglass@fabrikam.example"
    for n in (2, 3):  # the problem, then the account it's about
        assert account in visitor.get(f"/demo/tours/engineer/{n}", follow_redirects=True).get_data(as_text=True)


def test_pictures_beside_the_example_reports_are_of_these_clients():
    assert screenshots.PUBLIC <= {s.name for s in screenshots.SHOTS} | screenshots.PDF_SHOTS.keys()
    used = {"tenant-overview", "phone-overview", "mfa", "pdf-review"}  # the front page and the examples page
    used |= {
        name
        for page in (V2.parent / "website/pages").rglob("*.md")
        for name in re.findall(r"docs/screenshots/([\w-]+)\.png", page.read_text(encoding="utf-8"))
    }
    assert used <= screenshots.PUBLIC
    assert screenshots.SAVER in {c.name for c in demo_msp.CLIENTS}
