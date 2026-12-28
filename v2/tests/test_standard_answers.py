"""Standard answers: written once for the clients somebody chose, never over a client's own, never out of date."""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import lifecycle, roles, store, tenant_groups
from officesentry.reports import evidence, evidence_answers, precomputed, schemes, standard_answers
from officesentry.reports.evidence_base import NOT_KNOWN, YES, Answer, Override, Seen
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_specific import _as, role_user

PAGE = "/admin/standard-answers"
WORDS = "Backed up daily by Datto, kept for a year."


def _write(db, key="backups", chosen=(), shown=None, new=False, note=WORDS, answer=YES, by="ann"):
    shown = [r["id"] for r in db.execute("SELECT id FROM tenants")] if shown is None else shown
    seen = standard_answers.page_version(db, key)
    standard_answers.save(db, key, answer, note, chosen, shown, new, by, seen)


def _age(db, days: int, table="standard_answers", column="written_at"):
    at = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(f"UPDATE {table} SET {column} = ?", (at,))


def _answer(db, tenant_id: int, key="backups", **kw):
    return schemes.context(db, store.get_tenant(db, tenant_id), **kw).answers[key]


def _text(resp) -> str:
    return re.sub(r"\s+", " ", html.unescape(resp.get_data(as_text=True)))


def _lead(client, db, name="lead"):
    uid = make_user(db, name)
    login(client, name)
    return uid


def _form(db, key="backups", **more):
    tenants = [str(r["id"]) for r in db.execute("SELECT id FROM tenants")]
    return {"answer": "Yes", "note": WORDS, "shown": tenants, "seen": standard_answers.page_version(db, key), **more}


def test_a_new_clients_form_opens_with_our_backup_answer(client, db, two_tenants):
    """What prompt 14 calls done."""
    alpha, _ = two_tenants
    _lead(client, db)
    resp = client.post(f"{PAGE}/backups", data=_form(db, tenants=[str(alpha)], new_clients="1"))
    assert resp.status_code == 302
    new = store.create_tenant(db, "Newcomer", "newcomer.onmicrosoft.com", 1)
    page = _text(client.get(f"/tenants/{new}/evidence/insurance"))
    assert WORDS in page and "Standard answer, written by lead on" in page
    row = next(r for r in evidence.build(db, store.get_tenant(db, new)).controls if r.control.key == "backups")
    assert row.status == evidence.IN_PLACE


def test_only_the_clients_somebody_chose(db, two_tenants):
    alpha, bravo = two_tenants
    _write(db, chosen=[alpha])
    assert _answer(db, alpha).text == WORDS and _answer(db, alpha).override.standard
    b = _answer(db, bravo)
    assert b.override is None and b.needs_input and WORDS not in b.text
    # Nor a client added later, until somebody says so.
    later = store.create_tenant(db, "Later", "later.onmicrosoft.com", 1)
    assert _answer(db, later).needs_input
    # A client left out while "later" was ticked stays out.
    _write(db, chosen=[alpha], new=True)
    assert _answer(db, bravo).needs_input and _answer(db, later).needs_input
    after = store.create_tenant(db, "After", "after.onmicrosoft.com", 1)
    assert _answer(db, after).text == WORDS
    # One the page didn't show was added since, so it isn't taken as left out.
    _write(db, chosen=[alpha], shown=[alpha, bravo, later], new=True)
    assert _answer(db, after).text == WORDS
    assert standard_answers.clients(db, "backups") == {alpha, after}


def test_an_answer_for_one_client_wins_and_never_travels(client, db, two_tenants):
    alpha, bravo = two_tenants
    evidence_answers.set_override(db, alpha, "backups", "No", "Alpha has none.", NOT_KNOWN, "bob")
    before = [tuple(r) for r in db.execute("SELECT * FROM evidence_answer_overrides")]
    _write(db, chosen=[alpha, bravo])
    assert _answer(db, alpha).text == "Alpha has none." and not _answer(db, alpha).override.standard
    assert _answer(db, bravo).text == WORDS
    assert [tuple(r) for r in db.execute("SELECT * FROM evidence_answer_overrides")] == before
    _lead(client, db)
    assert "Alpha has none." not in client.get(f"{PAGE}/backups").get_data(as_text=True)
    # Taking the client's own away goes back to the standard one.
    url = f"/tenants/{alpha}/evidence/answers/backups"
    resp = client.post(url, data={"action": "clear", "seen": _answer(db, alpha).own_version}, follow_redirects=True)
    assert "Back to your standard answer." in _text(resp)
    # Changing it for one client leaves the other and the standard one as they were.
    client.post(url, data={"answer": "Yes", "note": "Alpha uses Veeam.", "seen": "none"})
    assert _answer(db, alpha).text == "Alpha uses Veeam." and _answer(db, bravo).text == WORDS


