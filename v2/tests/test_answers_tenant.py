"""What the tenant and licence reports say under their titles (``reports.answers_tenant``). That each is made without
an error from collected data is in ``test_answers_devices``."""

from datetime import date, timedelta

import pytest

from officesentry import data_protection as dp
from officesentry import domain_names as names
from officesentry import store
from officesentry.reports import (
    answers,
    answers_tenant,
    cloud_pcs,
    copilot,
    data_protection,
    data_reports,
    domain_registration,
    licence_features,
    microsoft_deadlines,
    month_changes,
    phone_calls,
    phone_numbers,
    security_alerts,
    service_health,
    subscriptions,
)
from officesentry.reports.identity_reports import Money
from officesentry.reports.matters import Matters
from tests.seed import seed_tenant
from tests.test_answers_devices import NOW, PEOPLE, Snap, report, say, table

TODAY = NOW.date()
USERS = [{"_id": f"u{i}", "userPrincipalName": f"{n}@x.com"} for i, n in enumerate(("ann", "ben", "cat", "dan"), 1)]
SINCE = "since 24 November"


# -- Licences and subscriptions -------------------------------------------------------------------------------------


@pytest.fixture
def bill(monkeypatch):
    """What the report says of the licences paid for now and 90 days ago, as {name: how many}, and today's prices."""

    def of(now, then, prices, subs=(), *, known=True, free=()):
        def made(paid):
            rows = [((n, "Active"), n) for n in [*paid, *free]]
            facts = {
                "known": known,
                "currency": "GBP",
                "bill": {n: {"name": n, "paid": p, "price": prices.get(n)} for n, p in paid.items()},
                "subs": list(subs),
            }
            renewals = table(
                subscriptions.RENEWALS, "Licence|Subscription ID", *(((s["name"], s["row"]),) for s in subs)
            )
            return report(
                "subscriptions", table(subscriptions.SUBSCRIPTIONS, "Licence|Status", *rows), renewals, facts=facts
            )

        old = made(then) if then is not None else None
        monkeypatch.setattr(month_changes, "then", lambda conn, tenant, r, start, snap: (old, ""))
        snap = Snap()
        snap.conn = snap.tenant = None
        return say(made(now), snap=snap)

    return of


BP, BASIC, VISIO = "Microsoft 365 Business Premium", "Microsoft 365 Business Basic", "Visio Plan 2"
PRICES = {BP: 18.1, BASIC: 4.9, VISIO: 12.0, "E3": 30.0, "E5": 50.0}


def test_why_the_bill_moved(bill):
    assert bill({BP: 11, BASIC: 5}, {BP: 10, BASIC: 5}, PRICES) == (
        "£18.10 a month more than 90 days ago: one more Business Premium."
    )
    assert bill({BP: 8, BASIC: 6}, {BP: 10, BASIC: 5}, PRICES) == (
        "£31.30 a month less than 90 days ago: 2 fewer Business Premium and one more Business Basic."
    )
    # One that's gone has no row to open, so it's named without a number, and the sum isn't a link to the others.
    assert bill({BP: 11}, {BP: 10, VISIO: 1}, PRICES) == (
        "£6.10 a month more than 90 days ago: one more Business Premium and no more Visio Plan 2."
    )
    # Without a price for one of them there's no sum, but how many is still true.
    assert bill({BP: 11, VISIO: 2}, {BP: 10, VISIO: 1}, {BP: 18.1}) == (
        "One more Business Premium and one more Visio Plan 2 than 90 days ago."
    )
    assert bill({"A": 2, "B": 1}, {"A": 1, "B": 2}, {"A": 5.0, "B": 5.0}) == (
        "The monthly cost is the same as 90 days ago, with one more A and one fewer B."
    )
    many = bill({BP: 2, BASIC: 2, "E3": 2, "E5": 2}, {BP: 1, BASIC: 1, "E3": 1, "E5": 1}, PRICES)
    assert many.endswith("one more E5, one more E3 and 2 other changes.")


