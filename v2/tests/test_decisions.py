"""What a client is asked to decide (``summary.decisions``): the monthly review, its PDF, its email and the client's
home page open with the same points in the same words, each with the way to its evidence and its date."""

from __future__ import annotations

import re
from dataclasses import replace
from html import unescape

from officesentry import delivery, month_end, store
from officesentry.checks import RULES
from officesentry.reports import asks, monthly_review, summary
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_client_pages import _plan
from tests.test_email import _row, _schedule
from tests.test_month_end import this_month


def _text(resp) -> str:
    assert resp.status_code == 200
    return unescape(resp.get_data(as_text=True))


def _act(db, tenant_id, title, status="planned", detail="", rule_key=None):
    month_end.add_action(db, tenant_id, title, detail, "admin")
    db.execute(
        "UPDATE report_actions SET status = ?, rule_key = ? WHERE tenant_id = ? AND title = ?",
        (status, rule_key, tenant_id, title),
    )


def test_every_copy_of_the_month_opens_with_the_same_decisions(app, client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    lead = summary.decisions(monthly_review.build(db, tenant)).lead
    assert len(lead) == summary.LEAD and all(d.request and d.checked and d.anchor for d in lead)
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    schedule = _row(db, "email_schedules", _schedule(db, alpha, [], reports=()))
    email = delivery.build_report_email(app, db, schedule, tenant, [], attach=False, period=this_month()).email
    review = _text(client.get(f"/tenants/{alpha}/report"))
    copies = {
        "review": review,
        "home": _text(client.get("/")),
        "email": unescape(email.html),
        "plain email": email.text,
    }
    for name, copy in copies.items():
        at = copy.index("What needs a decision")
        for d in lead:
            assert (at := copy.index(d.title, at)) and d.request in copy[at:], name
    # Each point links to its evidence, which links back to it.
    for n, d in enumerate(lead, 1):
        assert f'href="#{d.anchor}"' in review and f'id="{d.anchor}"' in review
        assert f'href="#decision-{n}"' in review and f'id="decision-{n}"' in review
        assert f"/tenants/{alpha}/report#{d.anchor}" in copies["home"] and f"/report#{d.anchor}" in copies["email"]
    # What to decide comes before the figures and the detail, and staff's controls aren't in a client's copy.
    assert review.index('id="decide"') < review.index('id="summary"') < review.index('id="appendix"')
    assert "Staff only" not in review and "Review and annotate" not in review


def test_what_waits_on_the_client_leads_and_the_rest_follows(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    top = monthly_review.build(db, store.get_tenant(db, alpha)).failing[0]
    _act(db, alpha, "Move old projects", "planned")
    _act(db, alpha, "Give finance security keys", "in_progress", rule_key=top.key)
    make_user(db, "admin")
    login(client, "admin")
    # Nothing waits on them: the MSP's next steps lead, and it says so.
    page = _text(client.get(f"/tenants/{alpha}/report"))
    decide = page[page.index('id="decide"') : page.index('id="summary"')]
    assert "<h2>What we recommend next</h2>" in decide and "Nothing is waiting on a decision from you." in decide
    assert "Move old projects" in decide and f'href="#check-{top.key}"' in decide
    assert 'id="next"' not in page

    _act(db, alpha, "Replace two laptops", "waiting", "Dell quoted for the pair.")
    page = _text(client.get(f"/tenants/{alpha}/report"))
    decide = page[page.index('id="decide"') : page.index('id="summary"')]
    assert "<h2>What needs a decision</h2>" in decide and "Replace two laptops" in decide
    assert "Move old projects" not in decide and page.index('id="next"') < page.index("Move old projects")


def test_a_client_is_asked_for_nothing_until_the_month_is_approved(app, client, db, two_tenants):
    """Where months wait for approval, nobody at the MSP has looked at what the checks found: the client reads what
    needs attention, with its evidence, and is asked to decide only once the month is approved."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    _plan(db, [alpha])
    schedule = _row(db, "email_schedules", _schedule(db, alpha, [], reports=()))
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    report = monthly_review.build(db, tenant)
    top = summary.decisions(report).lead[0]
    found = next(r for r in report.failing if r.key == top.check).summary.rstrip(".")

    def copies():
        email = delivery.build_report_email(app, db, schedule, tenant, [], attach=False, period=this_month()).email
        yield "home", _text(client.get("/"))
        yield "review", _text(client.get(f"/tenants/{alpha}/report"))
        yield "email", unescape(email.html)
        yield "plain email", email.text

    for name, copy in copies():
        assert "What needs attention" in copy and found in copy, name
        assert "needs a decision" not in copy and "What we need from you" not in copy, name
        assert top.request not in copy and "the decision</a>" not in copy, name
        assert name == "plain email" or f"/report#{top.anchor}" in copy or f'href="#{top.anchor}"' in copy, name

    month_end.update_review(db, alpha, this_month(), "admin", state="approved")
    for name, copy in copies():
        assert "What needs a decision" in copy and top.title in copy and top.request in copy, name


def test_left_out_recommendations_are_left_out_of_every_copy(app, client, db, two_tenants):
    """Leaving out the recommendations takes them off the client's home page and out of the email as well, and a
    decision never leads to a check the client's copy doesn't have."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    top = monthly_review.build(db, tenant).failing[0]
    _act(db, alpha, "Replace two laptops", "waiting", rule_key=top.key)
    month_end.leave_out(db, alpha, this_month(), f"check:{top.key}", "admin")
    month_end.update_review(db, alpha, this_month(), "admin", state="approved")
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    page = _text(client.get(f"/tenants/{alpha}/report"))
    assert "Replace two laptops" in page and f"check-{top.key}" not in page and top.summary not in page

    month_end.leave_out(db, alpha, this_month(), "part:next", "admin")
    month_end.update_review(db, alpha, this_month(), "admin", state="approved")
    schedule = _row(db, "email_schedules", _schedule(db, alpha, [], reports=()))
    email = delivery.build_report_email(app, db, schedule, tenant, [], attach=False, period=this_month()).email
    for copy in (_text(client.get(f"/tenants/{alpha}/report")), _text(client.get("/")), email.html, email.text):
        assert "Replace two laptops" not in copy and "What needs a decision" not in copy


def test_a_decision_says_when_its_evidence_was_collected_or_nothing(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = monthly_review.build(db, store.get_tenant(db, alpha))
    top = report.failing[0]
    ends = {r["finished_at"] for r in db.execute("SELECT finished_at FROM runs WHERE tenant_id = ?", (alpha,))}
    assert report.checked_on(top) in ends
    top.unconfirmed = True  # left open because it couldn't be checked again: no date that looks fresh
    assert report.checked_on(top) is None and summary.decisions(report).lead[0].checked is None


def test_a_quiet_month_says_so_and_an_unread_one_claims_nothing(db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    report = monthly_review.build(db, store.get_tenant(db, alpha))
    calm = monthly_review.leave_out(report, {f"check:{r.key}" for r in report.failing})
    assert "couldn't run" in summary.decisions(replace(calm, withheld=None)).intro
    calm = monthly_review.leave_out(calm, {f"check:{r.key}" for r in calm.unavailable})
    assert not summary.decisions(calm).lead and not summary.decisions(calm).intro  # it isn't nothing: it's left out
    assert summary.decisions(replace(calm, withheld=None)).intro == "Nothing this month."
    unread = summary.decisions(monthly_review.build(db, store.get_tenant(db, beta)))
    assert not unread.lead and not unread.intro


def test_the_words_a_client_reads_are_ordinary_ones():
    rules = {r.key for r in RULES}
    assert set(asks.ASKS) <= rules
    jargon = re.compile(
        r"Conditional Access|tenant|Entra|DMARC|SPF|DKIM|SMTP|OAuth|consent|policy|remediat|Intune|BitLocker", re.I
    )
    for key, ask in asks.ASKS.items():
        words = f"{ask.title}. {ask.matters} {ask.request}"
        assert not jargon.search(words), key
        assert ask.matters.endswith(".") and ask.request.endswith(".") and not ask.title.endswith("."), key
        assert len(ask.title) <= 70 and len(ask.matters) <= 130 and len(ask.request) <= 130, key
