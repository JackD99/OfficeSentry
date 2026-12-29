"""What a client is asked, once their other reports hold some of the answer (``reports/known.py``): nothing, or only
the rest. And the emergency account an engineer confirms (``emergency.py``) before the client stops being asked."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from html import unescape
from types import SimpleNamespace

import pytest

from officesentry import client_portal, delivery, emergency, events, month_end, roles, store
from officesentry.checks import Finding
from officesentry.reports import known, monthly_review, precomputed, summary
from officesentry.reports.asks import ASKS
from tests import adminactivitydata as ad
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.stored import unpack
from tests.test_email import _row, _schedule
from tests.test_month_end import _plan, this_month
from tests.test_roles import role_user, store_user

GLASS = "bg@x.com"  # the seed's emergency account: "u4", Breakglass
KEY = "check:admins_ca_mfa"
ASKED = ASKS["admins_ca_mfa"]


@pytest.fixture
def alpha(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    unpack(db)
    _second_step(db, True)
    return alpha


def _second_step(db, has: bool) -> None:
    db.execute(
        "UPDATE objects SET data = json_set(data, '$.isMfaCapable', json(?), '$.methodsRegistered', json(?))"
        " WHERE kind = 'mfa_registration' AND object_id = 'u4'",
        (json.dumps(has), json.dumps(["fido2SecurityKey"] if has else [])),
    )


def _build(db, tenant_id):
    return monthly_review.build(db, store.get_tenant(db, tenant_id))


def _text(resp) -> str:
    assert resp.status_code == 200
    return unescape(resp.get_data(as_text=True))


def _confirm(client, tenant_id, op="confirm", account="u4"):
    url = f"/reporting/{this_month()}/{tenant_id}/emergency-account"
    return client.post(url, data={"op": op, "account": account})


def _titles(report, **kw) -> list[str]:
    return [d.title for d in summary.decisions(report, **kw).lead]


def _alone(report, key: str):
    """The review with one failing check, so that it leads."""
    return monthly_review.leave_out(report, {f"check:{r.key}" for r in report.failing if r.key != key})


# -- The emergency account -----------------------------------------------------------------------------------


def test_the_client_is_asked_until_an_engineer_confirms_the_account(client, db, alpha):
    make_user(db, "engineer")
    login(client, "engineer")
    review = f"/reporting/{this_month()}/{alpha}/evidence"
    assert _plan(client, [alpha]).status_code == 302
    page = _text(client.get(review))
    assert "Looks like your client's emergency account" in page and "Has a second sign-in step" in page
    assert ASKED.title in _titles(_build(db, alpha), limit=9)

    assert _confirm(client, alpha).status_code == 302
    report = _build(db, alpha)
    asked = summary.decisions(report, limit=9)
    assert ASKED.title not in [d.title for d in asked.lead]
    assert len(asked.notes) == 1 and "It's your emergency account" in asked.notes[0] and GLASS not in asked.notes[0]
    # The finding stays open and is counted as before, but it isn't what the summary calls most urgent.
    assert "admins_ca_mfa" in [r.key for r in report.failing]
    assert "not covered by MFA" not in summary.monthly(report).verdict.detail
    logged = db.execute("SELECT * FROM audit_log WHERE action = 'emergency_account_confirmed'").fetchall()
    assert [(r["username"], r["tenant_id"], r["detail"]) for r in logged] == [("engineer", alpha, f"{GLASS} (u4)")]
    page = _text(client.get(review))
    assert "Confirmed by engineer" in page and "Take back" in page

    assert _confirm(client, alpha, "undo").status_code == 302
    assert not emergency.confirmed(db, alpha)
    assert ASKED.title in _titles(_build(db, alpha), limit=9)


def test_every_copy_says_why_nothing_is_asked_and_never_names_the_account(app, client, db, alpha):
    emergency.confirm(db, alpha, "u4", "engineer")
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    schedule = _row(db, "email_schedules", _schedule(db, alpha, [], reports=()))
    email = delivery.build_report_email(app, db, schedule, store.get_tenant(db, alpha), [], attach=False).email
    review = _text(client.get(f"/tenants/{alpha}/report"))
    top = review[review.index('id="decide"') : review.index('id="appendix"')]
    for name, copy in {
        "review": top,
        "home": _text(client.get("/")),
        "email": unescape(email.html),
        "plain email": email.text,
    }.items():
        assert "One administrator is left out of the second sign-in step on purpose." in copy, name
        assert ASKED.title not in copy and GLASS not in copy and "engineer" not in copy, name


def test_a_password_alone_never_settles_it(db, alpha):
    _second_step(db, False)
    emergency.confirm(db, alpha, "u4", "engineer")
    found = summary.decisions(_build(db, alpha), limit=9)
    assert ASKED.title in [d.title for d in found.lead] and not found.notes


def test_the_engineer_is_told_when_confirming_does_not_stop_the_question(client, db, alpha):
    make_user(db, "engineer")
    login(client, "engineer")
    assert _plan(client, [alpha]).status_code == 302
    page = lambda resp=None: _text(resp or client.get(f"/reporting/{this_month()}/{alpha}/evidence"))  # noqa: E731
    done, still = "The client isn't asked about this account any more.", "The client is still asked about this account"

    def confirmed() -> str:
        _confirm(client, alpha, "undo")
        page()  # what taking it back said
        assert _confirm(client, alpha).status_code == 302
        said = page()
        assert (ASKED.title in _titles(_build(db, alpha), limit=9)) == (still in said) != (done in said)
        return said

    confirmed()
    _second_step(db, False)
    assert confirmed().count("because a password alone gets into it") == 2  # on the page, and in what it says is done
    _second_step(db, True)
    shows = client_portal.SUGGESTED
    client_portal.save(db, client_portal.Choice(shows.pages, shows.reports - {"admins"}), "admin", tenant_id=alpha)
    assert confirmed().count("because its portal doesn't include Admins and roles") == 2


def test_an_account_that_stops_looking_like_one_is_asked_about_again(db, alpha):
    emergency.confirm(db, alpha, "u4", "engineer")
    assert ASKED.title not in _titles(_build(db, alpha), limit=9)
    db.execute("DELETE FROM objects WHERE kind = 'role_assignment'")  # no longer a Global Administrator
    snap = _build(db, alpha).known.snap
    assert not emergency.settled(db, snap, [Finding("high", GLASS, "", "u4")])


def test_only_the_admins_besides_it_are_asked_about(db, alpha):
    emergency.confirm(db, alpha, "u4", "engineer")
    report = _build(db, alpha)
    [failing] = [r for r in report.failing if r.key == "admins_ca_mfa"]
    more = replace(failing, findings=[*failing.findings, Finding("high", "ann@x.com", "", "u1")], key="admins_ca_mfa")
    answer = known.uncovered_admins(report.known, more)
    assert answer.found == "1 admin not covered by MFA, besides your emergency account."
    assert answer.request == "Let us know you're happy for us to cover this one." and answer.yes_no


def test_who_may_confirm_and_what(client, db, alpha, two_tenants):
    _, bravo = two_tenants
    make_user(db, "admin")
    role_user(db, "viewer", "auditor", tenants=[alpha])
    make_user(db, "client", role="client", tenants=[alpha])
    blind = role_user(db, "blind", "second_line", tenants=[alpha])
    roles.set_overrides(db, "admin", store_user(db, blind), [roles.Override("reports.identity", alpha, False)])
    for who in ("viewer", "client", "blind"):
        login(client, who)
        assert _confirm(client, alpha).status_code in (403, 404), who
        assert not emergency.confirmed(db, alpha), who
        client.post("/logout")
    login(client, "admin")
    # Only an account that looks like one now, at the client named.
    assert _confirm(client, alpha, account="u1").status_code == 404
    assert _confirm(client, bravo).status_code == 404
    assert _confirm(client, alpha, op="else").status_code == 400
    assert _confirm(client, alpha, "undo").status_code == 404
    assert _confirm(client, alpha).status_code == 302
    assert _confirm(client, bravo, "undo").status_code == 404
    assert list(emergency.confirmed(db, alpha)) == ["u4"]


def test_the_month_end_queue_follows_a_confirmation(db, alpha):
    tenant = store.get_tenant(db, alpha)
    before = precomputed.Rows(db, "review", [tenant], datetime.now(UTC)).fingerprint(tenant)
    emergency.confirm(db, alpha, "u4", "engineer")
    assert precomputed.Rows(db, "review", [tenant], datetime.now(UTC)).fingerprint(tenant) != before


def test_a_month_that_waits_says_only_what_was_found(db, alpha, full_client_portal):
    waiting = summary.decisions(_build(db, alpha), limit=9, waiting=True)
    assert waiting.lead and not any(d.request or d.marked for d in waiting.lead)
    assert not any("7 June" in d.found for d in waiting.lead)


def test_a_check_left_out_of_the_month_takes_its_note_with_it(db, alpha):
    emergency.confirm(db, alpha, "u4", "engineer")
    assert not summary.decisions(monthly_review.leave_out(_build(db, alpha), {KEY})).notes


# -- Only what the client's own reports say ------------------------------------------------------------------


def test_a_report_the_client_does_not_get_answers_nothing(db, alpha, full_client_portal):
    key = "risky_app_permissions"
    [d] = summary.decisions(_alone(_build(db, alpha), key)).lead
    assert d.title == "Remove an app that can still read your mail"
    assert d.found.startswith("Mail Sync Pro can read your mail, and hasn't been used since ")
    assert d.request == "Let us know you're happy for us to remove it."
    # A reader who may not open that report, and then a client it isn't picked for: today's words.
    plain = _alone(_build(db, alpha), key)
    for report in (monthly_review.seen_by(plain, lambda k: k != "unused-apps"), None):
        if report is None:
            client_portal.save(db, client_portal.SUGGESTED, "admin")
            report = _alone(_build(db, alpha), key)
        [d] = summary.decisions(report).lead
        assert (d.title, d.request) == (ASKS[key].title, ASKS[key].request)
        assert "Mail Sync" not in d.found and "used" not in d.found


# -- Apps, devices and full control --------------------------------------------------------------------------

NOW = datetime(2026, 12, 24, 9, tzinfo=UTC)


class Snap:
    """The rows an answer reads, by kind."""

    tenant = {"id": 1}
    own_app_ids = frozenset()
    conn = None
    as_of = None

    def __init__(self, **rows):
        self.rows, self.memo = rows, {}

    def objects(self, _section, kind):
        return self.rows.get(kind)

    def read_at(self, _section, now):
        return now


def _known(snap) -> known.Known:
    return known.Known(snap, NOW, lambda key: True)


def _result(key, summary_, *found):
    return SimpleNamespace(
        key=key, summary=summary_, unconfirmed=False, findings=[Finding("high", name, "", i) for i, name in found]
    )


def _iso(days: float) -> str:
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _apps(*apps, available=True):
    """The answer for these apps: name, days since it was last used (None: no date), permission."""
    rows = {"app_sign_in_status": [{"available": available}], "app_activity": [], "app_permission": []}
    rows["service_principal"] = []
    for n, (name, days, permission) in enumerate(apps):
        rows["service_principal"].append({"_id": f"s{n}", "appId": f"a{n}", "displayName": name, "type": "Application"})
        rows["app_permission"].append({"clientId": f"s{n}", "permission": permission})
        if days is not None:
            rows["app_activity"].append({"_id": f"a{n}", "last": _iso(days)})
    result = _result("risky_app_permissions", "Apps", *((f"s{n}", a[0]) for n, a in enumerate(apps)))
    return known.risky_apps(_known(Snap(**rows)), result)


def test_apps_are_named_with_when_each_was_last_used():
    one = _apps(("Mail Sync Pro", 200, "Mail.Read"))
    assert one.found == "Mail Sync Pro can read your mail, and hasn't been used since 7 June." and one.yes_no
    used = _apps(("Mail Sync Pro", 2, "Files.ReadWrite.All"))
    assert used.found == "Mail Sync Pro can read and change your files, and was last used on 22 December."
    assert used.request == "Tell us whether it should keep this access." and not used.yes_no
    mix = _apps(("Mail Sync Pro", 200, "Mail.Read"), ("Zoom", 2, "Mail.Send"))
    assert "Mail Sync Pro (last used 7 June) and Zoom (last used 22 December)" in mix.found and not mix.yes_no
    both = _apps(("Mail Sync Pro", 200, "Mail.Read"), ("Old scanner", 400, "Mail.Send"))
    assert both.title == "Remove 2 apps that haven't been used for 90 days" and both.yes_no
    assert "Old scanner (last used 19 November 2025)" in both.found


@pytest.mark.parametrize(
    "apps",
    [
        [("Mail Sync Pro", None, "Mail.Read")],  # no date isn't "never used"
        [("Mail Sync Pro", 200, "Mail.Read"), ("Zoom", None, "Mail.Send")],
        [("Call 0800 123: https://evil.example", 200, "Mail.Read")],  # the app's maker chose its name
        [("www.evil.example", 200, "Mail.Read")],
        [("sign-in-help.example", 200, "Mail.Read")],
        [("Mail Helper. Call us", 200, "Mail.Read")],
        [("Support 0800 123 4567", 200, "Mail.Read")],
        [("x" * 61, 200, "Mail.Read")],
        [(f"App {n}", 200, "Mail.Read") for n in range(6)],
    ],
)
def test_apps_keep_the_old_question_when_something_is_missing(apps):
    assert _apps(*apps) is None


def test_apps_keep_the_old_question_when_sign_ins_were_not_read():
    assert _apps(("Mail Sync Pro", 200, "Mail.Read"), available=False) is None


def _devices(*days):
    rows = [{"_id": f"d{n}", "lastSyncDateTime": _iso(d) if d is not None else None} for n, d in enumerate(days)]
    found = _result("device_compliance", "Some not compliant.", *((f"d{n}", f"PC-{n}") for n in range(len(days))))
    return known.failing_devices(_known(Snap(managed_device=rows)), found)


def test_only_devices_that_went_quiet_are_asked_about():
    mix = _devices(1, 45, 60)
    assert mix.found == "Some not compliant. 2 of them haven't checked in for more than 30 days."
    assert mix.request == "Tell us which of those 2 have been replaced or lost."
    assert mix.marked == ("No check-in for more than 30 days", ("PC-1", "PC-2"))
    assert "PC-" not in mix.found + mix.request
    one = _devices(1, 45)
    assert "1 of them hasn't checked in" in one.found and "whether that one has" in one.request
    assert "None of them has" in _devices(40, 50).found and "It hasn't" in _devices(40).found
    assert _devices(1, 30).nothing.startswith("Both devices") and "it is still in use" in _devices(1).nothing
    assert _devices(1, None) is None  # one that never said when it checked in


ADMINS = [("id-ann@x.com", "ann@x.com"), ("id-bob@x.com", "bob@x.com"), ("id-cat@x.com", "cat@x.com")]


def _control(monkeypatch, logged, since=90, gaps=(), said=()):
    day = 86400
    cov = events.Coverage("audits", int(NOW.timestamp()) - since * day, int(NOW.timestamp()) - 3600)
    cov.gaps = [[int(NOW.timestamp()) - a * day, int(NOW.timestamp()) - b * day] for a, b in gaps]
    monkeypatch.setattr(events, "coverage", lambda conn, tid, source: cov)
    monkeypatch.setattr(
        events,
        "audits_between",
        lambda conn, tid, start, end, keep, people: [
            e for e in logged if keep(e["category"], e["activityDisplayName"])
        ],
    )
    monkeypatch.setattr(emergency, "confirmed", lambda conn, tid: dict.fromkeys(said, ("eng", "")))
    monkeypatch.setattr(known.coverage, "break_glass", lambda snap, labels: set(labels))
    return known.full_control(_known(Snap()), _result("global_admin_count", "3 Global Administrators", *ADMINS))


def _change(who, category="UserManagement", target="other", result="success"):
    return ad.event(
        "e", category, "Update user", _iso(3), ad.by_user(who), [ad.target("User", tid=target)], result=result
    )


def test_full_control_asks_about_admins_who_changed_nothing(monkeypatch):
    answer = _control(monkeypatch, [_change("ann@x.com")])
    assert "1 of them made a change in the last 90 days that we can see" in answer.found
    assert answer.request == "Tell us which of the other 2 still need full control."
    assert answer.marked == ("No change seen in the last 90 days", ("bob@x.com", "cat@x.com"))
    assert "@" not in answer.found + answer.request
    glass = _control(monkeypatch, [_change("ann@x.com")], said=["id-cat@x.com"])
    assert "One is your emergency account." in glass.found
    assert glass.request == "Tell us whether the other one still needs full control."


def test_full_control_keeps_the_old_question_without_enough_history(monkeypatch):
    ann = _change("ann@x.com")
    assert _control(monkeypatch, [ann], since=20) is None
    assert _control(monkeypatch, [ann], gaps=[(40, 39)]) is None
    assert _control(monkeypatch, []) is None  # nobody seen: the log says nothing about who needs it
    assert _control(monkeypatch, [_change(who) for _, who in ADMINS]) is None
    # Joining a laptop, their own password and a change that failed aren't work as an administrator.
    for own in (
        _change("bob@x.com", category="Device"),
        _change("bob@x.com", target="id-bob@x.com"),
        _change("bob@x.com", result="failure"),
    ):
        assert "bob@x.com" in _control(monkeypatch, [ann, own]).marked[1]


def test_an_answer_that_fails_leaves_the_old_words(db, alpha, full_client_portal):
    report = _build(db, alpha)

    def broken(_known, _result):
        raise KeyError("changed shape")

    assert report.known.about(report.failing[0], broken) is None


def test_findings_from_an_earlier_read_are_not_answered_from_todays():
    old = SimpleNamespace(key="k", unconfirmed=True)
    assert _known(Snap()).about(old, lambda *_: 1 / 0) is None


def test_the_evidence_says_which_ones_are_meant(db, alpha, full_client_portal):
    report = _alone(_build(db, alpha), "device_compliance")
    asked = summary.decisions(report)
    assert asked.marked == {"check-device_compliance": asked.lead[0].marked}
    assert "LAPTOP" in asked.lead[0].marked[1][0] and "LAPTOP" not in asked.lead[0].found


def test_an_engineer_can_leave_a_shorter_request_out(db, alpha, full_client_portal):
    month_end.leave_out(db, alpha, this_month(), "check:risky_app_permissions", "admin")
    left = monthly_review.leave_out(_build(db, alpha), month_end.hidden(db, alpha, this_month()))
    assert "Remove an app that can still read your mail" not in _titles(left, limit=9)


# -- Every request is in ordinary words ----------------------------------------------------------------------


def test_a_check_that_can_lead_a_review_has_words_for_the_client():
    """What an engineer does first ("Open Routes to admin and look for the reference") isn't a question for a client."""
    for key in ("admin_routes", "directory_sync_running", "admin_phishing_resistant", "ca_device_required"):
        assert key in ASKS
    route = " ".join((ASKS["admin_routes"].title, ASKS["admin_routes"].matters, ASKS["admin_routes"].request))
    assert not re.search(r"\b(group|app|Routes to admin)\b", route)