def test_naming_a_client_is_pointed_out(client, db, two_tenants):
    """Everybody it's used for reads the words. It's still saved: the MSP can be one of its own clients."""
    alpha, bravo = two_tenants
    db.execute("UPDATE tenants SET name = 'Harbour (Dental) Ltd' WHERE id = ?", (bravo,))
    _lead(client, db)
    for note, named in ((WORDS, False), ("As we do for harbour (dental), daily.", True), ("Harbour (Dental)s", False)):
        client.post(f"{PAGE}/backups", data=_form(db, note=note, tenants=[str(alpha)]))
        assert ("The words name Harbour (Dental) Ltd." in _text(client.get(PAGE))) is named, note
        assert _answer(db, alpha).text == note


def test_nobody_replaces_an_answer_they_didnt_see(client, db, two_tenants):
    alpha, _ = two_tenants
    _lead(client, db)
    url = f"/tenants/{alpha}/evidence/answers/backups"
    page = client.get(f"/tenants/{alpha}/evidence/insurance").get_data(as_text=True)
    assert 'name="seen" value="none"' in page
    evidence_answers.set_override(db, alpha, "backups", "No", "Bob's.", NOT_KNOWN, "bob")
    for form in ({"answer": "Yes", "note": "Mine"}, {"action": "clear"}, {"action": "confirm"}):
        resp = client.post(url, data={**form, "seen": "none"}, follow_redirects=True)
        assert "Somebody saved a different answer" in _text(resp), form
        assert _answer(db, alpha).text == "Bob's." and _answer(db, alpha).override.set_by == "bob"
    client.post(url, data={"answer": "Yes", "note": "Mine", "seen": _answer(db, alpha).own_version})
    assert _answer(db, alpha).text == "Mine"

    form = _form(db)
    _write(db, note="Ann's words", chosen=[alpha])
    assert "Somebody changed this answer" in _text(client.post(f"{PAGE}/backups", data=form, follow_redirects=True))
    assert _answer(db, alpha).text == "Mine" and standard_answers.every(db)["backups"].note == "Ann's words"


def test_over_a_year_old_waits_for_somebody_to_confirm(client, db, two_tenants):
    alpha, bravo = two_tenants
    _write(db, chosen=[alpha, bravo])
    _age(db, 364)
    assert _answer(db, alpha).text == WORDS
    _age(db, 366)
    a = _answer(db, alpha)
    assert a.needs_input and WORDS not in a.text and a.standard_waits == "old"
    _lead(client, db)
    url = f"/tenants/{alpha}/evidence/insurance"
    page = _text(client.get(url))
    assert "Your standard answer needs confirming first." in page and "1 answer nobody has checked" in page
    for ext in ("txt", "csv"):
        assert WORDS not in client.get(f"{url}.{ext}").get_data(as_text=True)
    assert "Confirm it" in _text(client.get(PAGE))

    confirm = f"{PAGE}/backups/confirm"
    stale = client.post(confirm, data={"seen": "something else"}, follow_redirects=True)
    assert "Read it again" in _text(stale) and _answer(db, alpha).needs_input
    data = {"seen": a.standard.version, "tenant": str(alpha), "scheme": "insurance"}
    resp = client.post(confirm, data=data)
    assert resp.headers["Location"].endswith(f"{url}#answer-backups")
    for tenant in (alpha, bravo):
        o = _answer(db, tenant).override
        assert (o.set_by, o.confirmed_by, o.old) == ("ann", "lead", False)
    page = _text(client.get(url))
    assert "written by ann on" in page and "confirmed by lead on" in page
    copy = client.get(f"{url}.txt").get_data(as_text=True)  # what a client is sent says it, not who
    assert "written by your IT provider on" in copy and ", confirmed on " in copy and "by lead" not in copy


def test_saving_only_its_clients_doesnt_make_it_newer(db, two_tenants):
    alpha, bravo = two_tenants
    _write(db, chosen=[alpha])
    _age(db, 400)
    _write(db, chosen=[alpha, bravo], by="bob")
    s = standard_answers.every(db)["backups"]
    assert s.old and s.written_by == "ann"
    standard_answers.confirm(db, "backups", "bob", s.version)
    _write(db, chosen=[alpha], note="New words", by="cat")
    s = standard_answers.every(db)["backups"]
    assert (s.written_by, s.confirmed_by, s.old) == ("cat", "", False)


