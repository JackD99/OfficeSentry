"""The public demo's data: Harbour IT, a made-up MSP looking after about thirty clients of all sizes.

    cd v2
    python scripts/demo_data.py --data-dir /tmp/officesentry-public --public

The public demo uses this (``deploy/public/``), and so do the example reports, the website's figures and the pictures
beside them (``screenshots.py``), so a client reads the same in all of them. The other screenshots and the tests keep
the three clients of ``demo_data.py``.

``CLIENTS`` says who they are and how well each is looked after, then and now. ``demo_world.py`` works out what
Microsoft would have answered about each of them on a given day, and every collector runs against those answers
several times over the past year, oldest first, so trends, comparisons and What changed show a real history.
Then come the things an MSP adds itself: groups, prices, month-end reviews, notes and accepted risks.

Development only: it imports the test fixtures, which aren't in the portal's Docker image.
"""

from __future__ import annotations

import json
import random
import re
import secrets
from datetime import UTC, date, datetime, timedelta
from functools import partial
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode, urlsplit

import demo_admin_logs
import demo_ai
import demo_data as dd
import demo_domains
import demo_renewals
import demo_score
import demo_seats
import demo_settings
import demo_stationery
import demo_told
import demo_year_plan
import responses
from demo_sectors import SECTORS
from demo_world import COPILOT_BUSINESS, PLANS, Client, World, answers, iso
from requests.utils import requote_uri
from werkzeug.security import generate_password_hash

from officesentry import (
    change_plan,
    delivery,
    events,
    findings,
    item_states,
    jobs,
    month_end,
    old_findings,
    projects,
    roles,
    standards,
    store,
    tenant_groups,
    upcoming,
    worker,
)
from officesentry.collectors import core, phone_calls
from officesentry.db import transaction
from officesentry.defender_api import DefenderAccessDenied
from officesentry.exchange import ExchangeClient
from officesentry.graph import GraphClient
from officesentry.reports import monthly_review, precomputed
from officesentry.snapshot import TenantSnapshot
from officesentry.worker import execute_run
from tests import auditdata, seed

CA_POLICIES = f"{seed.V1}/identity/conditionalAccess/policies"
DAILY = 366  # days of daily Conditional Access collections, so a policy's last 12 months are all there
HISTORY_DAYS = 40  # days of sign-ins, enough for the 30-day reports and a little before them

