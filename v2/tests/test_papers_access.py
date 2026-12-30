"""The sign-in and admin papers' own checks. ``test_papers`` has the ones every paper shares."""

from dataclasses import replace

import pytest

from officesentry.reports.papers import access
from officesentry.reports.papers.model import Read

from .paperdata import demo, summary_words  # noqa: F401 - demo is a fixture

pytestmark = pytest.mark.timeout(400)


def _settings(r):
    """The settings Microsoft didn't report, and those that are right."""
    rows = r.rows("Settings")
    unread = [x for x in rows if x["Value"] == "Not reported" and not x["flag"]]
    wrong = [x for x in rows if x["flag"]]
    return [str(len(unread)), str(len(rows) - len(unread) - len(wrong)), str(len(rows) - len(unread))]


def _easy(r):
    """The Secure Score items Microsoft calls little work that nobody notices."""
    rows = r.rows("Where the points are")
    return [str(len([x for x in rows if x["User impact"] == x["Effort"] == "Low"]))]


def _old_way(r):
    """Accounts old programs can still use, but for those kept for emergencies."""
    rows = [x for x in r.rows("Coverage by account") if x["Legacy sign-in blocked"] == "No"]
    return [str(len([x for x in rows if not str(x["Account"]).startswith("breakglass")]))]


WORKED_OUT = {"conditional-access": _old_way, "tenant-settings": _settings, "secure-score": _easy}


def _with(report, figures=None, **tables):
    """The report with some figures said differently, and some tables' rows changed: {title: rows} by a short name."""
    figures = figures or {}

    def said(found):
        return [replace(f, value=figures.get(f.label, f.value)) for f in found]

    sections = []
    for s in report.sections:
        if s.title in tables:
            rows = tables[s.title]
            flags = [x.get("flag") for x in rows]
            s = replace(s, rows=[[x.get(c) for c in s.columns] for x in rows], flags=flags, uncut=None)
        sections.append(s)
    return Read(replace(report, sections=sections, tiles=said(report.tiles), highlights=said(report.highlights)))


def _story(key, read):
    made = access.PAPERS[key].owner(read)
    return made and made.story.headline


# -- no row is lost, and none is two jobs --------------------------------------------------------------------------

# A row that's serious and has no job: another report's job, or it's said in the answer.
ELSEWHERE = {("sign-ins", access.EVERYONE), ("auth-methods", "Strongest method"), ("sign-ins", "Failure reasons")}
TWICE = {("conditional-access", access.COVERED)}  # not asked for MFA, and open to old programs: two jobs


@pytest.mark.parametrize("key", access.PAPERS)
def test_a_serious_row_is_always_printed_and_only_once(demo, key):  # noqa: F811
    paper = access.PAPERS[key]
    for report in demo.reports(key):
        for s in report.sections:
            blocks = [b for b in paper.blocks if b.table == s.title]
            if s.part or not blocks or not all(b.only for b in blocks):
                continue
            for row in Read(report).rows(s.title):
                taken = sum(bool(b.only(row)) for b in blocks)
                assert taken <= 1 or (key, s.title) in TWICE, (key, s.title, row)
                if row["flag"] in ("critical", "high") and (key, s.title) not in ELSEWHERE:
                    assert taken, (key, s.title, row)


# -- admins --------------------------------------------------------------------------------------------------------


def test_an_emergency_account_isnt_told_to_join_the_policies(demo):  # noqa: F811
    row = {"Account": "breakglass@contoso.example", "What to check": "MFA isn't required"}
    assert access.ADMINS.of(row) == ""
    assert access.ADMINS.of(row | {"Account": "anna@contoso.example"}) == "mfa"
    for report in demo.reports("admins"):
        assert not [x for x in access.ADMINS.rows(Read(report), access.HOLDERS, "mfa") if access._emergency(x)]


def test_a_guest_who_never_signs_in_is_one_job():
    both = {"Account": "a", "What to check": "Guest account with an admin role; No sign-in for 90+ days"}
    assert [j for j in access.ADMINS.words if access.ADMINS.only(j)(both)] == ["outside"]


def test_admins_are_only_good_news_when_mfa_was_read(demo):  # noqa: F811
    good = demo.reports("admins")[-1]
    assert _story("admins", Read(good)) == "Administrators all have two steps"
    assert _story("admins", _with(good, {"Admins without MFA": "Not checked"})) == "Four accounts run your systems"
    assert _story("admins", _with(good, {"Admins without MFA": 1})) == "One password-only administrator"
    assert _story("admins", _with(good, {"Admins without MFA": 3})) == "Three password-only administrators"
    rows = [x | ({"MFA set up": "Unknown"} if n == 0 else {}) for n, x in enumerate(Read(good).rows(access.HOLDERS))]
    assert _story("admins", _with(good, **{access.HOLDERS: rows})) == "Four accounts run your systems"


def test_a_guest_goes_by_their_own_address():
    assert (
        access._who("sam.carter_consultants.example#EXT#@contoso.onmicrosoft.com") == "sam.carter@consultants.example"
    )
    assert access._who("first_last@contoso.example") == "first_last@contoso.example"


