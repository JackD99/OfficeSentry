"""Searching the way people talk: a person with their client, part of a licence's name, phone numbers and small
spelling mistakes, the same on the search page (web/search_page.py) and in the jump box (web/jump.py), and never a hint
of what the person asking couldn't open."""

import html
import re

import pytest

from officesentry import client_settings, phone_numbers, roles, search_index, store, typed
from officesentry.web import jump, search
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import USERS


def _person(key, name, address):
    return {
        "id": key,
        "displayName": name,
        "userPrincipalName": address,
        "userType": "Member",
        "accountEnabled": True,
        "assignedLicenses": [],
        "signInActivity": {},
    }


NOWAK = _person("n1", "Alfie Nowak", "alfie.nowak@x.com")
LUKASZ = _person("n2", "Łukasz O’Brien-Zoë", "lob@x.com")
MARSH = _person("n3", "Alfie Marsh", "alfie.marsh@x.com")
NUMBER = {
    "id": "tn1",
    "telephoneNumber": "+441632960123",
    "numberType": "callingPlan",
    "assignmentStatus": "userAssigned",
    "assignmentTargetId": "n1",
    "activationState": "activated",
}


def _box(client, q, **params):
    resp = client.get("/jump", query_string={"q": q, **params})
    assert resp.status_code == 200
    return resp.get_json()


def _page(client, q, **params):
    resp = client.get("/search", query_string={"q": q, **params})
    assert resp.status_code == 200
    return html.unescape(resp.get_data(as_text=True))


def _links(page):
    """Where the page's results go."""
    return re.findall(r'<a class="(?:title|strong row-open)" href="([^"]+)"', page)


def _suggested(page):
    return _links(page.partition('id="found-close"')[2])


