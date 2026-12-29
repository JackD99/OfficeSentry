"""The mail and domain papers' own checks. ``test_papers`` has the ones every paper shares."""

import re
from dataclasses import replace

import pytest

from officesentry.reports.papers.mail import PAPERS, _some
from officesentry.reports.papers.model import Read, amount

from .paperdata import demo, summary_words  # noqa: F401 - demo is a fixture

pytestmark = pytest.mark.timeout(400)


def _dangerous(r):
    """Phishing and malware together, and with the spam."""
    phishing, malware, spam = (r.count(f"{x} caught") for x in ("Phishing", "Malware", "Spam"))
    return [str(phishing + malware), str(phishing + malware + spam)]


def _sent_and_failed(r):
    return [str(sum(amount(x["Failed"]) for x in r.rows("Mail per day") if x["Direction"] == "Sent")).split(".")[0]]


WORKED_OUT = {"email-threats": _dangerous, "mail-flow": _sent_and_failed}


# -- reports made from the demo's, with other rows and figures ------------------------------------------------------


def _report(demo, key):  # noqa: F811
    return demo.reports(key)[0]


def changed(report, figures=None, rows=None):
    """The report with these figures, by label, and these rows (each with its flag last), by table."""
    figures, rows = figures or {}, rows or {}
    tiles, highlights = (
        [replace(t, value=figures.get(t.label, t.value)) for t in found] for found in (report.tiles, report.highlights)
    )
    sections = []
    for s in report.sections:
        if s.title in rows:
            mine = rows[s.title]
            s = replace(s, rows=[[x[c] for c in s.columns] for x in mine], flags=[x["flag"] for x in mine], uncut=None)
        sections.append(s)
    return replace(report, tiles=tiles, highlights=highlights, sections=sections)


def owner(report):
    return PAPERS[report.key].owner(Read(report))


def answer(report):
    return PAPERS[report.key].answer(Read(report))


@pytest.mark.parametrize("key", sorted(PAPERS))
def test_nothing_is_said_about_figures_that_werent_read(demo, key):  # noqa: F811
    report = _report(demo, key)
    unread = changed(report, {t.label: "Not checked" for t in (*report.tiles, *report.highlights)})
    assert owner(unread) is None and answer(unread) is None


@pytest.mark.parametrize("key", sorted(PAPERS))
def test_a_table_that_was_cut_isnt_counted(demo, key):  # noqa: F811
    """Whatever a Summary still says about a report that lost its rows, it doesn't count or list the few it has."""
    report = _report(demo, key)
    cut = replace(report, sections=[replace(s, matched=len(s.rows) + 500) for s in report.sections])
    found = owner(cut)
    assert found is None or not found.table


@pytest.mark.parametrize("key", sorted(PAPERS))
def test_pictures_are_drawn_for_none_one_and_many(demo, key):  # noqa: F811
    from officesentry.reports.cover_pictures import ink

    for report in demo.reports(key):
        found = owner(report)
        drawn = found.story.picture(ink("#123456"))
        assert drawn.startswith("<svg") and "nan" not in drawn


def _none(demo, key, figures, tables):  # noqa: F811
    report = _report(demo, key)
    return owner(changed(report, figures, {t: [] for t in tables}))


NOTHING = {
    "email-threats": (
        {
            "Phishing caught": 0,
            "Malware caught": 0,
            "Blocked links possibly opened": 0,
            "Settings below Standard": 0,
            "Allowed past the filter": 0,
        },
        (),
    ),
    "mail-flow": ({"Messages that failed": 0}, ()),
    "quarantine": ({"Waiting for release": 0, "Threats released": 0}, ("Waiting for release",)),
    "auto-replies": ({"Replying now": 0, "On for over 30 days": 0}, ("Mailboxes with an automatic reply",)),
    "distribution-lists": ({"Empty lists": 0, "Lists without an owner": 0}, ("Lists that need attention",)),
    "mail-protection": (
        {"Rules that skip spam filtering": 0, "Rules sending mail outside": 0, "Allowed sender domains": 0},
        ("Needs attention",),
    ),
    "domains": ({"DMARC not enforced": 0}, ()),
}


@pytest.mark.parametrize("key", sorted(NOTHING))
def test_good_news_asks_for_nothing(demo, key):  # noqa: F811
    found = _none(demo, key, *NOTHING[key])
    assert found and not found.asks, key
    assert "nothing for you to do" in " ".join(found.text)
    assert len(found.story.headline.split()) <= 5 and " 0 " not in found.story.deck


def test_nothing_quarantined_isnt_nothing_waiting(demo):  # noqa: F811
    report = _report(demo, "quarantine")
    nothing = {t.label: 0 for t in report.tiles}
    assert owner(changed(report, nothing, {"Waiting for release": []})).story.headline == "No email held back"


