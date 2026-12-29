"""Report covers and wording: what's stored is made safe, one client's parts stay its own, and every report template
says whose report it is."""

import json
import re
from io import BytesIO
from pathlib import Path

import pytest

from officesentry import client_settings
from officesentry.reports import stationery as st
from tests.conftest import login, make_user

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x08\x00\x00\x00\x08"
HUGE = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\xff\xff\x00\x00\xff\xff"
TEMPLATES = Path(st.__file__).parents[1] / "web" / "templates"


def store(db, **parts):
    db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (st.KEY, st.dump(parts)))
    db.commit()


def add_tenant(db, name):
    n = db.execute("SELECT count(*) FROM tenants").fetchone()[0]
    ref = f"{name.lower()[:3]}{n}.example"
    row = db.execute(
        "INSERT INTO tenants (name, tenant_ref, created_at) VALUES (?, ?, '2026-01-01T00:00:00Z')", (name, ref)
    )
    db.commit()
    return row.lastrowid


@pytest.fixture
def admin_client(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


def own(db, tenant_id, **parts):
    client_settings.save(db, tenant_id, client_settings.STATIONERY_KEY, st.dump(parts), "admin")
    db.commit()


def saved(db):
    return json.loads(db.execute("SELECT value FROM settings WHERE key = ?", (st.KEY,)).fetchone()[0])


# -- What's stored ------------------------------------------------------------------------------------


def test_only_known_parts_and_choices_are_kept():
    out = st.clean(
        {
            "letter_on": "javascript",
            "paper": "letter",
            "label": "a\x00b\n c" * 20,
            "other": 1,
            "notices": {"x": {"on": True}},
        }
    )
    assert out == {"paper": "letter", "label": out["label"], "notices": {}}
    assert len(out["label"]) <= st.SHORT["label"] and "\n" not in out["label"] and "\x00" not in out["label"]


@pytest.mark.parametrize(
    "uri", ["https://example.com/a.png", "data:image/svg+xml;base64,AAAA", 'data:image/png;base64,AA"><script>', 5]
)
def test_a_stored_picture_is_one_we_made(uri):
    assert st.clean({"signature": uri})["signature"] == ""


def test_uploads_must_be_a_picture_of_a_sensible_size():
    assert st.picture_uri(PNG).startswith("data:image/png;base64,")
    assert st.picture_uri(HUGE) is None
    assert st.picture_uri(b"<svg onload=alert(1)>") is None


def test_a_name_with_braces_brings_nothing_in():
    assert st.fill("For {client} by {company}, {else}", {"client": "{company}", "company": "Harbour"}) == (
        "For {company} by Harbour, {else}"
    )


def test_unreadable_settings_fall_back(db):
    db.execute("INSERT INTO settings (key, value) VALUES (?, 'not json')", (st.KEY,))
    assert st.load(db) == st.Stationery()


def test_letter_and_liability_wait_to_be_turned_on():
    s = st.Stationery()
    assert not s.letter and not s.has("liability")
    assert [title for title, _ in s.said("A", "B")] == ["Confidentiality", "Accuracy"]


# -- One client's own ---------------------------------------------------------------------------------


def test_a_clients_parts_are_its_own(db):
    one, two = add_tenant(db, "One Ltd"), add_tenant(db, "Two Ltd")
    store(db, letter=True, signer="Morgan", signer_title="Director", signature=st.picture_uri(PNG))
    own(db, one, addressee="Priya", signer="Sam", notices={"accuracy": {"text": "Only for One."}})
    mine, other = st.load(db, one), st.load(db, two)
    assert (mine.addressee, mine.signer, mine.signature, mine.signer_title) == ("Priya", "Sam", "", "")
    assert mine.has("accuracy") and mine.text("accuracy") == "Only for One."
    assert other == st.load(db) and other.addressee == "" and other.signature


def test_a_clients_notice_can_change_only_its_wording_or_only_whether_it_shows(db):
    one = add_tenant(db, "One Ltd")
    store(db, notices={"liability": {"on": True, "text": "Ours."}, "accuracy": {"on": False, "text": ""}})
    own(db, one, notices={"liability": {"on": False, "text": ""}, "accuracy": {"text": "Theirs."}})
    s = st.load(db, one)
    assert not s.has("liability") and s.text("liability") == "Ours."
    assert not s.has("accuracy") and s.text("accuracy") == "Theirs."


# -- In a report --------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", sorted((TEMPLATES / "reports").glob("*.html")), ids=lambda p: p.name)
def test_every_report_says_whose_it_is(path):
    """Without it a client's own letter and wording would be left off with nothing to show for it."""
    text = path.read_text(encoding="utf-8")
    if "reports/_layout.html" in text and "extends" in text:
        assert re.search(r"set (client_of|internal|paperwork)\b", text)


def draw(app, db, tenant_id, **context):
    from flask import g, render_template

    with app.test_request_context("/"):
        g.db = db
        tenant = db.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
        html = render_template(
            "reports/sample.html",
            tenant=tenant,
            client_name=tenant["name"],
            pdf=True,
            print_view=False,
            css_href="report.css",
            **context,
        )
        g.pop("db")  # the test's, so the request doesn't close it
        return html


def test_the_letter_and_wording_are_escaped(app, db):
    one = add_tenant(db, "One <b>Ltd")
    evil = "<script>x</script>{client}"
    store(db, letter=True, letter_text=evil, signer=evil, legal_name=evil, label=evil[:30])
    own(db, one, addressee=evil, notices={"accuracy": {"on": True, "text": evil}})
    html = draw(app, db, one)
    assert "<script>x" not in html and "<b>Ltd" not in html
    assert "&lt;script&gt;x&lt;/script&gt;One &lt;b&gt;Ltd" in html


def test_one_clients_letter_is_never_in_anothers(app, db):
    one, two = add_tenant(db, "One Ltd"), add_tenant(db, "Two Ltd")
    store(db, letter=True)
    own(db, one, addressee="Priya Shah", letter_text="Secret to One")
    assert "Secret to One" in draw(app, db, one) and "Dear Priya Shah" in draw(app, db, one)
    assert "Secret to One" not in draw(app, db, two) and "Priya" not in draw(app, db, two)


def test_a_report_for_the_msp_or_a_form_has_no_letter(app, db):
    one = add_tenant(db, "One Ltd")
    store(db, letter=True)
    assert 'class="letter' in draw(app, db, one)
    for kind in ("internal", "paperwork"):
        html = draw(app, db, one, **{kind: True})
        assert 'class="letter' not in html and "Important information" not in html


def test_a_copy_for_somebody_else_leaves_the_letter_out(app, db):
    one = add_tenant(db, "One Ltd")
    store(db, letter=True)
    html = draw(app, db, one, no_letter=True)
    assert 'class="letter' not in html and "Important information" in html


# -- The pages ----------------------------------------------------------------------------------------

FORM = {"letter_on": "every", "paper": "a4", "label": "Private"}


def test_save_for_all_clients(admin_client, db):
    form = FORM | {"letter": "1", "signer": "Morgan", "accuracy_on": "1", "letter_text": st.LETTER}
    form |= {"liability_text": "Ours for {client}", "signature": (BytesIO(PNG), "s.png")}
    r = admin_client.post("/admin/branding/reports", data=form, follow_redirects=True)
    assert "Saved." in r.text and "Ours for {client}" in r.text
    now = saved(db)
    assert now["letter_on"] == "every" and now["letter"] is True and now["signature"].startswith("data:image/png")
    assert now["letter_text"] == ""  # the usual wording, so a better one later is used
    assert now["notices"]["accuracy"]["on"] and not now["notices"]["confidential"]["on"]
    detail = db.execute("SELECT detail FROM audit_log WHERE action = 'report_stationery_changed'").fetchone()[0]
    assert "signer" in detail and "Morgan" not in detail and "base64" not in detail
    # The signature stays until it's taken off.
    admin_client.post("/admin/branding/reports", data=FORM)
    assert saved(db)["signature"]
    admin_client.post("/admin/branding/reports", data=FORM | {"remove_signature": "1"})
    assert not saved(db)["signature"]


@pytest.mark.parametrize(
    "bad, said",
    [
        ({"signature": (BytesIO(b"GIF89a"), "s.gif")}, "must be a PNG or JPEG"),
        ({"letter_text": "line\n" * 60}, "too long for one page"),
    ],
)
def test_a_mistake_saves_nothing_and_keeps_what_was_typed(admin_client, db, bad, said):
    r = admin_client.post("/admin/branding/reports", data=FORM | {"signer": "Typed Name"} | bad)
    assert said in r.text and "Typed Name" in r.text
    assert db.execute("SELECT 1 FROM settings WHERE key = ?", (st.KEY,)).fetchone() is None


def test_save_and_clear_for_one_client(admin_client, db):
    one = add_tenant(db, "One Ltd")
    db.commit()
    url = f"/tenants/{one}/stationery"
    r = admin_client.post(url, data={"addressee": "Priya", "letter": "off"}, follow_redirects=True)
    assert "Saved for One Ltd only." in r.text
    assert st.own(db, one) == {"addressee": "Priya", "letter": False}
    assert "No letter, who it&#39;s written to" in admin_client.get(f"/tenants/{one}/overrides").text
    assert "One Ltd" in admin_client.get("/admin/branding/reports").text
    admin_client.post(url, data={"addressee": "", "letter": ""})
    assert st.own(db, one) == {}
    assert client_settings.STATIONERY_KEY not in client_settings.own(db, one, client_settings.KEYS)