CLIENTS = [
    # The first three are the clients the website and documentation link to; keep their order.
    Client(
        "Northwind Traders", "northwindtraders", "Wholesale", 34, "premium", 61, 30, 352, ("London", "Reading"),
        add_ons={"VISIOCLIENT": 3}, storage=(0.24, 0.41), lapsing=True, audit_log=True,
    ),
    Client(
        "Fabrikam Dental Group", "fabrikam", "Dental", 52, "premium", 42, 24, 340, ("Manchester", "Leeds"),
        tier="Managed+", add_ons={dd.CLOUD_PC: 7}, storage=(0.71, 0.89), audit_log=True, growth=0.15,
        open={"alert_high": (2, 0), "new_admin": (9, 0), "breakglass_password": (36, 0)},
    ),
    Client(
        "Contoso Legal LLP", "contoso", "Legal", 17, "all-premium", 88, 52, 360, ("London", "Birmingham"),
        tier="Managed+", add_ons={"AAD_PREMIUM_P2": 17, "THREAT_INTELLIGENCE": 17}, storage=(0.22, 0.28),
        audit_log=True,
        open={"risky_user": (3, 0)},
    ),
    Client(
        "Brackenthwick Builders", "brackenthwick", "Construction", 74, "premium", 38, 18, 210, ("Carlisle", "Penrith"),
        growth=0.2, storage=(0.35, 0.62), open={"rule_forwarding": (12, 0), "threat": (3, 0)},
    ),
    Client(
        "Quillhaven Publishing", "quillhaven", "Creative", 24, "premium", 72, 40, 330, ("Bath", "Bristol"),
        add_ons={COPILOT_BUSINESS: 6, dd.CLOUD_PC: 3}, storage=(0.5, 0.66),
    ),
    Client(
        "Ottersby Veterinary Group", "ottersby", "Healthcare", 56, "premium", 57, 33, 300, ("York", "Harrogate"),
        growth=0.16,
    ),
    Client(
        "Pellbrook School Trust", "pellbrook", "Education", 118, "e3", 63, 38, 345, ("Derby", "Nottingham"),
        hybrid=True, storage=(0.3, 0.44), audit_log=True, open={"alert_high": (1, 0)},
    ),
    Client(
        "Marrowfield Care Homes", "marrowfield", "Healthcare", 124, "basic", 29, 14, 160, ("Preston", "Blackpool"),
        growth=0.3, storage=(0.4, 0.57),
        open={"admin_without_mfa": (400, 0)},
    ),
    Client(
        "Tidewick Logistics", "tidewick", "Logistics", 96, "e3", 48, 25, 320, ("Felixstowe", "Ipswich"),
        hybrid=True, sync_broken=5, tier="Managed+", add_ons={dd.CLOUD_PC: 6}, audit_log=True,
        open={"alert_medium": (1, 0), "threat": (1, 0)},
    ),
    Client(
        "Larkspindle Architects", "larkspindle", "Creative", 18, "all-premium", 81, 45, 335, ("Edinburgh",),
        storage=(0.62, 0.83), add_ons={"PROJECTPROFESSIONAL": 2},
    ),
    Client(
        "Copperthorne Engineering", "copperthorne", "Engineering", 82, "premium", 66, 36, 355,
        ("Sheffield", "Rotherham"), tier="Managed+", hybrid=True, audit_log=True,
        add_ons={"VISIOCLIENT": 6, "POWER_BI_PRO": 4},
    ),
    Client(
        "Wexmoor Wealth", "wexmoor", "Finance", 22, "all-premium", 97, 62, 358, ("Bath",),
        tier="Managed+", audit_log=True,
        add_ons={"AAD_PREMIUM_P2": 22, "THREAT_INTELLIGENCE": 22, COPILOT_BUSINESS: 5},
    ),
    Client(
        "Hobblestone Brewery", "hobblestone", "Food and drink", 26, "standard", 46, 20, 240, ("Burton upon Trent",),
    ),
    Client(
        "Saltmarrow Seafoods", "saltmarrow", "Food and drink", 41, "standard", 33, 20, 110, ("Grimsby",),
        growth=0.2,
    ),
    Client(
        "Fennimoor Housing Association", "fennimoor", "Property", 114, "e3", 74, 41, 350, ("Lincoln", "Boston"),
        tier="Managed+", add_ons={"AAD_PREMIUM_P2": 114, "POWER_BI_PRO": 8}, audit_log=True, storage=(0.3, 0.39),
    ),
    Client(
        "Thistlecombe Accountants", "thistlecombe", "Finance", 28, "all-premium", 79, 47, 325, ("Exeter",),
        storage=(0.44, 0.58),
    ),
    Client(
        "Dunmorrow Estates", "dunmorrow", "Property", 16, "premium", 35, 30, 6, ("Cheltenham",), growth=0.07,
    ),
    Client(
        "Kestlewick Recruitment", "kestlewick", "Services", 35, "premium", 53, 28, 280, ("Leeds",),
        growth=0.4, trial=True, add_ons={"Microsoft_365_Copilot": 8, dd.CLOUD_PC: 5},
        open={"hidden_rule": (4, 0), "alert_high": (4, 1)},
    ),
    Client(
        "Osprelle Hotels", "osprelle", "Hospitality", 68, "basic", 36, 22, 190, ("Bournemouth", "Poole"),
        growth=0.35, open={"rule_forwarding": (2, 0)},
    ),
    Client(
        "Vantrel Robotics", "vantrel", "Engineering", 44, "e5", 84, 50, 310, ("Cambridge",),
        tier="Managed+", growth=0.45, add_ons={"Microsoft_365_Copilot": 20}, storage=(0.3, 0.52), audit_log=True,
    ),
    Client(
        "Greywether Insurance Brokers", "greywether", "Finance", 40, "all-premium", 96, 58, 357, ("Norwich",),
        tier="Managed+", add_ons={"AAD_PREMIUM_P2": 40, "THREAT_INTELLIGENCE": 40}, audit_log=True,
    ),
    Client(
        "Mossgarth Garden Centres", "mossgarth", "Retail", 51, "standard", 55, 31, 265, ("Kendal", "Lancaster"),
        growth=0.25,
    ),
    Client(
        "The Penhallowby Trust", "penhallowby", "Charity", 24, "standard", 59, 26, 315, ("Truro",),
    ),
    Client(
        "Calderwyke Motors", "calderwyke", "Retail", 47, "premium", 44, 24, 295, ("Halifax", "Huddersfield"),
        open={"federation": (6, 0), "forwarding": (300, 0)},
    ),
    Client(
        "Rookhollow Studios", "rookhollow", "Creative", 19, "all-premium", 69, 44, 230, ("Brighton",),
        storage=(0.7, 0.93),
    ),
    Client(
        "Silvermarsh Pharmacy Group", "silvermarsh", "Healthcare", 58, "premium", 64, 35, 338, ("Swansea", "Cardiff"),
        open={"legacy_auth": (15, 0)},
    ),
    Client(
        "Underfell Outdoor", "underfell", "Retail", 33, "premium", 76, 39, 305, ("Keswick",),
        add_ons={"POWER_BI_PRO": 2},
    ),
    Client(
        "Harrowmere Textiles", "harrowmere", "Engineering", 62, "premium", 31, 16, 75, ("Bradford",),
        storage=(0.5, 0.55), open={"alert_medium": (6, 0), "admin_without_mfa": (400, 0)},
    ),
    Client(
        "Embercroft Energy", "embercroft", "Engineering", 49, "premium", 82, 48, 348, ("Aberdeen", "Dundee"),
        tier="Managed+", growth=0.2, audit_log=True,
    ),
    Client(
        "Wintergarth Opticians", "wintergarth", "Healthcare", 23, "premium", 52, 30, 255, ("Worcester",),
        open={"hidden_rule": (1, 0)},
    ),
    Client(
        "Zephyrine Travel", "zephyrine", "Services", 14, "standard", 41, 27, 130, ("Glasgow",),
    ),
    Client(
        "Bumblewick Nurseries", "bumblewick", "Education", 38, "basic", 49, 21, 275, ("Oxford", "Witney"),
        growth=0.3,
    ),
]  # fmt: skip
WAITING = ("Netherquill Solicitors", "netherquill")  # added this week, and hasn't approved access yet
NO_EXCHANGE = "Dunmorrow Estates"  # so new that nobody has given the app its directory role
# Well looked after, with nothing new this month: still to approve, to show the quiet reviews that go out together.
QUIET = ("Wexmoor Wealth", "Fennimoor Housing Association", "Greywether Insurance Brokers")
PRICES = {part: price for part, (_, price, _) in PLANS.items()}


def ages(client: Client) -> list[int]:
    """How many days ago each collection ran, oldest first. What changed compares today with the last collection
    before 7, 30 and 90 days ago, so there's one just before each."""
    recent = [a for a in (95, 33, 8, 0) if a < client.since - 5]
    return [client.since, *([200] if client.since > 260 else []), *(recent or [0])]


# -- Answering as Microsoft -----------------------------------------------------------------------------------------


class Answer:
    """As much of a ``requests.Response`` as the clients read."""

    reason = ""
    is_redirect = False

    def __init__(self, status: int, body, headers=None):
        self.status_code, self.ok, self.headers = status, status < 400, headers or {"content-type": "application/json"}
        self.text = body.decode() if isinstance(body, bytes) else body or ""

    @property
    def content(self) -> bytes:
        return self.text.encode()

    def json(self):
        return json.loads(self.text)