def test_nothing_found_isnt_good_news_when_something_wasnt_read(demo):  # noqa: F811
    report = demo.reports("routes-to-admin")[0]
    none = {access.ROUTES: [], access.ROUTE_APPS: []}
    figures = {"Could reach full control": 0, "Apps that could hand out admin rights": 0}
    empty = _with(report, figures, **none)
    empty.report.gaps = ""
    assert _story("routes-to-admin", empty) == "No hidden administrators found"
    empty.report.gaps = "1 thing wasn't fully looked at"
    assert _story("routes-to-admin", empty) is None
    assert _story("routes-to-admin", _with(report, {"Could reach full control": "Not known"})) is None


def test_a_role_that_cant_be_switched_on_isnt_a_quiet_month(demo):  # noqa: F811
    basic, premium = demo.reports("pim-activations")[1], demo.reports("pim-activations")[2]
    assert _story("pim-activations", Read(basic)) == "Admin rights never switch off"
    assert _story("pim-activations", Read(premium)) == "Nobody used temporary admin rights"
    row = {
        "When (UTC)": "2026-12-01 10:00",
        "Account": "eve@contoso.example",
        "Admin role": "Global Administrator",
        "Initiated by": "eve@contoso.example",
    }
    one = _with(premium, {access.ACTIVATED: 1}, **{access.ACTIVATED: [row]})
    made = access.PAPERS["pim-activations"].owner(one)
    assert made.story.deck.startswith("One person switched on administrator rights 1 time")


# -- sign-in rules -------------------------------------------------------------------------------------------------


def test_the_rules_say_who_they_miss(demo):  # noqa: F811
    report = demo.reports("conditional-access")[1]
    rows = Read(report).rows(access.COVERED)
    # Only the emergency account is out, but a rule helps nobody who has no second step to use.
    assert _story("conditional-access", Read(report)) == "Asked for, not set up"
    all_set = _with(report, {"Asked, but MFA not set up": 0, "Legacy sign-in allowed": 0})
    assert _story("conditional-access", all_set) == "Two-step sign-in covers 56 accounts"
    old_way = _with(report, {"Asked, but MFA not set up": 0})
    assert _story("conditional-access", old_way) == "A way round your sign-in rules"
    for missed, headline in ((1, "Sign-in rules miss one account"), (4, "Sign-in rules miss 4 accounts")):
        people = [x for x in rows if not access._emergency(x)]
        some = [x | ({"MFA required by": "Nothing"} if n < missed else {}) for n, x in enumerate(people)]
        read = _with(report, {"No policy requires MFA": missed}, **{access.COVERED: some})
        assert _story("conditional-access", read) == headline
    assert _story("conditional-access", _with(report, {"No policy requires MFA": "Not checked"})) is None


def test_an_emergency_account_isnt_a_way_round_the_rules(demo):  # noqa: F811
    asked = []
    for report in demo.reports("conditional-access"):
        read = Read(report)
        others = [x for x in read.rows(access.COVERED) if access._old_way(x)]
        asks = [a.title for a in access.PAPERS["conditional-access"].owner(read).asks]
        assert ("Close the way round for old programs" in asks) == bool(others), asks
        asked.append(bool(others))
    assert set(asked) == {True, False}


def test_policies_on_trial_are_ready_only_when_they_stop_nobody(demo):  # noqa: F811
    report = demo.reports("ca-in-practice")[1]
    assert _story("ca-in-practice", Read(report)) == "New sign-in rules aren't ready"
    rows = [x | {"If switched on": "Nobody would notice"} for x in Read(report).rows(access.TRIAL)]
    figures = {"Policies that would stop people": 0, "People they'd stop": 0}
    assert _story("ca-in-practice", _with(report, figures, **{access.TRIAL: rows})) == "Four sign-in rules are ready"
    unknown = [x | {"If switched on": "Can't tell"} for x in rows]
    assert _story("ca-in-practice", _with(report, figures, **{access.TRIAL: unknown})) is None


# -- sign-ins, risk and alerts --------------------------------------------------------------------------------------


def test_a_quiet_week_has_nothing_in_it(demo):  # noqa: F811
    report = demo.reports("sign-ins")[-1]
    none = {access.ABROAD: [], access.GUESSED: [], access.DOUBTED: []}
    assert _story("sign-ins", _with(report, **none)) == "No unusual sign-ins found"
    # On some days everybody in the demo's data had been to that country before, which is a quiet week too.
    abroad = [x | {"Seen before": "First time for them"} for x in Read(report).rows(access.ABROAD)]
    for title in none:
        found = {k: v for k, v in none.items() if k != title} | ({title: abroad} if title == access.ABROAD else {})
        assert _story("sign-ins", _with(report, **found)) != "No unusual sign-ins found"
    assert _story("sign-ins", _with(report, {"Unusual countries": "Not checked"}, **none)) is None


def test_somebody_who_was_there_before_isnt_asked_about_again():
    assert access._new_place({"Seen before": "First time for them. 12 others here have"})
    assert not access._new_place({"Seen before": "Yes, on 20 Oct 2026"})