def test_no_reason_for_the_bill_without_both_sides(bill):
    assert not bill({BP: 11}, {BP: 11}, PRICES)
    assert not bill({BP: 11}, None, PRICES)  # nothing kept from then
    assert not bill({BP: 11}, {BP: 10}, PRICES, known=False)
    # One that stopped being free wasn't bought, nor was one that became free dropped.
    assert not bill({BP: 11}, {BP: 11, BASIC: 5}, PRICES, free=[BASIC])


def sub(name, status, days, **more):
    base = {"id": name, "row": f"id-{name}", "name": name, "status": status, "when": TODAY + timedelta(days=days)}
    return {**base, "days": days, "free": False, "used": 5, "working": 5, "cost": 90.5} | more


def test_what_comes_up_for_renewal(bill):
    says = lambda *subs: bill({BP: 1}, None, PRICES, subs)  # noqa: E731
    active = sub(BP, "Active", 31)
    assert says(active, sub(BASIC, "Active", 60)) == (
        "Business Premium is next up for renewal, on 24 January, at £90.50 a month."
    )
    assert says(active, sub(BASIC, "Active", 31)).startswith("2 subscriptions are next up for renewal, on 24 January")
    assert "at £" not in says(sub(BP, "Active", 31, cost=None))
    assert says(sub(BP, "Active", 400)).startswith("Business Premium is next up for renewal, on 28 January 2028")
    assert says(active, sub(VISIO, "Grace period", 21)) == "Visio Plan 2 has expired, and people lose it on 14 January."
    assert "and it goes on" in says(sub(VISIO, "Grace period", 21, used=0))
    assert says(active, sub(VISIO, "Trial", 10)).startswith("Visio Plan 2 is a trial that people are using")
    assert says(active, sub(VISIO, "Trial", 10, used=0)).startswith("Business Premium")
    assert says(active, sub(VISIO, "Suspended", -4, working=0)).startswith("Visio Plan 2 is suspended")


# -- Licence waste, right-sizing and features -----------------------------------------------------------------------


def test_licence_waste():
    def made(*waste, accounts=(), **more):
        rows = [
            ((n, Money(w, "GBP") if w is not None else "Not priced"), n, "medium" if w or w is None else None)
            for n, w in waste
        ]
        return report(
            "licences",
            table(answers_tenant.WASTE, "Licence|Waste / month", *rows),
            table(answers_tenant.REVIEW, "Account|Status", *((a,) for a in accounts)),
            **more,
        )

    assert say(made((BP, 90), (BASIC, 10))) == "Business Premium makes up 90% of the wasted money."
    assert not say(made((BP, 55), (BASIC, 45)))
    assert not say(made((BP, 90), (BASIC, None)))  # a share of what's priced isn't a share of it all
    assert say(made((BP, 0), (BASIC, 0))) == (
        "Both kinds of paid licence are fully used: none spare, none on an account nobody uses."
    )
    assert not say(made((BP, 0), (BASIC, 0)), whole=False)
    assert not say(made((BP, 0), (BASIC, 0), notes=["Sign-in dates couldn't be read."]))


def test_licence_rightsizing():
    def made(*rows):
        cells = [((f"P{i}", has, to, Money(s, "GBP") if s else "Not priced"),) for i, (has, to, s) in enumerate(rows)]
        return report(
            "licence-rightsizing", table(answers_tenant.MOVES, "Person|Has|Could move to|Saving / month", *cells)
        )

    gone, down = (BP, answers_tenant.REMOVE, 10), (BP, BASIC, 13.2)
    assert say(made(gone, down, down)) == (
        "Moving 2 people from Business Premium to Business Basic would be the biggest saving, at £26.40 a month."
    )
    assert say(made(gone, gone, gone, down)) == (
        "Taking Business Premium away from 3 people who don't use it would be the biggest saving, at £30 a month."
    ).replace("£30 ", "£30.00 ")
    assert not say(made(down)) and not say(made(down, (BP, BASIC, None)))


def test_licence_features():
    rows = [(("Entra ID P2", k),) for k in ("Report", "Report", "Check")] + [(("Intune", "Check"),)]
    made = report("licence-features", table(licence_features.BLOCKED, "Needs|Kind", *rows))
    assert say(made) == "Entra ID P2 is the biggest gap: 2 reports and one check need it."