class Request:
    def __init__(self, url: str, body: str | None = None):
        self.url, self.body = url, body
        parts = urlsplit(url)
        self.path_url = parts.path + (f"?{parts.query}" if parts.query else "")
        self.params = dict(parse_qsl(parts.query))


class Microsoft:
    """A session answering from what ``tests.seed.mock_tenant`` registered. ``responses`` tries every
    registration for every request; looking most of them up by address makes a collection several times faster,
    which matters on the demo's one processor. A request nothing answers fails, as it does there."""

    def __init__(self, registry):
        self.exact, self.patterns = {}, []
        for n, r in enumerate(registry):
            if isinstance(r.url, re.Pattern):
                self.patterns.append((n, r))
            else:
                self.exact.setdefault((r.method, r.url.split("?")[0]), []).append((n, r))

    def get(self, url, params=None, headers=None, timeout=None):
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params, doseq=True)
        return self.answer("GET", Request(requote_uri(url)))

    def post(self, url, json=None, headers=None, timeout=None, allow_redirects=True):  # noqa: A002 (requests' own)
        return self.answer("POST", Request(url, _dumps(json)))

    def instead(self, url: str, items: list) -> None:
        """Answer ``url`` with this list from now on."""
        body = json.dumps({"value": items})
        self.exact["GET", url] = [(0, responses.Response("GET", url, body=body, content_type="application/json"))]

    def answer(self, method: str, request: Request) -> Answer:
        found = [
            (n, r)
            for n, r in self.exact.get((method, request.url.split("?")[0]), ())
            if "?" not in r.url or set(parse_qsl(r.url.split("?")[1])) == set(parse_qsl(urlsplit(request.url).query))
        ][:1]
        before = found[0][0] if found else len(self.patterns) + 10_000
        for n, r in self.patterns:
            if n > before:
                break
            if r.method == method and r.url.match(request.url):
                found = [(n, r)]
                break
        if not found:
            raise LookupError(f"Nothing answers {method} {request.url}")
        r = found[0][1]
        if isinstance(r, responses.CallbackResponse):
            status, headers, body = r.callback(request)
            return Answer(status, body, headers)
        return Answer(r.status, r.body, r.headers)


_dumps = json.dumps


class NoExchangeRole(dict):
    """Exchange Online before the app has the Global Reader role: every cmdlet is refused."""

    def get(self, name, default=None):
        return 403, {"error": {"code": "Forbidden", "message": "The role assigned to the application isn't supported."}}


def sign_in_methods(world: World) -> responses.CallbackResponse:
    """Each person's own sign-in methods; the shared answers say nobody has any."""

    def answer(request):
        return 200, {}, json.dumps({"value": world.method_details(request.path_url.split("/")[3])})

    url = re.compile(re.escape(seed.V1) + r"/users/[^/]+/authentication/methods")
    return responses.CallbackResponse("GET", url, callback=answer, content_type="application/json")


def collect(db, tenant_id: int, client: Client, age: int, until: int = 0, waiting: bool = False) -> None:
    """Run every collector for the client as it was ``age`` days ago, then date what it stored back to then.
    From ``DAILY`` days ago its Conditional Access is collected on every day up to ``until`` as well: the policy
    history only compares one day with the next."""
    before = db.execute("SELECT COALESCE(MAX(id), 0) FROM runs").fetchone()[0]
    began = iso(0)
    world, swaps, given = answers(client, age)
    if waiting:
        given |= {"our_app": {"roles": []}, "exchange": NoExchangeRole()}
    rsps = responses.RequestsMock(assert_all_requests_are_fired=False)
    with (
        dd.Swapped(swaps | {seed: {"PAGE": 500}}),
        patch("officesentry.dnscheck.lookup", world.dns),
        patch("officesentry.dnscheck.fetch_mta_sts", world.mta_sts),
    ):
        seed.mock_tenant(rsps, signins=[], audits=[], **given)
        session = Microsoft(rsps.registered())
        session.patterns.insert(0, (-1, sign_in_methods(world)))

        def graph(tenant, connection):
            sign_in = lambda host: lambda: "t"  # noqa: E731
            return GraphClient(
                lambda: "t",
                session=session,
                sleep=lambda s: None,
                tenant=tenant["tenant_ref"],
                resource_tokens=sign_in,
            )

        def exchange(tenant, connection):
            return ExchangeClient(tenant["tenant_ref"], lambda: "t", session=session, sleep=lambda s: None)

        def not_approved(conn, tenant):
            raise DefenderAccessDenied(401, "not_approved", "the client hasn't approved the Defender app")

        defender = None if client.defender_app == "approved" and not waiting else not_approved
        for key in core():
            store.enqueue_run(db, tenant_id, key)
        while (run := store.claim_next_run(db)) is not None:
            status = execute_run(db, run, graph, exchange, defender_factory=defender)
            if status not in ("succeeded", "partial") and not waiting:
                raise RuntimeError(f"{client.name}, {age} days ago: {run['collector']} ended {status}")
        db.execute("DELETE FROM tasks WHERE kind = 'precompute' AND status = 'queued'")
        _date_back(db, tenant_id, age, before, began)
        # A month's calls can only be read for a while afterwards, so they're collected between the others too.
        for day in range(age - 45, until + 15, -45):
            before = db.execute("SELECT MAX(id) FROM runs").fetchone()[0]
            with dd.Swapped({phone_calls: {"_now": lambda day=day: world.now - timedelta(days=day)}}):
                store.enqueue_run(db, tenant_id, phone_calls.PhoneCalls.key)
                collect_only(db, graph, exchange)
            _date_back(db, tenant_id, day, before, began)
        for day in range(min(age, DAILY) - 1, until, -1) if client.p1 else ():
            before = db.execute("SELECT MAX(id) FROM runs").fetchone()[0]
            session.instead(CA_POLICIES, World(client, day).policies)
            store.enqueue_run(db, tenant_id, "conditional_access")
            # Only the collection: the checks are looked at again with everything else, on ``until``.
            collect_only(db, graph, exchange)
            _date_back(db, tenant_id, day, before, began)