def test_a_clients_own_old_answer_stays_and_asks(client, db, two_tenants):
    alpha, _ = two_tenants
    evidence_answers.set_override(db, alpha, "backups", YES, "Own words", NOT_KNOWN, "bob")
    _age(db, 400, "evidence_answer_overrides", "set_at")
    a = _answer(db, alpha)
    assert a.text == "Own words" and a.override.old
    _lead(client, db)
    url = f"/tenants/{alpha}/evidence/insurance"
    assert "Nobody has checked this for over a year." in _text(client.get(url))
    old = "Over a year old, so check it's still right before anyone signs."
    for ext in ("txt", "csv"):
        assert old in client.get(f"{url}.{ext}").get_data(as_text=True)
    data = {"action": "confirm", "seen": a.own_version}
    client.post(f"/tenants/{alpha}/evidence/answers/backups", data=data)
    o = _answer(db, alpha).override
    assert (o.set_by, o.confirmed_by, o.old) == ("bob", "lead", False)
    assert old not in client.get(f"{url}.txt").get_data(as_text=True)


@pytest.mark.parametrize(
    ("seen", "left_out", "used"),
    [(None, False, True), (Seen("Fine."), False, True), (Seen("Off.", worry=True), False, False), (None, True, False)],
)
def test_what_microsoft_shows_comes_first(seen, left_out, used):
    topic = evidence_answers.STANDARD["anti_malware"]
    now = "2026-01-01T00:00:00Z"
    s = standard_answers.Standard("anti_malware", YES, "All of them.", False, "ann", now, "", "", False, True)
    a = Answer("anti_malware", "", NOT_KNOWN, "", topic=topic, seen=seen, left_out=left_out)
    evidence_answers.apply_answers([a], {}, {"anti_malware": s})
    assert bool(a.override) is used
    assert a.standard_waits == ("data" if seen and seen.worry else "")
    judged = Answer("anti_malware", "", "Partly", "Off on 2.", topic=topic)  # the data answers it
    evidence_answers.apply_answers([judged], {}, {"anti_malware": s})
    assert judged.override is None and judged.answer == "Partly"


def test_only_for_questions_the_data_may_not_answer(client, db, two_tenants):
    assert "backups" in evidence_answers.STANDARD and "mfa_remote" not in evidence_answers.STANDARD
    _lead(client, db)
    assert client.get(f"{PAGE}/mfa_remote").status_code == 404
    assert client.get(f"{PAGE}?topic=mfa_remote").status_code == 404
    for topic in evidence_answers.STANDARD:
        assert client.get(f"{PAGE}/{topic}").status_code == 200
    assert client.post(f"{PAGE}/backups", data=_form(db, answer="Not known")).status_code == 400
    kept = _text(client.post(f"{PAGE}/backups", data=_form(db, note=" ", new_clients="1")))
    assert "Write the text to put on the form." in kept and not standard_answers.every(db)


def test_who_may_write_them(client, db, two_tenants):
    """They reach every client's forms and the page names every client."""
    alpha, bravo = two_tenants
    _write(db, chosen=[alpha])
    _age(db, 400)
    version = standard_answers.every(db)["backups"].version
    make_user(db, "some", role="analyst", tenants=[alpha])
    make_user(db, "guest", role="client", tenants=[alpha])
    group = tenant_groups.create(db, {"name": "All", "category": "", "description": ""}, "t")
    tenant_groups.set_members(db, group, [alpha, bravo])
    taken = make_user(db, "taken")
    db.execute("UPDATE users SET role = 'analyst', all_tenants = 1 WHERE id = ?", (taken,))
    user = db.execute("SELECT * FROM users WHERE id = ?", (taken,)).fetchone()
    roles.set_overrides(db, "t", user, [roles.Override("findings.manage", bravo, False)])
    for name in ("some", "guest", "taken"):
        login(client, name)
        assert client.get(PAGE).status_code == client.get(f"{PAGE}/backups").status_code == 403, name
        for path, data in (("", _form(db)), ("/confirm", {"seen": version}), ("/delete", {})):
            assert client.post(f"{PAGE}/backups{path}", data=data).status_code == 403, (name, path)
        page = _text(client.get(f"/tenants/{alpha}/evidence/insurance"))
        assert PAGE not in page and WORDS not in page
        assert ("Ask whoever looks after your standard answers" in page) is (name != "guest")
        client.post("/logout")
    assert standard_answers.every(db)["backups"].old


def test_deleting_one_and_deleting_a_client(client, db, two_tenants):
    alpha, bravo = two_tenants
    _write(db, chosen=[alpha, bravo])
    lifecycle.delete_tenant(db, store.get_tenant(db, bravo), "jack")
    assert standard_answers.clients(db, "backups") == {alpha}
    _lead(client, db)
    client.post(f"{PAGE}/backups/delete")
    assert _answer(db, alpha).needs_input
    assert not db.execute("SELECT COUNT(*) FROM standard_answer_clients").fetchone()[0]


