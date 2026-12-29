"""The open findings as jobs, and what they may say to whom."""

import html
import re

from officesentry import findings, store
from officesentry.findings import standing
from officesentry.reports import findings_jobs, views
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user, owned
from tests.seed import seed_tenant
from tests.test_roles import role_user


def _open(db, tenant_id):
    return db.execute(
        "SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL AND accepted_at IS NULL", (tenant_id,)
    ).fetchall()


def _jobs(page):
    """The jobs drawn: {check: (figure, the finding ids listed)}."""
    out = {}
    for part in page.split('<details class="job" id="check-')[1:]:
        part = part.split("</details>\n  ")[0] if "line-actions" not in part else part
        key = part.split('"')[0]
        n = int(re.search(r'<span class="row-figure"><strong>([\d,]+)', part)[1].replace(",", ""))
        out[key] = (n, [int(i) for i in re.findall(r'class="job-more" data-finding="(\d+)"', part)])
    return out


def _page(client, tenant_id, query=""):
    resp = client.get(f"/tenants/{tenant_id}/findings{query}")
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def test_one_job_for_each_problem_holds_exactly_its_findings_worst_first(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    rows = _open(db, alpha)
    jobs = _jobs(_page(client, alpha))
    wanted = {}
    for f in rows:
        wanted.setdefault(f["rule_key"], []).append(f)
    assert {k: n for k, (n, _) in jobs.items()} == {k: len(v) for k, v in wanted.items()}
    for key, (n, listed) in jobs.items():
        ids = {f["id"] for f in wanted[key]}
        assert set(listed) <= ids and len(listed) == min(n, findings_jobs.ROWS)
    rank = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    worst = [min(rank[f["severity"]] for f in wanted[key]) for key in jobs]
    assert worst == sorted(worst)


def test_a_job_uses_the_overviews_words_only_while_it_has_all_of_its_findings(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    results = {r.key: r for r in standing(TenantSnapshot(db, store.get_tenant(db, alpha)))}
    key = next(k for k, r in results.items() if len(r.findings) > 1 and r.summary.rstrip(".") != r.problem)
    summary = results[key].summary.rstrip(".")

    def title(page):
        return html.unescape(re.search(rf'id="check-{key}".*?<span class="job-name">(.*?)</span>', page, re.S)[1])

    assert title(_page(client, alpha)) == summary
    one = db.execute("SELECT id FROM findings WHERE tenant_id = ? AND rule_key = ?", (alpha, key)).fetchone()["id"]
    client.post(f"/findings/{one}/accept", data={"note": "Fine", "until": "2099-01-01", **owned(db)})
    after = title(_page(client, alpha))
    assert after == results[key].problem and after != summary  # "3 of 5" would no longer be what's listed


def test_the_full_list_is_one_click_away_and_opens_for_whatever_only_a_table_does(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = _page(client, alpha, "?f=open-findings/flag:high")
    assert 'class="job"' in page and 'id="tbl-open-findings"' not in page
    full = re.search(r'href="([^"]*list=1[^"]*)"', page)[1].replace("&amp;", "&")
    listed = client.get(full).get_data(as_text=True)
    assert 'id="tbl-open-findings"' in listed and 'class="job"' not in listed and "Severity: High" in listed
    for table_only in ("sort=open-findings/first-seen:asc", "by=open-findings:thing", "hide=open-findings/category"):
        assert 'id="tbl-open-findings"' in _page(client, alpha, f"?{table_only}")
    assert not findings_jobs.shows(views.View.parse("sort=open-findings/first-seen:asc"))
    # The same rows either way.
    high = {f["id"] for f in _open(db, alpha) if f["severity"] == "high"}
    assert {int(i) for i in re.findall(r'data-key="(\d+)"', listed.split('id="t-accepted-risks"')[0])} == high
    assert sum(n for n, _ in _jobs(page).values()) == len(high)


def test_a_person_in_a_job_opens_their_page_and_a_client_never_sees_the_teams_part(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    make_user(db, "sam", role="analyst", tenants=[alpha])
    make_user(db, "client", role="client", tenants=[alpha])
    row = db.execute("SELECT * FROM findings WHERE tenant_id = ? AND rule_key = 'admin_mfa'", (alpha,)).fetchone()
    who = db.execute("SELECT id FROM users WHERE username = 'sam'").fetchone()["id"]
    findings.hand(db, row["id"], who, "admin")
    db.commit()
    login(client, "admin")
    page = _page(client, alpha)
    job = page.split('id="check-admin_mfa"')[1].split('<details class="job"')[0]
    assert f'href="/tenants/{alpha}/users/' in job and "What to do" in job
    assert 'href="https://entra.microsoft.com/' in job and "sam" in job and "Hand on" in job
    client.post("/logout")
    login(client, "client")
    page = _page(client, alpha)
    job = page.split('id="check-admin_mfa"')[1].split('<details class="job"')[0]
    assert "What to do" in job
    for private in ("sam", "Hand", "Nobody has this", "entra.microsoft.com", "/work/"):
        assert private not in job


def test_handing_on_a_job_hands_all_of_it_and_comes_back_to_it(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    make_user(db, "sam", role="analyst", tenants=[alpha])
    who = db.execute("SELECT id FROM users WHERE username = 'sam'").fetchone()["id"]
    login(client, "admin")
    page = _page(client, alpha)
    key = max(_jobs(page), key=lambda k: _jobs(page)[k][0])
    job = page.split(f'id="check-{key}"')[1].split('<details class="job"')[0]
    form = re.search(r'<form method="post" action="([^"]*/work/hand)"[^>]*>(.*?)</form>', job, re.S)
    fields = re.findall(r'name="(\w+)" value="([^"]*)"', form[2])
    data = {}
    for name, value in fields:
        data.setdefault(name, []).append(value)
    resp = client.post(form[1], data={**data, "to": str(who)})
    assert resp.status_code == 302 and resp.headers["Location"].endswith(f"/tenants/{alpha}/findings#check-{key}")
    held = db.execute(
        "SELECT COUNT(*), SUM(handed_to = ?) FROM findings"
        " WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL",
        (who, alpha, key),
    ).fetchone()
    assert held[0] == held[1] > 0
    assert "Handed to sam" in _page(client, alpha)


def test_who_has_a_job():
    names = {1: "you", 2: "sam"}
    assert findings_jobs.who_has([None, None], names) == ""
    assert findings_jobs.who_has([2, 2], names) == "sam"
    assert findings_jobs.who_has([2, 2, None, 1], names) == "sam (2), you (1), nobody (1)"
    assert findings_jobs.who_has([9], names) == "a deleted account"


def test_a_jobs_menu_says_hand_on_and_names_who_it_cannot_go_to(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    role_user(db, "desk", "first_line", tenants=[alpha])
    role_user(db, "far", "first_line", tenants=[bravo])
    login(client, "admin")
    page = html.unescape(_page(client, alpha))
    assert re.search(r'<summary class="btn sm ghost"[^>]*>Hand on<', page)
    assert "<option disabled>desk: their role doesn't open findings</option>" in page
    assert "far: " not in page  # doesn't see this client, so isn't named