# -- Usage, Copilot, Cloud PCs --------------------------------------------------------------------------------------


def test_usage():
    def made(active, services=((3, "Email"), (0, "Teams")), hidden=False):
        return report(
            "usage",
            table(answers_tenant.SERVICES, "Service|Licensed|Active", *(((n, 5, a),) for a, n in services)),
            table(answers_tenant.LAST, "Person", *(((k,), k) for k in active)),
            facts={"active": active, "hidden": hidden},
        )

    now, then = made({"a": False, "b": True}), made({"a": True, "b": True})
    nobody = "Nobody has used Teams in the last 30 days, though people have a licence for it."
    assert say(now, then) == f"{nobody} One person has stopped using anything {SINCE}."
    assert say(made({"a": False}, hidden=True), then) == nobody  # hidden names can't be matched
    assert not say(made({"a": True}), whole=False)


def test_copilot():
    def made(unused, used=("15 Dec 2026",) * 3, known=True):
        return report(
            "copilot",
            table(copilot.UNUSED, "Person|Why", *(((f"P{i}", w),) for i, w in enumerate(unused))),
            table("People with Copilot", "Person|Last used Copilot", *(((f"P{i}", u),) for i, u in enumerate(used))),
            facts={"known": known},
        )

    assert say(made(["Never used", "Never used", "Not since 1 Oct"])) == (
        "2 people with a Copilot licence have never used it."
    )
    assert say(made([])) == "All 3 people with a Copilot licence have used it in the last 30 days."
    assert not say(made([], known=False)) and not say(made([], used=("15 Dec 2026", "Never")))


def test_cloud_pcs():
    def made(*idle, never=0):
        rows = [((pc["name"], Money(pc["cost"], "GBP")),) for pc in idle]
        return report(
            "cloud-pcs",
            table(cloud_pcs.UNUSED, "Cloud PC|Cost / month", *rows),
            table(cloud_pcs.EVERY, "Cloud PC", (("Ann's",),), (("Ben's",),)),
            facts={"known": True, "never": never, "idle": list(idle)},
        )

    idle = [
        {"id": n, "name": n, "cost": c, "why": "Not used since 15 Aug 2026"} for n, c in (("Ann's", 20), ("Ben's", 30))
    ]
    assert say(made(*idle)) == "Ben's costs £30.00 a month, and hasn't been used since 15 August."
    assert say(made(*idle), decided={"Ben's": ""}).startswith("Ann's costs")
    assert not say(made(*idle), matters=None)  # they're called after their people
    assert say(made()) == "Both Cloud PCs have been used in the last 30 days."
    assert not say(made(never=1))


# -- Phones ---------------------------------------------------------------------------------------------------------


def test_phone_numbers():
    def made(*spare, cut=False):
        return report(
            "phone-numbers",
            table(phone_numbers.UNUSED, "Number"),
            table(phone_numbers.NO_NUMBER, "Name", *(((n,),) for n in spare)),
            table(phone_numbers.EVERY, "Number|Used for", *((("+44", "Person"),),) * 2),
            facts={"cut": cut, "users": True},
        )

    assert say(made("Ann", "Dan")) == "Ann and Dan each have a Calling Plan and no number to use it with."
    assert say(made("Ann")) == "Ann has a Calling Plan and no number to use it with."
    assert not say(made("Ann"), matters=None) and not say(made("Ann", "Dan", "Cat"))
    assert say(made()) == "Both phone numbers are given to somebody or something in use."
    assert not say(made(cut=True))


def test_phone_calls():
    rung = table(phone_calls.RUNG, "Number|Calls", (("+44 1", 3),), (("+44 2", 10),), private=True)
    rung.intro = "Calls since 1 Oct 2026, to numbers nobody has."
    assert say(report("phone-calls", rung)) == "+44 2 isn't given to anyone, but still gets calls: 10 since 1 October."
    assert not say(report("phone-calls", rung), matters=None)  # a copy that's sent leaves the table out


# -- The tenant -----------------------------------------------------------------------------------------------------


