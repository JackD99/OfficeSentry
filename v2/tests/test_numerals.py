"""Numbers and money in the install's style (numerals.py; Branding's "Numbers and money")."""

from __future__ import annotations

import re

import pytest

from officesentry import alerts, delivery, formatting, month_end, numerals, store
from officesentry.formatting import Display, using
from officesentry.reports import export
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_email import _row, _schedule
from tests.test_month_end import this_month

EU = Display(numbers="eu", currency="after")
SPACE = Display(numbers="space", currency="after")
SWISS = Display(numbers="swiss")
N = "\u00a0"


@pytest.mark.parametrize(
    "written, shown",
    [
        ("£1,234.56", f"1.234,56{N}£"),
        ("-£36.00 a month", f"-36,00{N}£ a month"),
        ("+A$12,000", f"+12.000{N}A$"),
        (
            "About £540 a month (£6,480 a year) could be saved.",
            f"About 540{N}£ a month (6.480{N}£ a year) could be saved.",
        ),
        ("105.4 GB", "105,4 GB"),
        ("\u22121.5 GB", "\u22121,5 GB"),
        ("45.3%", "45,3%"),
        ("+2.5 pts in 30 days", "+2,5 pts in 30 days"),
        ("Showing the first 5,000 of 12,345 rows.", "Showing the first 5.000 of 12.345 rows."),
        ("1,234 sign-ins, 1,200 failed", "1.234 sign-ins, 1.200 failed"),
        ("1,204 \u2192 1,310 members", "1.204 \u2192 1.310 members"),
        ("Members 1,234,567", "Members 1,234,567"),  # it could be part of a name
        ("36.00 GBP/month", "36,00 GBP/month"),
        ("12,500", "12.500"),
    ],
)
def test_figures_in_a_sentence(written, shown):
    assert numerals.text(written, EU) == shown


@pytest.mark.parametrize(
    "kept",
    [
        "Office Sentry 2.7.0",
        "TLS 1.2 and 1.3",
        "192.168.10.250",
        "10.0.22631.4317",
        "16 Oct 2026, 14:37",
        "Oct 16, 2026, 2:37 PM",
        "2026-10-16",
        "Quote-1,200.pdf",
        "Route 1,234",
        "report_1,000.xlsx",
        "https://example.com/a/1.5%20b",
        "Fund £1,200.docx",
    ],
)
def test_what_only_looks_like_a_figure_stays(kept):
    assert numerals.text(kept, EU) == kept


def test_each_style():
    assert numerals.text("£1,234.56", SPACE) == f"1{N}234,56{N}£"
    assert numerals.text("£1,234.56", SWISS) == "£1\u2019234.56"
    assert numerals.text("£1,234.56", Display(currency="after")) == f"1,234.56{N}£"
    assert numerals.text("£1,234.56") == "£1,234.56"


def test_a_page_changes_figures_and_nothing_else():
    page = """<!doctype html><html lang="en"><head><title>Licences</title><style>a{margin:1.5%}</style></head><body>
<script>if (a < 1.5) { b = "£1,234.56"; }</script>
<p title="1,234 rows" data-x="1,234 rows">£1,234.56</p><input value="1.5 GB"><textarea>1.5 GB</textarea>
<table><tr><td class="num">3.5</td><td>16.5</td>
<td class="num" data-sort="5">1,234</td><td class="num"><a>2.5</a></td></tr>
</table>
<div data-verbatim>We moved 1.5 GB<div>and 2.5 GB</div>3.5 GB</div><div>4.5 GB</div>
<svg><text>1,000</text><g><title>8 Dec 2026: 1,200 failed</title></g></svg></body></html>"""
    new = numerals.document(page, EU)
    assert "<style>a{margin:1.5%}</style>" in new and '{ b = "£1,234.56"; }' in new
    assert f'<p title="1.234 rows" data-x="1,234 rows">1.234,56{N}£</p>' in new
    assert '<input value="1.5 GB"><textarea>1.5 GB</textarea>' in new
    assert '<td class="num" data-sort="3.5">3,5</td><td>16.5</td>' in new  # sorts as before; a version stays
    assert '<td class="num" data-sort="5">1.234</td><td class="num"><a>2,5</a></td>' in new
    assert "<div data-verbatim>We moved 1.5 GB<div>and 2.5 GB</div>3.5 GB</div><div>4,5 GB</div>" in new
    assert "<text>1.000</text><g><title>8 Dec 2026: 1.200 failed</title>" in new