@pytest.fixture(params=["indexed", "scanned"])
def clients(request, db, two_tenants):
    """Alpha has the people above and a phone number, Bravo another Alfie; read from the index and by scanning."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, users=[*USERS, NOWAK, LUKASZ], phones_kw={"numbers": [NUMBER]})
    seed_tenant(db, bravo, users=[*USERS, MARSH], phones_kw={"numbers": []})
    if request.param == "indexed":
        for t in db.execute("SELECT * FROM tenants").fetchall():
            search_index.refresh(db, t)
    return alpha, bravo


@pytest.fixture
def admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


# -- Words ------------------------------------------------------------------------------------------------


def test_words():
    assert typed.tokens_of("It’s Alfie from Marrowfield") == ["alfie", "marrowfield"]
    assert typed.tokens_of("Zoë, Contoso?") == ["zoe", "contoso"]
    assert typed.fold("Łukasz O’Brien") == "lukasz o'brien"
    for q in ("01632 960123", "+44 (0)1632 960123", "0044 1632 960-123", "(01632) 960123"):
        assert "441632960123".endswith(typed.phone_digits(q)), q
    for q in ("123", "alfie", "203.0.113.5", "a1632960123", ""):
        assert typed.phone_digits(q) is None, q


def test_spelling():
    assert typed.closeness("novak", ["nowak"]) == 1
    assert typed.closeness("jhon", ["john"]) == 1  # swapped letters are one slip
    assert typed.closeness("stephen", ["steven"]) == 2
    assert typed.closeness("novak", ["novakova"]) == 0  # it holds what was typed
    assert typed.closeness("anna", ["hanne"]) is None
    assert typed.closeness("marsh", ["walsh"]) is None  # two slips in a short word is another name
    assert typed.closeness("mfa", ["mfb"]) is None  # too short to guess from
    assert typed.closeness("pc-0123", ["pc-0124"]) is None  # another computer, not a misspelling
    # The database narrows by pieces: any one slip leaves one of them in the word, so nothing close is missed.
    letters = "abcdefghijklmnopqrstuvwxyz"
    for token in ("novak", "alfie", "wilson"):
        near = {token[:i] + c + token[i + 1 :] for i in range(len(token)) for c in letters}
        near |= {token[:i] + c + token[i:] for i in range(len(token) + 1) for c in letters}
        near |= {token[:i] + token[i + 1 :] for i in range(len(token))}
        near |= {token[:i] + token[i + 1] + token[i] + token[i + 2 :] for i in range(len(token) - 1)}
        for word in near:
            assert typed.closeness(token, [word]) in (0, 1), (token, word)
            assert any(p in word for p in typed.pieces(token)), (token, word)


# -- What's found -----------------------------------------------------------------------------------------


def test_a_person_with_their_client(admin, clients):
    alpha, bravo = clients
    nowak, marsh = f"/tenants/{alpha}/users/n1", f"/tenants/{bravo}/users/n3"
    for q in ("alfie alpha", "Alpha Alfie", "It's Alfie from Alpha", "nowak alfie", "alfie alpha.onmicrosoft.com"):
        assert _box(admin, q)["rows"][0]["href"] == nowak, q
        links = _links(_page(admin, q))
        assert nowak in links and marsh not in links, q
    links = _links(_page(admin, "alfie"))
    assert nowak in links and marsh in links
    # Accents and curly apostrophes don't have to be typed.
    assert _box(admin, "lukasz o'brien")["rows"][0]["title"] == "Łukasz O’Brien-Zoë"
    # On one client's page of results the client can be named as well.
    assert _links(_page(admin, "alfie alpha", tenant=alpha))[0] == nowak


def test_the_page_finds_reports_and_settings_as_the_box_does(admin, clients):
    alpha, _ = clients
    for q in ("mfa", "alpha mfa", "retention", "alpha", "alfie", "business premium", "ann@x.com", "alpha mfa pdf"):
        box = [r["href"] for r in _box(admin, q)["rows"]]
        links = _links(_page(admin, q))
        assert box and set(box) <= set(links), q
    assert _links(_page(admin, "mfa"))[0] == "/across/mfa"
    assert _links(_page(admin, "alpha mfa"))[0] == f"/tenants/{alpha}/data/mfa"
    assert _links(_page(admin, "retention"))[0] == "/admin/retention"
    assert "subscriptions" in _links(_page(admin, "business premium"))[0]
    # One client's results hold its own reports, and nothing about all of them.
    links = _links(_page(admin, "mfa", tenant=alpha))
    assert links[0] == f"/tenants/{alpha}/data/mfa" and all(h.startswith(f"/tenants/{alpha}/") for h in links)


def test_did_you_mean(admin, clients):
    alpha, _ = clients
    nowak = f"/tenants/{alpha}/users/n1"
    for q in ("Alfie Novak", "alfie novak alpha", "nowka", "alfie nowak alhpa"):
        box = _box(admin, q)
        assert box["rows"] == [] and box["close"][0]["href"] == nowak, q
        page = _page(admin, q)
        assert "Nothing found" in page and _suggested(page) == _links(page) == [r["href"] for r in box["close"]], q
    assert 'Search for "alfie nowak" instead' in _page(admin, "Alfie Novak")
    assert _box(admin, "alhpa")["close"][0]["href"] == f"/tenants/{alpha}"
    assert _box(admin, "alhpa mfa")["close"][0]["href"] == f"/tenants/{alpha}/data/mfa"
    assert _box(admin, "licnces")["close"][0]["href"] == "/across/subscriptions"
    # With a real match there are no guesses, and nothing close means none.
    for q in ("alfie nowak", "alfie", "mfa", "alpha"):
        assert _box(admin, q)["close"] == [] and "Did you mean" not in _page(admin, q), q
    assert _box(admin, "zzyzxq")["close"] == [] and "Did you mean" not in _page(admin, "zzyzxq")


def test_phone_numbers_only_while_they_show_in_full(admin, db, clients):
    alpha, _ = clients
    typed_as = ("01632 960123", "+44 1632 960123", "0123", "960 123", "+441632960123")
    for q in typed_as:  # part-hidden, which is how it starts: no way to try digits until one answers
        box, page = _box(admin, q), _page(admin, q)
        assert not any(r["kind"] == "phone" for r in box["rows"] + box["close"]), q
        assert "Phone number</span>" not in page and "Alfie Nowak" not in page, q
    assert "Phone numbers are part-hidden" in _page(admin, "01632 960123")
    phone_numbers.save_full(db, True)
    for q in typed_as:
        row = next(r for r in _box(admin, q)["rows"] if r["kind"] == "phone")
        assert (row["title"], row["href"]) == ("+441632960123", f"/tenants/{alpha}/users/n1"), q
        assert "Alfie Nowak" in row["detail"] and f"/tenants/{alpha}/users/n1" in _links(_page(admin, q)), q
    assert "part-hidden" not in _page(admin, "01632 960999")
    assert _box(admin, "01632 960124")["close"] == []  # a number one digit out is somebody else's


# -- What isn't -------------------------------------------------------------------------------------------

ASKED = ("alfie nowak", "alfie alpha", "Alfie Novak", "novak", "nowka", "alhpa", "alhpa mfa", "alfie", "01632 960123")


def _answers(client):
    return [(_box(client, q), _page(client, q)) for q in ASKED]


def _without_noise(answers):
    """The pages without what's new in every one of them."""
    return [(box, re.sub(r'(nonce|name="csrf_token" value)="[^"]*"', "", page)) for box, page in answers]