def test_the_log_names_the_question_and_client_but_never_the_words(client, db, two_tenants):
    alpha, _ = two_tenants
    _lead(client, db)
    client.post(f"{PAGE}/backups", data=_form(db, tenants=[str(alpha)], new_clients="1"))
    logged = [tuple(r) for r in db.execute("SELECT action, tenant_id, detail FROM audit_log WHERE action LIKE 'st%'")]
    assert logged == [
        ("standard_answer_written", None, "backups: Yes"),
        ("standard_answer_new_clients", None, "backups: on"),
        ("standard_answer_used", alpha, "backups"),
    ]
    page = _text(client.get("/admin/activity"))
    assert "Do you back up Microsoft 365 data" in page and "Datto" not in page


def test_the_stored_evidence_row_follows_them(db, two_tenants):
    alpha, _ = two_tenants
    tenant = store.get_tenant(db, alpha)
    now = datetime.now(UTC)
    facts = [precomputed._saved_answers(db, alpha, now)]
    _write(db, chosen=[alpha])
    facts.append(precomputed._saved_answers(db, alpha, now))
    facts.append(precomputed._saved_answers(db, alpha, now + timedelta(days=366)))  # it runs out by itself
    _write(db)
    facts.append(precomputed._saved_answers(db, alpha, now))
    assert facts[0] != facts[1] != facts[2] and facts[3] == facts[0], tenant["name"]


def test_an_earlier_day_is_compared_with_todays_answers(db, two_tenants):
    """An answer that has run out since isn't a control that got worse."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _write(db, chosen=[alpha])
    _age(db, 380)
    then = datetime.now(UTC) - timedelta(days=30)
    assert _answer(db, alpha, now=then, as_of=then).needs_input


def test_who_said_it():
    o = Override(YES, "", "ann", "d1", NOT_KNOWN, "bob", "d2")
    assert o.who("Set", str, named=True) == "Set by ann on d1, confirmed by bob on d2"
    assert o.who("Set", str) == "Set by your IT provider on d1, confirmed on d2"
    assert Override(YES, "", "ann", "d1", "", standard=True).cell(str) == "Your IT provider, d1 (standard answer)"


@pytest.mark.parametrize("at", [None, "", "not-a-date", "2020-01-01T00:00:00Z"])
def test_no_readable_date_needs_confirming(at):
    assert standard_answers.is_old(at)


def test_one_clients_answers_are_written_and_put_back_on_its_own_page(client, db, two_tenants):
    alpha, bravo = two_tenants
    _lead(client, db)
    _write(db, chosen=[alpha, bravo])
    url, write = f"/tenants/{alpha}/answers", f"/tenants/{alpha}/evidence/answers/backups"
    page = client.get(url)
    assert 'id="answers-standard"' in page.text and f'action="{write}"' in page.text, "the form's address moved"
    seen = re.search(rf'action="{write}".*?name="seen" value="([^"]*)"', page.text, re.S)[1]
    own = {"answer": "Yes", "note": "Backed up by Veeam.", "seen": seen, "from": "answers"}
    assert client.post(write, data=own).location.split("#")[0] == url
    assert _answer(db, alpha).text == "Backed up by Veeam." and _answer(db, bravo).text == WORDS
    page = client.get(url)
    assert "has 1 answer of its own" in page.text and 'id="answers-own"' in page.text
    assert "Alpha Ltd" in _text(client.get(PAGE)).split("Clients with their own answers")[1].split("Changing the")[0]
    seen = re.search(rf'action="{write}".*?name="seen" value="([^"]*)"', page.text, re.S)[1]
    client.post(write, data={"action": "clear", "seen": seen, "from": "answers"})
    assert _answer(db, alpha).text == WORDS


def test_one_client_stops_using_a_standard_answer(client, db, two_tenants):
    alpha, bravo = two_tenants
    _lead(client, db)
    _write(db, chosen=[alpha, bravo])
    url = f"/tenants/{alpha}/answers/backups/standard"
    client.post(url, data={"use": "0"})
    assert _answer(db, alpha).needs_input and _answer(db, bravo).text == WORDS
    client.post(url, data={"use": "1"})
    assert _answer(db, alpha).text == WORDS
    assert client.post(url, data={"use": "maybe"}).status_code == 404
    assert client.post(f"/tenants/{alpha}/answers/nothing/standard", data={"use": "1"}).status_code == 404


def test_only_who_writes_standard_answers_puts_one_on_another_clients_forms(client, db, two_tenants):
    alpha, bravo = two_tenants
    _lead(client, db)
    _write(db, chosen=[bravo])
    role_user(db, "one", {"findings.manage", "reports.security"}, [alpha])
    one = _as(client, "one")
    url = f"/tenants/{alpha}/answers"
    page = one.get(url)
    assert page.status_code == 200 and "Use your standard answer" not in page.text and WORDS not in page.text
    assert one.post(f"{url}/backups/standard", data={"use": "1"}).status_code == 403
    assert _answer(db, alpha).needs_input