def test_tenant_settings():
    def made(guests, other="Yes", flag=None):
        rows = [((answers_tenant.GUESTS, guests), None, flag), (("Users can create tenants", other),)]
        return report(
            "tenant-settings",
            table(answers_tenant.SETTINGS, "Setting|Value", *rows),
            table(answers_tenant.CONSENT, "Setting|Value"),
        )

    same = "Guests can look up every person and group here, as staff can."
    assert say(made("Same as members", flag="medium")) == same
    assert not say(made("Same as members", flag="medium"), decided={"Tenant": ""})
    assert say(made("Limited")) == "Both settings for what people and guests can do are as recommended."
    changed = f"“Users can create tenants” has gone from Yes to No {SINCE}."
    assert say(made("Same as members", "No", "medium"), made("Same as members", "Yes", "medium")) == f"{same} {changed}"
    assert f"2 settings have changed {SINCE}" in say(made("Limited", "No"), made("Same as members", "Yes"))
    # One Microsoft has only begun to report wasn't changed by anybody.
    assert "Users can" not in say(made("Limited", "No"), made("Limited", "Not reported"))


def test_service_health():
    def made(*issues, flag=None):
        return report(
            "service-health",
            table(service_health.OPEN, "ID|Service|Title|Kind", *((i,) for i in issues)),
            table(service_health.STATUS, "Service", (("Exchange",), None, flag), (("Teams",),)),
            table(service_health.ACTION, "Title"),
            parts={"issues": "read"},
        )

    outage = ("EX1", "Exchange Online", "Delayed mail", "Incident")
    assert say(made(outage)) == "Exchange Online has a problem Microsoft is working on: delayed mail."
    assert say(made()) == "Both services are working normally."
    assert not say(made(flag="medium")) and not say(made(), whole=False)


def alerts(*open_, resolved=1, incidents=0):
    """Open alerts as (who it's about, waiting for someone, days ago)."""
    created = [(TODAY - timedelta(days=d)) for *_, d in open_]
    return report(
        "security-alerts",
        table(security_alerts.INCIDENTS, "Incident", *(((i,),) for i in range(incidents))),
        table(
            security_alerts.ALERTS,
            "Alert|Created (UTC)",
            *(((f"A{i}", str(d)), f"a{i}") for i, d in enumerate(created)),
        ),
        table(security_alerts.RESOLVED, "Alert", *(((i,),) for i in range(resolved))),
        facts={
            f"a{i}": {"users": users, "waiting": waiting, "created": d}
            for i, ((users, waiting, _), d) in enumerate(zip(open_, created, strict=True))
        },
        parts={"alerts": "read", "incidents": "read"},
    )


def test_security_alerts():
    dan, ann, ben = (["dan@x.com"], True, 3), (["ANN@x.com"], True, 1), (["ben@x.com"], True, 2)
    about = lambda *a, **k: say(alerts(*a), users=USERS, **k)  # noqa: E731
    assert about(ann, dan) == "One of the 2 open alerts is about Ann, a Global Administrator."
    assert about(ann, ben, dan, dan) == "2 of the 4 open alerts are about Global Administrators."
    waiting = "One alert has been open since 21 December, and nobody has picked it up."
    # Nobody's name for a copy that's sent, or for whoever can't open the reports that say who they are.
    assert about(ann, dan, matters=None) == about(ann, dan, matters=Matters(names=PEOPLE.names)) == waiting
    assert about(ann, ben, dan) == waiting  # most of them: it picks nothing out
    assert about(ann, dan, decided={"a0": ""}) == waiting
    assert about(dan) == "Nobody has picked up the one open alert, which came in on 21 December."
    assert about((["dan@x.com"], False, 3)) == "Somebody is dealing with the one open alert."
    assert about() == "No alerts are open. One was resolved in the last 30 days."
    assert not say(alerts(resolved=0)) and not say(alerts(incidents=1)) and not say(alerts(), whole=False)


