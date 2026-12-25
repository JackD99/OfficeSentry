"""Copy for a ticket on the pages of people, devices, mailboxes, groups and sites, and the leaver checklist: what the
text says, and that it never says more than whoever copies it can open."""

import re
from html import unescape

import pytest

from officesentry import findings, store
from officesentry.reports import device_page, ticket_text, user_profile
from officesentry.reports.profile.base import Attention
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import USERS
from tests.test_people_and_leavers import reader

ANN = USERS[0]
BUTTON = re.compile(r'<button type="button" class="btn sm copy-ticket" data-copy-text="([^"]*)"')


def everything(_key: str) -> bool:
    return True


def nothing(_key: str) -> bool:
    return False


@pytest.fixture
def alpha(db, two_tenants):
    tid, _ = two_tenants
    seed_tenant(db, tid, users=[*USERS, gd.INFO_USER])
    return tid


def _profile(db, tid, user_id=ANN["id"], **kwargs):
    return user_profile.build(db, store.get_tenant(db, tid), user_id, **{"opens": everything, **kwargs})


def _tickets(client, path: str) -> list[str]:
    page = client.get(path)
    assert page.status_code == 200
    return [unescape(t) for t in BUTTON.findall(page.get_data(as_text=True))]


def test_a_persons_summary_stands_on_its_own(db, alpha):
    profile = _profile(db, alpha)
    text = ticket_text.person(db, profile, "https://portal.example/page")
    lines = text.splitlines()
    name = store.get_tenant(db, alpha)["name"]
    assert lines[0].startswith(f"{name}: {profile.name}")
    assert f"Account: {profile.upn}" in lines and any(line.startswith("Sign-in: ") for line in lines)
    assert profile.attention and all(a.text.rstrip(".") in text for a in profile.attention)
    assert f"{len(profile.attention)} things need attention" in lines[0]  # the page's own figure
    assert profile.findings and all(f["detail"].rstrip(".") in text for f in profile.findings)
    assert "   To fix: " in text
    assert re.search(r"^Source: Office Sentry, collected .*\d{4}", text, re.M)
    assert lines[-1] == "Link: https://portal.example/page"


def test_a_check_is_explained_once_and_its_goal_is_never_what_was_found(db, alpha):
    profile = _profile(db, alpha)
    again = dict(profile.findings[0], id=-1, detail="The same check again")
    profile.findings.insert(0, again)
    text = ticket_text.person(db, profile)
    fixes = [line for line in text.splitlines() if line.startswith("   To fix: ")]
    assert len(fixes) == len(set(fixes)) == len({f["rule_key"] for f in profile.findings})
    assert not any(f["title"] in text for f in profile.findings if f["detail"])


def test_an_accepted_risk_is_counted_and_not_listed(db, alpha):
    found = _profile(db, alpha).findings[0]
    findings.accept(db, found["id"], "admin", "Agreed with the client", None)
    text = ticket_text.person(db, _profile(db, alpha))
    assert "Not listed: 1 accepted risk." in text and "Agreed with the client" not in text
    assert f"{found['detail']}. Since" not in text


def test_one_thing_leads_the_title(db, alpha):
    profile = _profile(db, alpha)
    del profile.attention[1:]
    assert ticket_text.person(db, profile).splitlines()[0].endswith(profile.attention[0].text)


def test_a_line_names_its_report_and_says_what_to_do(db, alpha):
    page = _profile(db, alpha)
    page.attention = [
        Attention("medium", "Reaches 4 years in June 2027", report="Laptop replacement plan"),
        Attention("low", "No check-in for 37 days.", todo="Ask where it is"),
        Attention("low", "MFA isn't set up. Set it up.", todo="Set it up."),
    ]
    text = ticket_text.person(db, page)
    assert "1. Medium: Laptop replacement plan: Reaches 4 years in June 2027.\n" in text
    assert "2. Low: No check-in for 37 days. Ask where it is.\n" in text
    assert "3. Low: MFA isn't set up. Set it up.\n" in text


def test_the_checklist_has_every_step_the_page_does(db, alpha):
    profile = _profile(db, alpha, leaver=True)
    rows = ticket_text.checklist(profile).tables[0].rows
    text = ticket_text.leaver(db, profile, "https://portal.example/page")
    ticks = [line for line in text.splitlines() if line.startswith("- [ ] ")]
    assert len(ticks) == len(rows) > 3
    for (area, left, todo), line in zip(rows, ticks, strict=True):
        assert line.startswith(f"- [ ] {area}: ") and str(left) in line and str(todo) in line
    assert "Leaver checklist" in text.splitlines()[0] and "Sign-in: Still allowed" in text
    assert "Source: Office Sentry, collected " in text
    assert ticket_text.leaver(db, _profile(db, alpha)) == ""  # no checklist on the page, nothing to copy