def collect_only(db, graph, exchange) -> None:
    """Read the next queued run and nothing that follows one, and say so, or a worker started on this data would first
    catch up on thousands of them."""
    run = store.claim_next_run(db)
    worker._collect(db, run, graph, exchange, None)
    store.followed_up(db, run["id"])


def _date_back(db, tenant_id: int, age: int, before: int, began: str) -> None:
    if not age:
        return
    back = f"'-{age} days'"

    def shift(table, columns, where, *values):
        moved = ", ".join(f"{c} = strftime('%Y-%m-%dT%H:%M:%SZ', {c}, {back})" for c in columns)
        db.execute(f"UPDATE {table} SET {moved} WHERE tenant_id = ? AND {where}", (tenant_id, *values))

    shift("runs", ("created_at", "started_at", "finished_at"), "id > ?", before)
    shift("metrics", ("captured_at",), "run_id > ?", before)
    shift("state_runs", ("finished_at",), "run_id > ?", before)
    for column in ("first_seen", "last_seen", "resolved_at", "reopened_at", "opened_at", "worse_at"):
        shift("findings", (column,), f"{column} >= ?", began)


def spread_findings(db, tenant_id: int, collected: list[int]) -> None:
    """A problem was found, or fixed, on some day between two collections, not all of them on the same day."""
    rng = random.Random(f"findings-{tenant_id}")  # noqa: S311 (demo data, not security)
    gaps = list(zip(collected[1:], collected, strict=False))
    rows = db.execute(
        "SELECT id, rule_key, severity, first_seen, resolved_at FROM findings WHERE tenant_id = ?", (tenant_id,)
    ).fetchall()
    now = datetime.now(UTC)

    def spread(stamp: str | None, last: float, serious: bool = False) -> tuple[str | None, float]:
        if not stamp:
            return stamp, last
        age = (now - datetime.fromisoformat(stamp)).total_seconds() / 86400
        gap = next(((a, b) for a, b in gaps if abs(age - a) < 0.6), None)
        if gap is None:  # there from the first collection
            return stamp, age
        share = rng.uniform(0.05, 0.92)
        if serious and gap[0] < 1:  # so Today has a few new ones on it, not only last week's
            share **= 3
        day = gap[0] + (min(gap[1], last) - gap[0]) * share
        return iso(day), day

    for row in rows:
        first, day = spread(row["first_seen"], 10_000, row["severity"] in ("critical", "high"))
        if row["rule_key"] == "admin_mfa" and day > 1:
            # Whole days, so the one on the website's front page is as many days old all day as it says there.
            first, day = iso(int(day)), int(day)
        resolved, _ = spread(row["resolved_at"], day)
        db.execute("UPDATE findings SET first_seen = ?, resolved_at = ? WHERE id = ?", (first, resolved, row["id"]))
    db.execute(
        "UPDATE findings SET opened_at = MAX(first_seen, IFNULL(reopened_at, '')) WHERE tenant_id = ?", (tenant_id,)
    )


THREATS = ("phish", "malware", "spam", "clicks_past_warning")


