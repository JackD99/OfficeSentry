"""The answer at the top of a person's page and a device's (``reports/glance.py``), and one list of what's wrong
(``reports/problems.py``): no problem is lost or said twice, what couldn't be read is never called fine or empty, and
nobody learns from it what they couldn't open."""

import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import client_portal, month_end, store
from officesentry.checks import RULES
from officesentry.reports import data_reports, device_page, glance, group_page, mailbox_page, problems, ticket_text
from officesentry.reports import profile as profiles
from officesentry.reports.profile.base import CLOSED, Attention, Part
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_ticket_text import reader

NOW = datetime(2026, 7, 1, 12, tzinfo=UTC)


@pytest.fixture
def alpha(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return two_tenants[0]


def _person(db, tenant_id, user_id="u1", **kwargs):
    now = kwargs.pop("now", None) or datetime.now(UTC)
    kwargs.setdefault("opens", data_reports.everything)
    return profiles.build(db, store.get_tenant(db, tenant_id), user_id, now, **kwargs)


def _device(db, tenant_id, device_id="md2", **kwargs):
    return device_page.build(db, store.get_tenant(db, tenant_id), device_id, data_reports.everything, **kwargs)


def _finding(rule, detail, severity="medium", fid=1, accepted=None, until=None):
    found = dict(id=fid, rule_key=rule, detail=detail, severity=severity, title=f"Title of {rule}")
    return found | dict(first_seen="2026-06-01T00:00:00Z", accepted_at=accepted, accepted_until=until)


class Page:
    """What ``problems.once`` reads of a page."""

    def __init__(self, attention, findings):
        self.attention, self.findings, self.accepted = attention, findings, []
        self.generated_at, self.tiles = NOW, []


def _once(attention, *findings):
    page = Page(attention, list(findings))
    problems.once(page)
    return page


# -- One list ---------------------------------------------------------------------------------------------------


def test_every_name_in_the_table_is_a_check_and_a_report():
    assert set(problems.SAME) | problems.CLEARER | {k for k, _ in problems.WORDS} <= {r.key for r in RULES}
    says = [s for lines in problems.SAME.values() for s in lines]
    says += [s for line, others in problems.REPEATS for s in (line, *others)]
    assert {s.source[1:] for s in says if s.source.startswith("@")} <= set(data_reports.REPORTS)


def test_no_finding_is_lost_or_on_two_lines(db, alpha):
    merged = 0
    for page in (_person(db, alpha, "u1"), _person(db, alpha, "u2"), _device(db, alpha)):
        flagged, before = len(page.attention), [f["id"] for f in page.findings]
        problems.once(page)
        after = [f["id"] for a in page.attention for f in a.findings] + [f["id"] for f in page.accepted]
        assert sorted(after) == sorted(before) and [f["id"] for f in page.findings] == before
        merged += flagged + len(before) - len(page.attention) - len(page.accepted)
        tile = next(t for t in page.tiles if t.part == "attention")
        assert str(tile.value) == str(len(page.attention))
    assert merged > 0


def test_a_line_and_its_finding_are_one_with_the_worse_severity():
    page = _once([Attention("low", "Not encrypted.", "intune")], _finding("device_encryption", "Not encrypted", "high"))
    (line,) = page.attention
    assert (line.severity, line.text, len(line.findings)) == ("high", "Not encrypted.", 1)


def test_two_rules_on_one_mailbox_stay_apart():
    lines = [Attention("high", f'Inbox rule "{n}" forwards mail to a@b.example.', "mailbox") for n in ("One", "Two")]
    page = _once(lines, _finding("external_forwarding", 'Inbox rule "Two" forwards to a@b.example', "high"))
    assert [(a.text[12:15], len(a.findings)) for a in page.attention] == [("One", 0), ("Two", 1)]
    page = _once(lines, _finding("external_forwarding", 'Inbox rule "Three" forwards to a@b.example', "high"))
    assert len(page.attention) == 3


def test_what_only_a_finding_says_has_its_own_line_worst_first():
    page = _once([Attention("low", "Something small.", "mfa")], _finding("legacy_auth_blocked", "", "critical"))
    first, second = page.attention
    assert first.text == "Doesn't meet the check Title of legacy_auth_blocked" and first.findings
    assert second.text == "Something small."


def test_an_accepted_risk_is_not_a_problem_until_it_runs_out():
    accepted = dict(accepted="2026-06-02T00:00:00Z")
    page = _once([], _finding("device_encryption", "Not encrypted", **accepted))
    assert page.attention == [] and len(page.accepted) == 1
    # A line that says it stays, no worse than it was, and says it was accepted.
    said = [Attention("low", "Not encrypted.", "intune")]
    (line,) = _once(said, _finding("device_encryption", "Not encrypted", "high", **accepted)).attention
    assert line.severity == "low" and line.findings
    page = _once([], _finding("device_encryption", "Not encrypted", until="2026-06-20T00:00:00Z", **accepted))
    assert len(page.attention) == 1 and page.accepted == []


def test_a_reports_line_for_several_rows_is_kept():
    mfa = Attention("high", "No MFA: password only.", "mfa")
    title = data_reports.REPORTS["admins"][0]
    repeat = Attention("high", "No MFA set up.", report=title, href="/x")
    several = Attention("high", "No MFA set up. And 2 more.", report=title, href="/x")
    assert _once([mfa, repeat]).attention == [mfa]
    assert _once([mfa, several]).attention == [mfa, several]
    assert _once([repeat]).attention == [repeat]  # nothing else says it


# -- The answer -------------------------------------------------------------------------------------------------


def _told(profile):
    problems.once(profile)
    return glance.person(profile)


def test_can_they_sign_in(db, alpha):
    assert _told(_person(db, alpha)).lead.startswith("Sign-in is allowed. ")
    db.execute("DELETE FROM findings")
    blocked = _person(db, alpha)
    blocked.user["accountEnabled"] = False
    blocked.attention = []
    out = glance.person(blocked)
    assert out.lead.startswith("Sign-in is blocked. ") and out.tone == "bad"
    # From old data it's what was read then, not what is.
    old = _told(_person(db, alpha, now=datetime.now(UTC) + timedelta(days=9)))
    assert re.match(r"Sign-in was allowed when last read, on \d", old.lead)


def _clean(profile):
    profile.attention, profile.findings, profile.closed, profile.followed = [], [], [], None
    profile.parts = [Part("mfa", "MFA", summary="Protected"), Part("devices", "Devices", summary="None")]
    return profile


def test_nothing_needs_attention_only_when_everything_was_read(db, alpha):
    clean = _clean(_person(db, alpha))
    assert glance.person(clean).lead.endswith(" Nothing needs attention.") and glance.person(clean).tone == "ok"
    for spoil in (
        lambda p: p.parts.append(Part("risk", "Risk", unavailable="Microsoft didn't answer.")),
        lambda p: p.parts.append(Part("risk", "Risk", summary="Not known")),
        lambda p: p.parts.append(Part("timeline", "Timeline", partly=True)),
        lambda p: p.closed.append("Sign-ins"),
        lambda p: setattr(p, "findings", None),
        lambda p: setattr(p, "cut", True),
    ):
        spoil(page := _clean(_person(db, alpha)))
        said = glance.person(page)
        assert "Nothing needs attention" not in said.lead and said.tone != "ok"


def test_a_client_is_never_told_all_is_well_when_a_check_is_left_out(client, db, alpha):
    """In the same words whether or not the check says something here, so the page doesn't give that away."""
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    client_portal.save(db, client_portal.EVERYTHING, "test")
    db.execute("DELETE FROM findings")
    month_end.leave_out(db, alpha, month_end.current_period("UTC"), "check:admin_mfa", "admin")
    out = {"without": {"admin_mfa"}}
    for page, say in (
        (_person(db, alpha, **out), ticket_text.person),
        (_device(db, alpha, "md1", **out), ticket_text.thing),
    ):
        page.attention, page.closed, page.followed = [], [], None
        assert "Nothing needs attention" not in say(db, page)
    for path in ("users/u1", "devices/md1"):
        assert "Nothing needs attention" not in client.get(f"/tenants/{alpha}/{path}").text


@pytest.mark.parametrize("path, page_of", [("mailboxes/u7", mailbox_page), ("groups/s1", group_page)])
def test_nor_on_the_other_pages_about_one_thing(client, db, alpha, monkeypatch, path, page_of):
    make_user(db, "jo", role="client", tenants=[alpha])
    make_user(db, "admin")
    client_portal.save(db, client_portal.EVERYTHING, "test")  # which still keeps one check's report back
    whole = page_of.build

    def quiet(*args, **kwargs):
        page = whole(*args, **kwargs)
        page.attention, page.findings, page.followed = [], [], None
        return page

    monkeypatch.setattr(page_of, "build", quiet)
    for who, all_is_well in (("admin", True), ("jo", False)):
        login(client, who)
        assert ("Nothing needs attention" in client.get(f"/tenants/{alpha}/{path}").text) is all_is_well
        client.post("/logout")


def test_the_count_at_the_top_is_the_length_of_the_list(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    for path in ("users/u1", "devices/md2"):
        page = client.get(f"/tenants/{alpha}/{path}").text
        said = int(re.search(r"(\d+) things? needs? attention", page)[1])
        card = page.split('id="attention"')[1].split("</section>")[0]
        listed = card.split("accepted risk")[0]
        assert said == len(re.findall(r'<span class="sevtext', listed)) > 1, path


def test_failed_sign_ins_that_arent_known_arent_none(db, alpha):
    profile = _person(db, alpha)
    signins = next(p for p in profile.parts if p.key == "signins")
    profile.failed, signins.unavailable = None, "Microsoft didn't answer."
    fact = next(f for f in glance.person(profile).facts if f.label == "Failed sign-ins")
    assert fact.value == "Not checked"


# -- The rest, folded -------------------------------------------------------------------------------------------


def test_what_couldnt_be_read_is_never_nothing_to_show(db, alpha):
    page = _person(db, alpha)
    page.parts = [
        Part("a", "A", summary="None", empty="None."),
        Part("b", "B", unavailable="Microsoft didn't answer."),
        Part("c", "C", unavailable=CLOSED, left_out=True),
        Part("d", "D", summary="Not known"),
        Part("e", "E", summary="None", partly=True),
        Part("f", "F", facts=[("Size", "1 GB")]),
    ]
    shown, empty = glance.folded(page)
    assert [p.key for p in empty] == ["a"] and [p.key for p in shown] == list("bcdef")


def test_every_part_is_on_the_page_once_and_every_link_leads_to_one(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    for path, page in (("users/u1", _person(db, alpha)), ("devices/md2", _device(db, alpha))):
        for layout in ("compare", "previous"):
            db.execute("UPDATE users SET layout = ?", (layout,))
            db.commit()
            text = client.get(f"/tenants/{alpha}/{path}").text
            ids = re.findall(r'\bid="([^"]+)"', text)
            assert len(ids) == len(set(ids))
            assert {f"part-{p.key}" for p in page.parts} <= set(ids)
            main = text[text.index('<main id="main"') :]
            assert set(re.findall(r'href="#([^"]+)"', main)) <= set(ids), path
            assert '<details class="part" open' not in text


def test_someone_without_a_report_isnt_told_by_the_top_of_the_page(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    path = f"/tenants/{alpha}/users/u1"
    top = client.get(path).text.split('id="answer"')[1].split("Everything else")[0]
    assert 'class="desc of-finding"' in top and "Failed sign-ins</a>: Not included" not in top
    client.post("/logout")
    reader(db, "narrow", alpha, "reports.security", "reports.identity")
    login(client, "narrow")
    top = client.get(path).text.split('id="answer"')[1].split("Everything else")[0]
    assert "of-finding" not in top and "Nothing needs attention" not in top
    assert "You can't open findings for this client" in top
    assert "Failed sign-ins</a>: Not included here" in top