def test_data_protection():
    on, testing, off = dp.STATES[dp.ON], dp.STATES[dp.TESTING], dp.STATES[dp.OFF]

    def made(**states):
        rows = [((k, s), k) for k, s in states.items()]
        return report("data-protection", table(data_protection.POLICIES, "Policy|State", *rows))

    assert say(made(Cards=testing, Health=on)) == "“Cards” is only testing, so it stops nothing."
    assert say(made(Cards=testing, Health=on), matters=None) == "One policy is only testing, so it stops nothing."
    assert not say(made(Cards=testing, Health=on), decided={"Cards": ""})
    assert say(made(Cards=on, Health=off), made(Cards=testing, Health=on)) == (
        "Since 24 November, “Health” has been turned off and “Cards” has been turned on."
    )


def test_microsoft_deadlines():
    def made(*rows, who=(), ruled_out=3, unchecked=0):
        return report(
            "microsoft-deadlines",
            table(microsoft_deadlines.TABLE, "What's ending|Here|Days left", *((r,) for r in rows)),
            table(microsoft_deadlines.WHO, "What's ending|Name|Kind", *((w,) for w in who)),
            table(microsoft_deadlines.NOT_CHECKED, "Change", *(((i,),) for i in range(unchecked))),
            table(microsoft_deadlines.NOTHING, "Change", *(((i,),) for i in range(ruled_out))),
        )

    row, one = (
        ("Sending email with a password", "Affected", 60),
        ("Sending email with a password", "ann@x.com", "Account"),
    )
    ends = "The next thing to end that's used here is sending email with a password. It affects"
    assert say(made(row, who=[one]), users=USERS) == f"{ends} Ann."
    assert say(made(row, who=[one]), users=USERS, matters=None) == f"{ends} one account."
    assert say(made(row, who=[one, (row[0], "b", "Account")])) == f"{ends} 2 accounts."
    assert "has already ended, and still affects" in say(made((row[0], "Affected", "Passed"), who=[one]))
    assert say(made()) == "None of the 3 changes Microsoft has planned affects this client."
    assert not say(made(unchecked=1))


def test_domain_names():
    def made(**found):
        facts = {f"{k}.example": {"state": s, "due": d, "changed": c} for k, (s, d, c) in found.items()}
        rows = [((k, f["state"]), k) for k, f in facts.items()]
        return report("domain-names", table(domain_registration.TABLE, "Domain|Renewal", *rows), facts=facts)

    fine = (names.IN_DATE, date(2027, 9, 1), None)
    assert say(made(a=fine, b=fine)) == "Neither domain runs out in the next 90 days."
    assert say(made(a=(names.RAN_OUT, date(2026, 12, 1), None), b=fine)) == "The domain a.example has run out."
    ends = (names.ENDS, date(2027, 1, 16), None)
    assert say(made(a=ends, b=fine)) == "The domain a.example runs out on 16 January."
    moved = (names.IN_DATE, date(2027, 9, 1), "2026-12-15T00:00:00Z")
    assert say(made(a=moved, b=fine)).endswith("The domain a.example has new name servers, first seen on 15 December.")
    assert "Neither" not in say(made(a=("Not known", None, None), b=fine))


# -- From collected data --------------------------------------------------------------------------------------------


def test_the_bill_from_what_was_collected(db, two_tenants):
    """One licence more than 100 days ago, through the report itself."""
    from tests.test_answers_devices import assert_opens
    from tests.test_collectors import SKUS

    alpha, _ = two_tenants
    part = SKUS[0]["skuPartNumber"]
    db.execute(
        "INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES (?, 18.1, '2026-10-01')", (part,)
    )
    units = SKUS[0]["prepaidUnits"]
    for paid in (units["enabled"], units["enabled"] + 1):
        sku = {**SKUS[0], "prepaidUnits": {**units, "enabled": paid}}
        seed_tenant(db, alpha, skus=[sku])
        if paid == units["enabled"]:
            db.execute(
                "UPDATE runs SET finished_at = ?", ((NOW - timedelta(days=100 + 365)).strftime("%Y-%m-%dT00:00:00Z"),)
            )
    made = answers.build(db, store.get_tenant(db, alpha), "subscriptions", opens=data_reports.everything)
    assert made.answer and "£18.10 a month more than 90 days ago: one more" in made.answer.text, made.summary
    assert_opens(made)