def trend_figures(db, tenant_id: int, collected: list[int]) -> None:
    """The figures between the collections, weekly for three months and monthly before, for the trend lines. A count
    stays what the last collection found until the next, as each day's report does (``demo_data.drifts``)."""
    rng = random.Random(f"metrics-{tenant_id}")  # noqa: S311
    now = datetime.now(UTC)
    # Every collection reads the same month of mail and the same 90 days of threats.
    for key in ("quarantine.messages", "quarantine.threats", *(f"email_threats.{k}" for k in THREATS)):
        for metric in db.execute(
            "SELECT rowid FROM metrics WHERE tenant_id = ? AND key = ? AND captured_at < ?", (tenant_id, key, iso(1))
        ).fetchall():
            db.execute(
                "UPDATE metrics SET value = ROUND(value * ?) WHERE rowid = ?", (rng.uniform(0.7, 1.3), metric[0])
            )
    run = db.execute("SELECT MIN(run_id) FROM metrics WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
    points: dict[str, list] = {}
    for key, value, at in db.execute(
        "SELECT key, value, captured_at FROM metrics WHERE tenant_id = ? ORDER BY captured_at", (tenant_id,)
    ):
        points.setdefault(key, []).append(((now - datetime.fromisoformat(at)).total_seconds() / 86400, value))
    days = [d for d in (*range(1, 95, 7), *range(110, 361, 30)) if d < collected[0] and d not in collected]
    rows = []
    for key, known in points.items():
        whole = all(float(v).is_integer() for _, v in known)
        for day in days:
            older = next(((a, v) for a, v in reversed(known) if a >= day), None)
            newer = next(((a, v) for a, v in known if a < day), None)
            if older is None or newer is None:
                continue
            share = (older[0] - day) / (older[0] - newer[0])
            value = older[1] + (newer[1] - older[1]) * share
            if older[1] != newer[1]:
                value += (newer[1] - older[1]) * rng.uniform(-0.12, 0.12)
            if not dd.drifts(key):
                value = older[1]
            rows.append((run, tenant_id, key, round(value) if whole else round(value, 1), iso(day + 0.1)))
    db.executemany("INSERT INTO metrics (run_id, tenant_id, key, value, captured_at) VALUES (?, ?, ?, ?, ?)", rows)
    demo_score.same_as_the_days(db, tenant_id)
    dd.outside_people_each_day(db, tenant_id)
    demo_score.a_month_ago(db, tenant_id)


def activity(db, tenant_id: int, client: Client) -> None:
    """The activity history: weeks of sign-ins, and the admin changes since the client was taken on."""
    world = World(client, 0)
    base, key = events.root(db), events.tenant_key(db, tenant_id, create=True)
    days = min(HISTORY_DAYS, client.since + 20)
    compliant = {
        d["userPrincipalName"]
        for d in world.devices["MANAGED_DEVICES"]
        if d["complianceState"] == "compliant" and d["operatingSystem"] in ("Windows", "macOS")
    }
    rows = dd.judged(world.sign_ins(days), world.policies, compliant)
    events.add_signins(base, key, rows)
    events.rebuild_daily(base, key, {r["createdDateTime"][:10] for r in rows})
    audited = min(client.since + 10, 200)
    events.add_audits(base, key, world.audits(audited))
    now = datetime.now(UTC)
    for source, kept in (("signins", days), ("audits", audited)):
        cov = events.coverage(db, tenant_id, source)
        cov.since, cov.read_to = int((now - timedelta(days=kept)).timestamp()), int(now.timestamp())
        events.save_coverage(db, tenant_id, cov)


def add_client(db, connection_id: int, client: Client) -> int:
    tid = store.create_tenant(db, client.name, f"{client.tenant}.onmicrosoft.com", connection_id)
    joined = iso(client.since + 1)
    db.execute("UPDATE tenants SET created_at = ?, consented_at = ? WHERE id = ?", (joined, joined, tid))
    dd.had_reports(db, tid)
    if client.chance("told") < 0.95:
        demo_told.keep(db, tid, joined)
    else:
        demo_told.leave_off(db, tid, "demo", joined)
    activity(db, tid, client)
    collected = ages(client)
    people = {k: p.name for k, p in client.roles.items()}
    names = dd.renamer(
        {"name": client.name, "base": client.base, "tenant": client.tenant, "tld": "example", "people": people}
    )
    # The history is read back and compared after every run on a real install; here it would only cost time.
    with dd.Renamed(names), patch("officesentry.state_history.verify_run", lambda conn, run_id: ()):
        for age, until in zip(collected, [*collected[1:], 0], strict=True):
            if not age:  # the collection before the last, so tonight's carries them on
                today = World(client, 0)
                dd.click_history(db, tid, today.now, today.clicks, min(89, client.since))
            collect(db, tid, client, age, until, waiting=client.name == NO_EXCHANGE)
    # Only the last night's runs keep what they logged and asked for, which is most of what nobody would open.
    older = "run_id IN (SELECT id FROM runs WHERE tenant_id = ? AND finished_at < ?)"
    for table in ("run_events", "run_requests"):
        db.execute(f"DELETE FROM {table} WHERE {older}", (tid, iso(1)))
    spread_findings(db, tid, collected)
    trend_figures(db, tid, collected)
    dd.date_scans(db, tid)
    return tid


# -- What the MSP adds itself ---------------------------------------------------------------------------------------


def staff_accounts(db) -> dict[str, int]:
    """Harbour IT's own people, for the notes and reviews they've signed. Nobody can sign in as them (random
    passwords), and none is an administrator."""
    out = {}
    for username, key in (
        ("sam.lead", "team_leader"),
        ("priya.tech", "second_line"),
        ("jordan.desk", "first_line"),
        ("alex.accounts", "account_manager"),
    ):
        role = roles.by_key(db, key)
        out[username] = db.execute(
            "INSERT INTO users (username, password_hash, role, role_id, all_tenants, created_at)"
            " VALUES (?, ?, ?, ?, 1, ?)",
            (username, generate_password_hash(secrets.token_urlsafe(32)), role.column, role.id, iso(400)),
        ).lastrowid
    return out


def client_groups(db, ids: dict[str, int]) -> None:
    sectors: dict[str, set] = {}
    tiers: dict[str, set] = {}
    for c in CLIENTS:
        sectors.setdefault(GROUPED.get(c.sector, c.sector), set()).add(ids[c.name])
        tiers.setdefault(c.tier, set()).add(ids[c.name])
    about = {"Managed+": "Monthly review meeting and quarterly projects.", "Managed": "Support and monthly report."}
    for category, groups in (("Tier", tiers), ("Sector", sectors)):
        for name, members in sorted(groups.items()):
            values = {"name": name, "category": category, "description": about.get(name, "")}
            gid = tenant_groups.create(db, values, "sam.lead")
            tenant_groups.set_members(db, gid, members)
            if category == "Tier":
                promised = {*standards.STARTER, *(dd.MORE_PROMISED if name == "Managed+" else ())}
                standards.save(db, None, name, promised, [gid], "sam.lead", in_reviews=name == "Managed+")


GROUPED = {  # sectors small enough to share a group
    "Dental": "Healthcare",
    "Legal": "Professional services",
    "Finance": "Professional services",
    "Services": "Professional services",
    "Creative": "Professional services",
    "Construction": "Construction and engineering",
    "Engineering": "Construction and engineering",
    "Wholesale": "Retail and wholesale",
    "Retail": "Retail and wholesale",
    "Food and drink": "Food and hospitality",
    "Hospitality": "Food and hospitality",
    "Education": "Education and charity",
    "Charity": "Education and charity",
    "Logistics": "Property and logistics",
    "Property": "Property and logistics",
}
BREAK_GLASS = "Emergency access account: kept out of Conditional Access on purpose, password in the safe and alerts on."


def triage(db, ids: dict[str, int], people: dict[str, int]) -> None:
    """The findings worked on: emergency accounts accepted, new problems handed to someone, and a few notes."""
    today = datetime.now(UTC).date()
    for c in CLIENTS:
        tid = ids[c.name]
        rows = db.execute(
            "SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL ORDER BY id", (tid,)
        ).fetchall()
        for row in rows:
            rule, object_id = row["rule_key"], row["object_id"]
            if object_id == "u4" and rule in ("mfa_enforced", "admins_ca_mfa") and c.level > 50:
                until = (today + timedelta(days=45 + 9 * tid)).isoformat()
                findings.accept(db, row["id"], "priya.tech", BREAK_GLASS, until, people["priya.tech"])
            elif rule == "external_forwarding" and c.level > 40:
                findings.note(
                    db, row["id"], "Asked the client whether this is still wanted. Chasing Friday.", "alex.accounts"
                )
                findings.hand(db, row["id"], people["alex.accounts"], "sam.lead")
        urgent = [r for r in rows if r["severity"] in ("critical", "high") and r["object_id"] != "u4"]
        if urgent and tid % 3 == 0:
            findings.hand(db, urgent[0]["id"], people["priya.tech"], "sam.lead")
        if c.level > 50:
            demo_ai.allow(db, tid, "ChatGPT", "priya.tech")


def handed_on(db, visitor: int) -> None:
    """Work at different clients handed to the visitor and to Harbour IT's own people, some with a date and some in
    hand, so My work, Work by person and Coming up have something to show."""
    now = datetime.now(UTC)
    today = now.date()
    due = [(today + timedelta(days=n)).isoformat() for n in (-1, 2, 6)]
    rows = db.execute(
        "SELECT * FROM findings WHERE resolved_at IS NULL AND accepted_at IS NULL AND handed_to IS NULL"
        " AND severity <> 'info' ORDER BY rule_key, tenant_id"
    ).fetchall()
    found = {r["tenant_id"]: r for r in rows if r["tenant_id"] % 4 == 1}
    for n, row in enumerate(list(found.values())[:6]):
        findings.hand(db, row["id"], visitor, "sam.lead")
        db.execute("UPDATE findings SET handed_at = ? WHERE id = ?", (iso(4 + 9 * n), row["id"]))
        findings.do_by(db, row["id"], due[n] if n < len(due) else None)
    accounts = db.execute("SELECT id FROM users WHERE username = 'alex.accounts'").fetchone()[0]
    tenants = db.execute("SELECT * FROM tenants WHERE enabled = 1 AND archived_at IS NULL").fetchall()
    joined(db, tenants)
    states = item_states.load(db, [t["id"] for t in tenants])
    listed = [i for i in upcoming.collect(db, tenants).items if i.tenant and i.due and i.window != upcoming.NOW]
    items = {i.tenant["id"]: i for i in listed if not item_states.of(states, i)}
    for n, item in enumerate(list(items.values())[:8]):
        given = {"handed_to": (visitor, accounts)[n % 2], "handed_by": "sam.lead", "handed_at": iso(1 + n)}
        if n in (2, 3):
            given |= {"in_hand_by": ("demo", "alex.accounts")[n % 2], "in_hand_at": iso(0.5)}
        item_states.keep_item(db, states, item, **given)
    showcase = db.execute("SELECT id FROM tenants WHERE name = ?", (dd.SHOWCASE,)).fetchone()
    if showcase:
        dd.people_leaving(db, showcase[0], visitor)
    joined(db, tenants)


def joined(db, tenants) -> None:
    """Whoever has a finding has what's coming up about the same thing, as the worker sees to."""
    for t in tenants:
        jobs.join(db, t, upcoming.collect(db, [t]).items)


def microsoft_plan(db, visitor: int) -> None:
    """Part of the work for what Microsoft is switching off is planned or finished, with somebody on it."""
    tenants = db.execute("SELECT * FROM tenants WHERE enabled = 1 AND archived_at IS NULL").fetchall()
    accounts = db.execute("SELECT id FROM users WHERE username = 'alex.accounts'").fetchone()[0]
    states = item_states.load(db, [t["id"] for t in tenants])
    for change in change_plan.build(db, tenants).changes:
        for n, line in enumerate(line for line in change.on_plan if line.workable):
            if n % 3 == 2:
                continue
            status = change_plan.FINISHED if n % 6 == 4 else change_plan.PLANNED
            change_plan.set_status(db, line.tenant["id"], change.deadline.ref, status, "sam.lead")
            if n % 2 == 0 and not item_states.of(states, line.item):
                given = {"handed_to": (visitor, accounts)[n % 4 // 2], "handed_by": "sam.lead", "handed_at": iso(2)}
                item_states.keep_item(db, states, line.item, **given)


def decided(db, tid: int, period: str, at: datetime | None = None) -> None:
    """The serious problems the client's review leaves out, with why: no month is approved without."""
    review = monthly_review.build(db, store.get_tenant(db, tid), at, period=period)
    for problem in month_end.undecided(db, tid, period, review.results):
        why = "On this month's update visit. We'll tell them when it's done."
        month_end.decide(db, tid, period, problem, "alex.accounts", include=False, reason=why)


def old_decisions(db) -> None:
    """Some of what's been open for months is decided, so Old findings has more than a list to show."""
    tenants = db.execute("SELECT * FROM tenants WHERE enabled = 1 AND archived_at IS NULL").fetchall()
    people = {r["username"]: dict(r) for r in db.execute("SELECT * FROM users WHERE role <> 'client'")}
    until = (datetime.now(UTC).date() + timedelta(days=40)).isoformat()
    for by, key, choice in (
        ("sam.lead", "tenant_creation", old_findings.Choice(old_findings.OUT, "Tenant settings aren't in this plan")),
        ("priya.tech", "pending_guests", old_findings.Choice(old_findings.OUT, "They look after their own guests")),
        ("sam.lead", "stale_devices", old_findings.Choice(old_findings.HAND, who=people["priya.tech"], until=until)),
    ):
        found = old_findings.collect(db, tenants, rule_key=key).having(old_findings.NEEDS)
        with transaction(db):
            old_findings.decide(db, choice, [o for o in found if o.tenant["id"] % 3], by)


def month_end_reviews(db, ids: dict[str, int]) -> None:
    """A monthly report for every client, waiting for approval, with this month's queue part-way through."""
    db.executemany(
        "INSERT INTO contacts (tenant_id, name, email, created_at) VALUES (?, ?, ?, ?)",
        [(ids[c.name], p.name, p.address, iso(c.since)) for c in CLIENTS for p in contacts(c)],
    )
    period = month_end.current_period("Europe/London")
    for name, tier, reports, day, message in (
        ("Managed+ monthly pack", "Managed+", ["review", "evidence"], 3, "Your monthly security pack is attached."),
        ("Managed monthly report", "Managed", ["review"], 5, "Your monthly security report is attached."),
    ):
        plan = month_end.save_plan(
            db,
            {
                "name": name,
                "reports": reports,
                "include_xlsx": 0,
                "day_of_month": day,
                "hour": 8,
                "timezone": "Europe/London",
                "subject": "{client}: your {month} security report",
                "message": f"{message} Reply to this email with any questions.",
                "mode": "approval",
                "delivery": "email",
                "bcc_team": 0,
            },
            "sam.lead",
        )
        members = [ids[c.name] for c in CLIENTS if c.tier == tier]
        month_end.apply_plan(db, month_end.get_plan(db, plan), members, "sam.lead", "Europe/London")
    for n, c in enumerate(CLIENTS):
        tid = ids[c.name]
        # The website's front page shows what this client's review asks for, which the MSP's own list would replace.
        planned = [] if c.name == dd.SHOWCASE else ACTIONS[n % len(ACTIONS)]
        for title, detail, status, ahead in planned:
            month = month_end.shift_period(period, ahead)
            month_end.add_action(db, tid, title, detail, "alex.accounts", status="planned", target_month=month)
            action = month_end.actions(db, tid)[-1]
            month_end.update_action(db, action, status, month)
        if c.name in QUIET:
            decided(db, tid, period)
        if n % 3 != 2:  # the rest are still drafts nobody has opened
            who = ("priya.tech", "alex.accounts")[n % 2]
            said = COMMENTARY[0 if c.level > 78 else 1 if c.level > 50 else 2]
            month_end.start_review(db, tid, period, who)
            month_end.update_review(db, tid, period, who, reviewer=who, commentary=said)


def issued_reports(db, cfg, ids: dict[str, int]) -> None:
    """This month's reports that are done: the best looked after clients' are sent, and two wait to go out.
    Their PDFs are in each client's report history, exactly as an approval would have made them."""
    from officesentry.web import create_app

    app, period, now = create_app(cfg), month_end.current_period("Europe/London"), datetime.now(UTC)
    last_months(db, app, ids, now)
    done = [c for c in CLIENTS if c.level > 70 and c.name not in (NO_EXCHANGE, *QUIET)]
    for n, c in enumerate(done):
        tid = ids[c.name]
        month_end.start_review(db, tid, period, "alex.accounts")
        month_end.update_review(db, tid, period, "alex.accounts", reviewer="alex.accounts", commentary=COMMENTARY[0])
        decided(db, tid, period)
        files = month_end.freeze(app, db, store.get_tenant(db, tid), period, "sam.lead")
        if n >= len(done) - 2:
            continue
        # Some day this month, or today when the month has only just begun.
        at, to = iso(min(now.day - 1, 1 + n % 6) + 0.1), [p.address for p in contacts(c)]
        marks = ", ".join("?" * len(files))
        db.execute(
            f"UPDATE issued_reports SET recipients = ?, issued_at = ?, approved_at = ? WHERE id IN ({marks})",
            (", ".join(to), at, at, *files),
        )
        month_end.update_review(db, tid, period, "sam.lead", state="sent", approved_at=at, sent_at=at)
        _, link = month_end.plan_for(db, tid)
        subject = f"{c.name}: your {now:%B} security report"
        delivery.record(
            db, kind="report", email=None, subject=subject, error=None, transport="graph", trigger="manual",
            user="sam.lead", schedule_id=link["schedule_id"], tenant_id=tid, period=period, to=to,
        )  # fmt: skip
        db.execute("UPDATE email_deliveries SET created_at = ? WHERE tenant_id = ?", (at, tid))
        db.execute(
            "UPDATE email_schedules SET last_status = 'sent', last_sent_at = ?, last_period = ? WHERE id = ?",
            (at, period, link["schedule_id"]),
        )


class Then(TenantSnapshot):
    """What had been read by ``day``. The made-up answers give when things last happened by today's date, whichever day
    they're read for, so a date between then and now goes back by as long."""

    def __init__(self, conn, tenant, day: datetime):
        super().__init__(conn, tenant, as_of=day)
        self.day, self.now = day, datetime.now(UTC)

    def objects(self, collector: str, kind: str) -> list[dict] | None:
        rows = super().objects(collector, kind)
        return rows and json.loads(re.sub(r"\b\d{4}-\d\d-\d\d(?=[T\"])", self._moved, json.dumps(rows)))

    def _moved(self, found: re.Match) -> str:
        on, first, last = date.fromisoformat(found[0]), self.day.date(), self.now.date()
        return (on - (last - first)).isoformat() if first < on <= last else found[0]


def last_months(db, app, ids: dict[str, int], now: datetime) -> None:
    """Last month's report for every client taken on before it, for this month's reviews to compare with."""
    period = month_end.shift_period(month_end.current_period("Europe/London"), -1)
    for n, c in enumerate(CLIENTS):
        tid, days = ids[c.name], now.day + 21 + n % 4
        if c.since < days + 5:
            continue
        at, to = datetime.now(UTC) - timedelta(days=days), [p.address for p in contacts(c)]
        # From what had been read by then, or the client's page would say that November's review has today's figures.
        with dd.Swapped({monthly_review: {"TenantSnapshot": partial(Then, day=at)}}):
            decided(db, tid, period, at)
            files = month_end.freeze(app, db, store.get_tenant(db, tid), period, "sam.lead", now=at)
        marks = ", ".join("?" * len(files))
        db.execute(f"UPDATE issued_reports SET recipients = ? WHERE id IN ({marks})", (", ".join(to), *files))
        month_end.update_review(db, tid, period, "sam.lead", state="sent", sent_at=iso(days))


def contacts(client: Client) -> list:
    """Who gets the client's reports: whoever looks after IT, and the head of a department."""
    return [client.people[0], *[p for p in client.people if p.head and p.uid != "u1"][:1]]


ACTIONS = [
    [
        ("Turn on phishing-resistant sign-in for admins", "Two security keys per admin, ordered.", "in_progress", 0),
        ("Replace the last Windows 10 computers", "Quote sent for the replacements.", "waiting", 1),
    ],
    [("Review who can see shared mailboxes", "Walk through the list on the next call.", "planned", 1)],
    [
        ("Tidy up leavers' accounts and licences", "Done with the office manager.", "done", 0),
        ("Move the finance team to a compliant device policy", "Pilot first, then everyone.", "planned", 2),
    ],
    [],
]
COMMENTARY = (
    "A quiet month. The few items left are planned.",
    "Steady progress this month: more people now sign in with the Authenticator app and old accounts are gone. "
    "The next step is to finish the device policies.",
    "There is still a lot to do here. We have put the most urgent items first and would like to book an hour to "
    "agree dates for them.",
)


def audit_log(db, vault, ids: dict[str, int]) -> None:
    """The audit log add-on, on for the clients who pay for it, with the last six days of its activity."""
    clients = [c for c in CLIENTS if c.audit_log]
    now = datetime.now(UTC)
    auditdata.addon_on(db, vault, [ids[c.name] for c in clients], started_at=iso(6 + 23 / 24))
    demo_admin_logs.tell(db, [ids[c.name] for c in clients], now)  # before it's read
    for c in clients:
        t = {
            "name": c.name,
            "base": c.base,
            "tenant": c.tenant,
            "tld": "example",
            "people": {k: p.name for k, p in c.roles.items()},
        }
        t["forwards"] = c.level < 60
        people = sorted(p.address for p in c.staff_at(0) if p.uid != "u2")
        sites = [(slug, title, 0, 0, "Group") for slug, title, _ in SECTORS[c.sector].sites]
        with dd.Swapped({dd: {"OFFICE_SITES": sites}}):
            batches = dd.audit_records(t, people, now, random.Random(c.name))  # noqa: S311 (demo data)
        ref = f"{ids[c.name]:08x}-0000-4000-8000-000000000000"
        status, _ = auditdata.collect(db, ids[c.name], batches, now, tenant=ref)
        if status != "succeeded":
            raise RuntimeError(f"The audit log collection for {c.name} ended {status}")


def defender_approvals(db, vault, ids: dict[str, int]) -> None:
    """The Defender app: most clients with the licence have approved it, and a few still have the link."""
    asked = [c for c in CLIENTS if c.defender_app and c.name in ids and c.name != NO_EXCHANGE]
    dd.defender_approvals(db, vault, [ids[c.name] for c in asked])
    for c in asked:
        approved = c.defender_app == "approved"
        sent = min(80, c.since) if approved else 9
        db.execute(
            "UPDATE defender_approvals SET sent_by = 'priya.tech', sent_at = ?, created_at = ?, consented_at = ?,"
            " granted = CASE WHEN ? THEN granted END WHERE tenant_id = ?",
            (iso(sent), iso(sent), iso(sent - 1) if approved else None, approved, ids[c.name]),
        )


def report_design(db, ids: dict[str, int]) -> None:
    from officesentry.reports import designs

    quarterly = designs.STARTERS["quarterly"][2]
    designs.create(db, "Quarterly review", "alex.accounts", quarterly, "Three months in one, for the quarterly call")
    notes = {
        "agreed": "Signed off on the last review call. Starts after month end.",
        "proposed": "Quote sent. They want to talk about it at the next review.",
        "declined": "Not this year: budget goes on the office move.",
    }
    for n, c in enumerate(CLIENTS):
        found = projects.assess(db, store.get_tenant(db, ids[c.name])).projects
        for rec, status in zip(found, (("agreed", "proposed"), ("proposed",), (), ("declined",))[n % 4], strict=False):
            projects.set_status(db, ids[c.name], rec.project.key, status, notes[status], "alex.accounts")


def populate(db, vault, cfg=None, *, clients: list[Client] | None = None, say=lambda text: None) -> list[int]:
    """Fill a migrated database with the demo's clients and everything the MSP keeps about them."""
    from officesentry.certs import generate_certificate
    from officesentry.reports import branding

    db.execute("PRAGMA synchronous = OFF")  # nothing here outlives the container
    cid = store.create_connection(
        db, vault, "Harbour IT app", generate_certificate("demo"), client_id="11111111-2222-3333-4444-555555555555"
    )
    ids = {}
    for part, price in PRICES.items():
        db.execute(
            "INSERT OR REPLACE INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES (?, ?, ?)",
            (part, price, iso(60)),
        )
    for c in clients or CLIENTS:
        ids[c.name] = add_client(db, cid, c)
        say(f"{c.name}: {len(c.staff_at(0))} people")
    defender_approvals(db, vault, ids)
    demo_admin_logs.fill(db, list(ids.values()))
    demo_domains.fill(db, list(ids.values()))
    look = {
        "brand_name": "Harbour IT",
        "brand_accent": "#2b4a6b",
        "brand_contact": "help@harbourit.example · 0161 496 0000",
        "laptops.price": "895.00",
    }
    if (png := dd.logo_png("Harbour IT", "#2b4a6b")) and (uri := branding.logo_data_uri(png)):
        look["brand_logo"] = uri
    look |= demo_stationery.setting("Harbour IT")
    for key, value in look.items():
        db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
    if clients is None:
        store.create_tenant(db, WAITING[0], f"{WAITING[1]}demo.onmicrosoft.com", cid)
        people = staff_accounts(db)
        client_groups(db, ids)
        triage(db, ids, people)
        audit_log(db, vault, ids)
        month_end_reviews(db, ids)
        report_design(db, ids)
        if cfg is not None:
            issued_reports(db, cfg, ids)
        dd.prospect(db, datetime.now(UTC))
        demo_settings.fill(db, vault, ids)
        demo_seats.fill(db, list(ids.values()))
        for tid in list(ids.values())[1::4]:
            demo_renewals.fill(db, tid)
            demo_year_plan.fill(db, tid)
        dd.own_checks(db, list(ids.values()), "sam.lead")
    for tid in ids.values():
        precomputed.refresh(db, store.get_tenant(db, tid))
    return list(ids.values())