def test_another_client_never_shows_even_as_a_guess(client, db, clients):
    alpha, bravo = clients
    phone_numbers.save_full(db, True)
    make_user(db, "bravo-analyst", role="analyst", tenants=[bravo])
    login(client, "bravo-analyst")
    before = _without_noise(_answers(client))
    for box, page in before:
        said = f"{box} {page}"
        assert "Nowak" not in said and "Alpha" not in said and f"/tenants/{alpha}" not in said and "+4416" not in said
    assert "alfie.marsh" in str(before[ASKED.index("alfie")])
    # Every answer is word for word what it would be if the other client didn't exist.
    db.execute("DELETE FROM search_index WHERE tenant_id = ?", (alpha,))
    db.execute("UPDATE tenants SET archived_at = '2026-10-01T00:00:00Z' WHERE id = ?", (alpha,))
    assert _without_noise(_answers(client)) == before


def test_a_kind_someone_cant_open_is_never_looked_for(client, db, clients, monkeypatch):
    alpha, bravo = clients
    phone_numbers.save_full(db, True)
    uid = make_user(db, "limited", role="analyst", tenants=[alpha, bravo])
    user = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    # No people anywhere, no mailboxes, computers or licences at Alpha.
    off = ["reports.email", "reports.devices", "reports.tenant"]
    overrides = [roles.Override("reports.people", None, False), *(roles.Override(c, alpha, False) for c in off)]
    roles.set_overrides(db, "admin", user, overrides)
    login(client, "limited")
    scopes = []
    for name in ("find", "near"):
        real = getattr(search_index, name)
        monkeypatch.setattr(
            search_index, name, lambda conn, s, *a, real=real: scopes.extend(s := list(s)) or real(conn, s, *a)
        )
    for box, page in _answers(client):
        said = f"{box} {page}"
        assert "/users/" not in "".join(_links(page)) and "Alfie" not in str(box["close"] + box["rows"])
        assert "+4416" not in said and "alfie.nowak" not in said
    assert _box(client, "busines premum")["close"]  # Bravo's licence
    assert all(r["where"] != "Alpha Ltd" for r in _box(client, "busines premum")["close"] if r["kind"] == "licence")
    assert scopes
    for scope in scopes:
        assert not scope.kinds & {"person", "group"}
        assert alpha not in scope.tenant_ids or not scope.kinds & {"phone", "licence", "mailbox", "managed_device"}


def test_a_number_never_names_its_holder_page_without_people(app, db, clients):
    alpha, _ = clients
    phone_numbers.save_full(db, True)
    tenant = store.get_tenant(db, alpha)
    with app.test_request_context():
        only = search.search_tenant(db, tenant, "01632 960123", allowed=lambda cap: cap == "reports.tenant").hits
        assert [h.href.partition("?")[0] for h in only] == [f"/tenants/{alpha}/data/phone-numbers"]
        assert not search.search_tenant(db, tenant, "01632 960123", allowed=lambda cap: cap != "reports.tenant").hits


def test_the_index_and_a_scan_guess_alike(app, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, users=[*USERS, NOWAK, LUKASZ])
    seed_tenant(db, bravo, users=[*USERS, MARSH])
    tenants = db.execute("SELECT * FROM tenants ORDER BY id").fetchall()
    asked = ("alfie novak", "novak", "alfei", "busines premum", "lukazs", "alfie marhs bravo", "ann")

    def everything():
        with app.test_request_context():
            looks = [search.Lookup(db, tenants, q) for q in asked]
            return [
                [(t["id"], h.title, h.href, slips) for t, h, slips in search.near(look)]
                + [(g.tenant["id"], [h.href for h in g.hits]) for g in search.look_in(look).groups]
                for look in looks
            ]

    scanned = everything()
    assert scanned[0] and scanned[3]
    for t in tenants:
        search_index.refresh(db, t)
    assert search_index.current(db, tenants) == {alpha, bravo}
    assert everything() == scanned


def test_a_guess_waits_for_every_client(app, admin, db, clients, monkeypatch):
    """While some clients weren't looked in, "nothing matches" isn't known, so the box doesn't guess."""
    monkeypatch.setattr(jump, "SCAN_BUDGET", -1)
    db.execute("DELETE FROM summary_cache WHERE kind = 'search'")
    box = _box(admin, "Alfie Novak")
    assert box["partial"] and box["close"] == []


def test_one_clients_numbers_shown_in_full_open_nobody_elses(admin, db, clients):
    alpha, bravo = clients
    client_settings.save(db, bravo, phone_numbers.FULL_KEY, "1", "admin")
    assert not any(r["kind"] == "phone" for r in _box(admin, "01632 960123")["rows"])  # it's Alpha's
    client_settings.save(db, alpha, phone_numbers.FULL_KEY, "1", "admin")
    assert any(r["kind"] == "phone" for r in _box(admin, "01632 960123")["rows"])
    phone_numbers.save_full(db, True)
    client_settings.save(db, alpha, phone_numbers.FULL_KEY, "0", "admin")
    assert not any(r["kind"] == "phone" for r in _box(admin, "01632 960123")["rows"])