def test_a_domain_that_couldnt_be_checked_isnt_good_news(demo):  # noqa: F811
    report = _report(demo, "domains")
    rows = [x | {"DMARC": "Couldn't check"} for x in Read(report).rows("Domains")]
    unread = changed(report, {"DMARC not enforced": 0}, {"Domains": rows})
    assert owner(unread) is None
    assert answer(unread).big.startswith("0 of")


def test_forwarding_that_may_not_get_out_isnt_said_to(demo):  # noqa: F811
    report = _report(demo, "mailboxes")
    rows = Read(report).rows("Forwarding")
    maybe = [x | {"Reaches outside": "If its policy allows"} if x["flag"] else x for x in rows]
    surely = [x | {"Reaches outside": "Yes"} if x["flag"] else x for x in rows]
    assert "set to pass" in owner(changed(report, rows={"Forwarding": maybe})).story.deck
    assert owner(changed(report, rows={"Forwarding": surely})).story.headline.endswith("outside")


@pytest.mark.parametrize("n", (1, 2, 12))
def test_failed_mail_reads_right_for_one_and_many(demo, n):  # noqa: F811
    report = _report(demo, "mail-flow")
    deck = owner(changed(report, {"Messages that failed": n})).story.deck
    assert ("wasn't" in deck) == (n == 1) and ("weren't" in deck) == (n > 1)


@pytest.mark.parametrize("state", ("Ran out", "Check it's paid for", "On hold", "No record of it"))
def test_a_domain_name_at_risk_comes_first(demo, state):  # noqa: F811
    report = _report(demo, "domain-names")
    first, *rest = Read(report).rows("Every domain name")
    found = owner(changed(report, {"Need someone now": 1}, {"Every domain name": [first | {"Renewal": state}, *rest]}))
    assert found.story.headline == "One domain name at risk" and found.table.rows[0][0] == str(first["Domain"])
    assert ("carried over" in " ".join(found.text)) == (state == "Check it's paid for")


def test_domain_names_without_a_date_arent_called_in_date(demo):  # noqa: F811
    report = _report(demo, "domain-names")
    figures = {"Need someone now": 0, "Run out in 90 days": 0}
    rows = [
        x | {"Renewal": "No date published", "Runs out": "", "Name servers changed": "", "flag": None}
        for x in Read(report).rows("Every domain name")
    ]
    assert owner(changed(report, figures, {"Every domain name": rows})) is None
    rows[0]["Renewal"] = "In date"
    found = owner(changed(report, figures, {"Every domain name": rows}))
    assert found.story.deck == f"One of your {len(rows)} domain names is in date."


def test_each_gap_in_protection_has_one_job(demo):  # noqa: F811
    """Every kind of row the report flags falls to exactly one of the jobs, so none is missed or done twice."""
    jobs = [b for b in PAPERS["mail-protection"].blocks if b.table == "Needs attention"]
    kinds = [
        ("Mail flow rule", "Lets mail skip spam filtering by who it claims to be from, which anyone can fake"),
        ("Mail flow rule", "Sends mail or copies outside the organisation, to a@b.example"),
        ("Mail flow rule", "Deletes mail without telling the sender or the recipient"),
        ("Connector", "Doesn't require mail from this partner to be encrypted (TLS)"),
        ("Anti-malware policy", "Malware isn't removed from inboxes once it's found (ZAP off)"),
    ]
    for kind, what in kinds:
        row = {"Item": "x", "Kind": kind, "What to check": what, "flag": "low"}
        assert sum(bool(b.only(row)) for b in jobs) == 1, what


def test_every_list_that_needs_attention_has_a_job():
    jobs = [b for b in PAPERS["distribution-lists"].blocks if b.do]
    reasons = (
        "No members",
        "No owner",
        "Only leavers own it",
        "No mail in 90 days",
        "Anyone outside can mail all 40 members",
    )
    for why in reasons:
        assert any(b.only({"Why": why, "flag": "medium"}) for b in jobs), why


def test_no_summary_uses_words_the_reader_wouldnt(demo):  # noqa: F811
    jargon = re.compile(
        r"\b(SPF|DKIM|DMARC|IMAP|POP3?|SMTP|Exchange|Defender|tenant|phishing|quarantine|policy)\b", re.I
    )
    for key in PAPERS:
        for report in demo.reports(key):
            found = jargon.search(summary_words(owner(report)))
            assert not found, f"{key}: {found}"


@pytest.mark.parametrize("n, of, said", ((1, 1, "Your list"), (1, 4, "One of your 4 lists"), (2, 2, "Both your lists")))
def test_some_of_them_reads_right(n, of, said):
    assert _some(n, of, "list", "lists") == said


def test_shared_access_is_said_in_whole_sentences(demo):  # noqa: F811
    said = owner(_report(demo, "mailbox-permissions")).text[0]
    assert re.match(r"Here, \d+ (person|people) can open \d+ mailbox(es)? that (isn|aren)'t their own, or send", said)