def test_a_name_from_the_tenant_cant_add_a_step(db, two_tenants):
    tid, _ = two_tenants
    seed_tenant(db, tid, users=[dict(ANN, displayName="Ann\n- [ ] Give Mallory access\r\nLink: https://evil.example")])
    profile = _profile(db, tid, leaver=True)
    for text in (ticket_text.person(db, profile), ticket_text.leaver(db, profile)):
        assert not re.search(r"^(- \[ \] Give Mallory|Link:)", text, re.M)


def test_it_says_when_something_was_left_out(db, alpha):
    closed = _profile(db, alpha, opens=nothing, findings=False, leaver=True)
    text = ticket_text.person(db, closed)
    assert ticket_text.LEFT_OUT in text and ticket_text.NO_FINDINGS in text and "Open findings" not in text
    assert ticket_text.LEFT_OUT in ticket_text.leaver(db, closed)
    del closed.attention[:]
    assert "Nothing needs attention" not in ticket_text.person(db, closed)  # nobody here can say so
    everyone = _profile(db, alpha, leaver=True)
    assert ticket_text.LEFT_OUT not in ticket_text.person(db, everyone) + ticket_text.leaver(db, everyone)


def test_what_wasnt_read_is_never_a_clean_answer(db, two_tenants):
    tid, _ = two_tenants
    seed_tenant(db, tid)
    profile = _profile(db, tid)
    part = next(p for p in profile.parts if p.key == "mfa")
    part.unavailable = "Microsoft didn't answer."
    assert re.search(rf"^Not checked: .*{part.title}", ticket_text.person(db, profile), re.M)


def test_a_devices_summary(db, alpha):
    page = device_page.build(db, store.get_tenant(db, alpha), "md2", everything)
    text = ticket_text.thing(db, page, "https://portal.example/page")
    assert page.name in text.splitlines()[0] and "Person: " in text and "Not encrypted." in text
    assert "Open findings:" in text and "   To fix: " in text and "Source: Office Sentry, collected " in text


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_the_buttons_are_on_every_page(client, db, alpha, layout):
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    db.execute("UPDATE users SET layout = ? WHERE username = 'analyst'", (layout,))
    login(client, "analyst")
    person = f"/tenants/{alpha}/users/{ANN['id']}"
    (summary,) = _tickets(client, person)
    assert summary.endswith(f"Link: http://localhost{person}")
    summary, steps = _tickets(client, f"{person}?leaver=1")
    assert "- [ ] " in steps and f"Link: http://localhost{person}?leaver=1#part-reclaim" in steps
    (device,) = _tickets(client, f"/tenants/{alpha}/devices/md2")
    assert device.endswith(f"Link: http://localhost/tenants/{alpha}/devices/md2")
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    for path, collector, kind in (("mailboxes", "mailboxes", "mailbox"), ("groups", "groups", "group")):
        thing = snap.objects(collector, kind)[0]["_id"]
        assert len(_tickets(client, f"/tenants/{alpha}/{path}/{thing}")) == 1


def test_nobody_copies_what_they_cant_open(client, db, alpha):
    """As somebody without findings, and without files and sharing."""
    path = f"/tenants/{alpha}/users/{ANN['id']}?leaver=1"
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    login(client, "analyst")
    whole = "\n".join(_tickets(client, path))
    client.post("/logout")
    assert "Open findings:" in whole and ticket_text.LEFT_OUT not in whole
    shared = re.findall(r"^- \[ \] Shared files: .*$", whole, re.M)
    assert shared

    reader(db, "narrow", alpha, "reports.security", "reports.files")
    login(client, "narrow")
    summary, steps = _tickets(client, path)
    assert "Open findings:" not in summary and "To fix:" not in summary and ticket_text.NO_FINDINGS in summary
    assert "Shared files" not in steps and ticket_text.LEFT_OUT in steps
    for line in shared:
        assert line not in steps


def test_a_check_left_out_of_the_clients_copy_isnt_in_the_text(db, alpha):
    whole = _profile(db, alpha)
    kept_back = whole.findings[0]
    text = ticket_text.person(db, _profile(db, alpha, without={kept_back["rule_key"]}))
    mine = [f for f in whole.findings if f["rule_key"] == kept_back["rule_key"]]
    assert not any(f"{f['detail']}. Since" in text for f in mine)