def test_a_document_is_only_changed_once():
    """An email built for a page's preview goes through both; "1.234 GB" must not become "1,234 GB" again."""
    page = "<!doctype html><html><body><p>1,234 GB and 1.234 GB</p></body></html>"
    once = numerals.document(page, EU)
    assert "1.234 GB and 1,234 GB" in once
    assert numerals.document(once, EU) == once
    assert numerals.document(page, Display()) == page


def test_display_for_reads_the_number_settings(db):
    db.execute("INSERT INTO settings (key, value) VALUES ('display.numbers', 'eu'), ('display.currency', 'after')")
    assert formatting.display_for(db) == EU
    db.execute("UPDATE settings SET value = 'roman' WHERE key IN ('display.numbers', 'display.currency')")
    assert formatting.display_for(db) == Display()  # never a broken page over a bad row


def _save(client, **values):
    return client.post("/admin/branding", data={"accent": "#0d7a5f", **values}, follow_redirects=True)


def test_an_admin_picks_the_style_on_branding(client, db):
    make_user(db, "admin", role="admin")
    login(client, "admin")
    page = client.get("/admin/branding").get_data(as_text=True)
    assert "data-numbers" not in page and "1.234.567,89" in page and f"1,234.56{N}£" in page
    page = _save(client, numbers="eu", currency_place="after").get_data(as_text=True)
    assert '<html data-numbers="eu"' in page
    assert "1,234,567.89" in page and "1.234.567,89" in page  # each choice keeps showing its own style
    assert 'value="eu" checked' in page and 'value="after" checked' in page
    _save(client, numbers="klingon", currency_place="sideways")
    assert formatting.display_for(db) == EU


def test_every_pdf_follows_it(monkeypatch):
    printed = []

    class HTML:
        def __init__(self, string, **_):
            printed.append(string)

        def render(self, **_):
            return self

        def write_pdf(self, **_):
            return b"%PDF"

    monkeypatch.setattr("weasyprint.HTML", HTML)
    with using(EU):
        export.to_pdf("<html><body>£1,234.56</body></html>", "file:///")
    assert f"1.234,56{N}£" in printed[0]


def test_the_report_email_follows_it_and_keeps_what_the_msp_typed(app, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    price = "INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('SPB', 1018.1, '2026-10-01')"
    db.execute(price)
    period = this_month()
    month_end.update_review(db, alpha, period, "admin", commentary="We freed 1,234 GB and saved £1,200.")
    schedule = _row(db, "email_schedules", _schedule(db, alpha, [], reports=()))
    tenant = store.get_tenant(db, alpha)

    def built():
        return delivery.build_report_email(app, db, schedule, tenant, [], attach=False, period=period).email

    standard = built()
    with using(EU):
        mine = built()
    money = re.compile(r"£([\d,]+\.\d\d)")
    amounts = money.findall(standard.text)
    assert amounts
    for part in (mine.text, mine.html):
        assert "We freed 1,234 GB and saved £1,200." in part  # as typed
        assert not money.search(part)
        for amount in amounts:
            assert f"{amount.translate(str.maketrans(',.', '.,'))}{N}£" in part


def test_the_report_ready_post_follows_it():
    figures = alerts.Figures(open_findings={"high": 1234}, secure_score=62.5, secure_score_change=4.1)
    tenant = {"id": 1, "name": "Contoso", "tenant_ref": None}
    with using(EU):
        message = alerts.report_ready_message("https://portal.example", tenant, None, [], figures=figures)
    assert message.facts == [("Open findings", "1.234 high"), ("Secure Score", "62,5% (+4,1)")]
    assert message.extra["figures"]["secure_score"] == 62.5  # a webhook's own fields stay numbers