def test_risk_leaves_out_accounts_that_are_gone(demo):  # noqa: F811
    report = demo.reports("risky-users")[0]
    assert _story("risky-users", Read(report)) == "Two accounts at risk"
    rows = [x for x in Read(report).rows(access.AT_RISK) if access._gone(x)]
    only_gone = _with(report, {"At risk": 0, "High risk": 0}, **{access.AT_RISK: rows})
    assert rows and _story("risky-users", only_gone) == "No accounts at risk"


@pytest.mark.parametrize(
    "waiting, headline", [(0, "Every security alert in hand"), (1, "One security alert still waiting")]
)
def test_alerts_say_how_many_wait(demo, waiting, headline):  # noqa: F811
    report = demo.reports("security-alerts")[-1]
    assert _story("security-alerts", _with(report, {"Not picked up": waiting})) == headline


def test_alerts_about_staff_dont_say_what_they_are(demo):  # noqa: F811
    read = Read(demo.reports("security-alerts")[-1])
    staff = [x for x in read.rows(access.ALERTS) if access._about_staff(x)]
    made = access.PAPERS["security-alerts"].owner(read)
    shown = summary_words(made) + str(made.table.rows)
    assert staff and not [x for x in staff if str(x["Alert"]) in shown]


def test_no_alerts_is_said_plainly(demo):  # noqa: F811
    figures = {access.ALERTS: 0, "Not picked up": 0, "High severity": 0}
    made = access.PAPERS["security-alerts"].owner(
        _with(demo.reports("security-alerts")[-1], figures, **{access.ALERTS: []})
    )
    assert made.story.headline == "No security alerts open" and not made.asks


# -- settings and scores -------------------------------------------------------------------------------------------


def test_a_setting_microsoft_didnt_report_isnt_right(demo):  # noqa: F811
    report = demo.reports("tenant-settings")[0]
    rows = [x | {"flag": None} for x in Read(report).rows(access.SETTINGS)]
    read = _with(report, {"Not as recommended": 0}, **{access.SETTINGS: rows})
    assert _story("tenant-settings", read) == "Nothing found too open"
    assert "not known" in access.PAPERS["tenant-settings"].answer(read).big
    unread = _with(
        report, {"Not as recommended": 0}, **{access.SETTINGS: [x | {"Value": "Not reported"} for x in rows]}
    )
    assert _story("tenant-settings", unread) is None


@pytest.mark.parametrize(
    "change, headline",
    [
        ("+3.4 percentage points", "Your security score is up"),
        ("-2 percentage points", "Your security score has dropped"),
        ("0 percentage points", "Your security score is unchanged"),
        ("Not enough history", "Your security score is 52.5%"),
    ],
)
def test_the_score_says_which_way_it_went(demo, change, headline):  # noqa: F811
    report = demo.reports("secure-score")[0]
    assert _story("secure-score", _with(report, {"Change in 30 days": change})) == headline


def test_the_text_codes_have_a_summary_without_anybody_left(demo):  # noqa: F811
    report = demo.reports("auth-methods")[0]
    read = _with(report, {"Phone is the only second factor": 0}, **{access.CODES: []})
    assert _story("auth-methods", read) == "Nobody relies on text codes"
    assert _story("auth-methods", _with(report, {"Phone is the only second factor": "Not checked"})) is None


def test_old_sign_ins_are_shut_only_when_both_halves_say_so(demo):  # noqa: F811
    report = demo.reports("legacy-auth")[0]
    total = len(Read(report).rows(access.MAILBOXES))
    off = [x | {"SMTP AUTH": "Off", "flag": None} for x in Read(report).rows(access.MAILBOXES)]
    figures = {"Signed in with an old protocol": 0, "SMTP AUTH allowed": f"0 of {total}"}
    shut = _with(report, figures, **{access.OLD: [], access.MAILBOXES: off})
    assert _story("legacy-auth", shut) == "Password-only email is off"
    half = _with(report, figures | {"Signed in with an old protocol": "Not checked"}, **{access.MAILBOXES: off})
    assert _story("legacy-auth", half) is None


@pytest.mark.parametrize(
    "found, headline", [("1 of 10", "An access review went unanswered"), (None, "Old access is being checked")]
)
def test_reviews_say_whether_anybody_answered(demo, found, headline):  # noqa: F811
    report = demo.reports("access-reviews")[0]
    rows = Read(report).rows(access.REVIEWS)
    if found is None:
        rows = [x | {"What to check": "Nothing", "flag": None} for x in rows]
    assert _story("access-reviews", _with(report, **{access.REVIEWS: rows})) == headline
    assert (
        _story("access-reviews", _with(report, {access.REVIEWS: 0}, **{access.REVIEWS: []}))
        == "Nobody checks old access"
    )


def test_the_reviews_answer_counts_each_review_once(demo):  # noqa: F811
    read = Read(demo.reports("access-reviews")[0])
    answer = access.PAPERS["access-reviews"].answer(read)
    assert answer.big == "1 of 2 reviews unanswered"
    assert sum(b.amount for b in answer.bits) == len(read.rows(access.REVIEWS))
