"""The public demo's tours. Three follow a real job from start to finish (an engineer's Monday morning, getting
ready for a client meeting, a month end), and a shorter one is for whoever has to check that Office Sentry is safe.

The demo's first page offers them. Each is some of the portal's own pages in order, with a sentence or two about
each that leads to the next, and a bar to move on, go back or leave (``_demo_tour.html``). Which stop a visitor is at
is only in their browser's cookie, and a visitor who wanders off keeps the bar, which takes them back.

Nothing here opens a page a visitor couldn't open already, and there are no tours off the demo. A stop can only take
access away: at one that is ``as_client``, the visitor sees what a client's own people do (``seen_as``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from flask import Blueprint, abort, current_app, g, redirect, request, url_for

from . import public_demo
from .access import is_staff, login_required, visible_tenants
from .reporting import period_now

bp = Blueprint("demo_tours", __name__)

COOKIE = "officesentry_tour"
# The client the tours look at: the one the website's front page is about, whose administrator has no MFA.
CLIENT = "Fabrikam Dental Group"
CHECK = "admin_mfa"
OVER = "Northwind Traders"  # has more people than were agreed, for the month end's bill (scripts/demo_msp.py)
ASKED = "who can open someone else's mailbox"


def _client(name: str = CLIENT) -> int | None:
    tenants = [t for t in visible_tenants(g.db, g.user) if t["consented_at"]]
    return next((t["id"] for t in tenants if t["name"] == name), tenants[0]["id"] if tenants else None)


def _finding(tenant_id: int):
    return g.db.execute(
        "SELECT id, object_id FROM findings WHERE tenant_id = ? AND rule_key = ? AND severity = 'critical'"
        " AND resolved_at IS NULL ORDER BY id LIMIT 1",
        (tenant_id, CHECK),
    ).fetchone()


def _of_client(page: Callable[[int], str], name: str = CLIENT) -> Callable[[], str]:
    """A page of the tours' client, or the client list when the demo has none."""

    def href() -> str:
        tenant_id = _client(name)
        return page(tenant_id) if tenant_id else url_for("tenants.dashboard")

    return href


def _finding_page(tenant_id: int) -> str:
    if found := _finding(tenant_id):
        return url_for("reports.finding", tenant_id=tenant_id, finding_id=found["id"])
    return url_for("reports.tenant_findings", tenant_id=tenant_id)


def _person_page(tenant_id: int) -> str:
    if found := _finding(tenant_id):
        return url_for("people.person", tenant_id=tenant_id, user_id=found["object_id"])
    return url_for("people.people", tenant_id=tenant_id)


@dataclass(frozen=True)
class Stop:
    title: str
    text: str
    href: Callable[[], str]
    jump: tuple[str, str] | None = None  # where to look on a long page: the link's words and the id it goes to
    as_client: bool = False  # seen as the client's own people see it, until the visitor moves on (``seen_as``)


@dataclass(frozen=True)
class Tour:
    name: str
    about: str
    icon: str
    after: tuple[str, str]  # what to read next, on the website: its words and its path there
    stops: tuple[Stop, ...]


INSTALL = ("Install guide", "/docs/quick-start/")
TOURS = {
    "engineer": Tour(
        "Monday morning",
        "An engineer's day, from what broke to what's fixed",
        "settings",
        INSTALL,
        (
            Stop(
                "What needs you today",
                "Every client was read overnight, so you start with one list: what's new, what failed and what's "
                "running out. Fabrikam Dental Group is on it, so open that one.",
                lambda: url_for("home.today"),
            ),
            Stop(
                "One client at a glance",
                "Its grade and the reason for it, the figures that moved and what to fix, worst first. At the top is "
                "an administrator with no MFA.",
                _of_client(lambda t: url_for("tenants.tenant", tenant_id=t)),
            ),
            Stop(
                "The problem, with its evidence",
                "What Microsoft says about the account, why it matters and how to fix it. Office Sentry only reads, "
                "so the fix is yours to make. Before you make it, find out whose account it is.",
                _of_client(_finding_page),
                ("See the finding", "finding-sheet"),
            ),
            Stop(
                "Everything about that account",
                "Its sign-ins, roles, groups and licences on one page, without going from one admin centre to "
                "another. If one client has an account like this, others may too.",
                _of_client(_person_page),
            ),
            Stop(
                "The same question at every client",
                "MFA at all your clients, side by side. Any report opens this way, so one problem becomes one job "
                "instead of a surprise each month. The jobs have to go somewhere.",
                lambda: url_for("across.rollup", key="mfa"),
            ),
            Stop(
                "The jobs that are yours",
                "What's been handed to you, at every client, with the dates it's due. A job stays until it's done. "
                "Then somebody rings with a question.",
                lambda: url_for("my_work.index"),
            ),
            Stop(
                "An answer while they're on the phone",
                "Search for a report in the words they used. This one asks who can open someone else's mailbox. "
                "That leaves one thing to check: whether last month's fixes held.",
                lambda: url_for("reports.overview", q=ASKED),
            ),
            Stop(
                "What changed, and where",
                "Two dates compared at every client: what's new, what was fixed and which figures moved.",
                lambda: url_for("across.changes"),
            ),
        ),
    ),
    "owner": Tour(
        "Before a client meeting",
        "What to say, what to propose and what they see",
        "price",
        INSTALL,
        (
            Stop(
                "Every client on one page",
                "Your whole client list, highest risk first, read from Microsoft overnight. You're seeing Fabrikam "
                "Dental Group this week. Start with what's happened since you last spoke.",
                lambda: url_for("tenants.dashboard"),
            ),
            Stop(
                "What's changed there",
                "People, licences, settings and problems, now and a month ago. It's the first five minutes of the "
                "meeting. They'll also ask how they're doing.",
                _of_client(lambda t: url_for("across.tenant_changes", tenant_id=t)),
            ),
            Stop(
                "Their grade, and why",
                "One letter, the reason for it and what would move it up. All of it can be explained to somebody who "
                "doesn't work in IT. The review they get each month says the same.",
                _of_client(lambda t: url_for("grade.page", tenant_id=t)),
            ),
            Stop(
                "The review they read",
                "It goes out under your own name and logo, by email or as a PDF, and opens with what matters most. "
                "Next comes the question an insurer has probably asked them.",
                _of_client(lambda t: url_for("reports.tenant_report", tenant_id=t)),
            ),
            Stop(
                "Are they ready for Cyber Essentials?",
                "Each control judged from their Microsoft 365 data, what to fix first and what they'd have to show "
                "you. There are packs for insurance and other standards too. The gaps are work to propose.",
                _of_client(lambda t: url_for("evidence.scheme_page", tenant_id=t, scheme="cyber-essentials")),
            ),
            Stop(
                "Work worth quoting for",
                "Their problems grouped into projects, with the reasons and a rough number of hours. They won't do "
                "it all at once, so the next page spreads it out.",
                _of_client(lambda t: url_for("projects.tenant", tenant_id=t)),
            ),
            Stop(
                "A plan for their year",
                "Projects and renewals, quarter by quarter, with what they come to. Only your team sees this page, "
                "and the client gets a version of their own. So what do they see when they sign in?",
                _of_client(lambda t: url_for("year_plan.client", tenant_id=t)),
            ),
            Stop(
                "What the client sees",
                "Now you're looking as somebody at Fabrikam Dental Group. They get their own review and the reports "
                "you picked, and nothing about your other clients. Open anything here.",
                _of_client(lambda t: url_for("tenants.tenant", tenant_id=t)),
                as_client=True,
            ),
        ),
    ),
    "month-end": Tour(
        "A month end",
        "Reviews checked, emails ready and seats counted",
        "calendar",
        INSTALL,
        (
            Stop(
                "Reviews waiting for you",
                "Each client's monthly review is written for you. This is where you see which ones still need a "
                "look, and what's new in each. Take Fabrikam Dental Group's.",
                lambda: url_for("reporting.queue", period=period_now()),
            ),
            Stop(
                "One client's month",
                "What's new since the last report, what the client will read, who gets it and who approves it. "
                "Something there you'd want to check first? Look behind it.",
                _of_client(lambda t: url_for("reporting.review", period=period_now(), tenant_id=t)),
            ),
            Stop(
                "The evidence and the wording",
                "Each problem with what it's based on. Leave one out, say why, or put it in your own words. Then "
                "read it the way they will.",
                _of_client(lambda t: url_for("reporting.evidence", period=period_now(), tenant_id=t)),
            ),
            Stop(
                "The finished report",
                "Your name, your logo, your words. Nothing reaches the client until somebody approves it, and then "
                "it has to get to them.",
                _of_client(lambda t: url_for("reports.tenant_report", tenant_id=t)),
            ),
            Stop(
                "What goes out, and to whom",
                "Every email to a client or to your team, when it goes and how to stop it. That's the "
                "reviews. Now the bill.",
                lambda: url_for("email.overview"),
            ),
            Stop(
                "Seats to bill",
                "The people and computers at each client, beside the number you agreed. The ones with more than that "
                "are the ones to open.",
                lambda: url_for("seats.index"),
            ),
            Stop(
                "Why the number is what it is",
                "Northwind Traders has more than was agreed. Everyone who's counted is listed, and everyone who "
                "isn't, so you can answer if they ask. One more thing before the month is over: what to raise.",
                _of_client(lambda t: url_for("seats.client", tenant_id=t), OVER),
            ),
            Stop(
                "What to raise next",
                "What has lapsed or renews soon, licences nobody uses and projects to propose, for every client. "
                "That's next month's calls.",
                lambda: url_for("home.clients"),
            ),
        ),
    ),
    "safety": Tour(
        "I'm checking it's safe",
        "What it can read, and who can see it",
        "shield",
        ("Security model", "/docs/security/"),
        (
            Stop(
                "What it's allowed to read",
                "Every permission is listed on this page with its reason, and is used only to read. Microsoft's "
                "permission to list files would also allow opening them, which Office Sentry never does.",
                lambda: url_for("admin.connections"),
                ("See every permission", "permissions"),
            ),
            Stop(
                "Who can see and do what",
                "Everyone gets a role, on every client or only the ones you choose. You can add or take away single "
                "rights for one person.",
                lambda: url_for("roles.index"),
            ),
            Stop(
                "Who did what",
                "Sign-ins, downloads and changes in Office Sentry are written down, with who and when.",
                lambda: url_for("activity.index"),
            ),
            Stop(
                "If the server is lost",
                "Backups are made every night. They can be kept in cloud storage too, encrypted before they leave the "
                "server, and a copy is opened now and then to prove it works.",
                lambda: url_for("backups.index"),
            ),
        ),
    ),
}


@dataclass(frozen=True)
class Place:
    """Where a visitor is on a tour, for ``_demo_tour.html``."""

    key: str
    tour: Tour
    number: int  # from 1
    here: bool  # whether this page is the stop's own, rather than one they wandered off to
    after: str  # the website's page to read next, at the last stop

    @property
    def stop(self) -> Stop:
        return self.tour.stops[self.number - 1]

    @property
    def following(self) -> Stop | None:
        return self.tour.stops[self.number] if self.number < len(self.tour.stops) else None


def _stop(key: str, number: str | int) -> Stop | None:
    tour = TOURS.get(key)
    return tour.stops[int(number) - 1] if tour and str(number) in map(str, range(1, len(tour.stops) + 1)) else None


def _at() -> tuple[str, str, Stop] | None:
    """The stop this visitor's browser says they're at, if it's one there is (a cookie can say anything)."""
    if not g.get("public_demo") or not g.get("user"):
        return None
    key, _, number = request.cookies.get(COOKIE, "").partition(".")
    stop = _stop(key, number)
    return (key, number, stop) if stop else None


def seen_as() -> int | None:
    """The client whose people this visitor is looking as, at a stop that shows what they see. Which client is
    never the browser's to say. ``client_portal.preview_gate`` takes it from here and does the rest, so it can only
    narrow what a visitor sees."""
    at = _at()
    return _client() if at and at[2].as_client and is_staff() else None


def place() -> Place | None:
    """Where this visitor is on a tour, if they're on one."""
    if (at := _at()) is None:
        return None
    key, number, stop = at
    tour, website = TOURS[key], public_demo.link().rstrip("/")
    last = int(number) == len(tour.stops)
    here = request.path == urlsplit(stop.href()).path
    return Place(key, tour, int(number), here, website + tour.after[1] if website and last else "")


def offered() -> dict[str, Tour]:
    """The tours, on the demo's first page, for a visitor who isn't on one."""
    return TOURS if g.get("public_demo") and request.endpoint == "tenants.dashboard" and not place() else {}


@bp.get("/demo/tours/<tour>/<int:stop>")
@login_required
def go(tour: str, stop: int):
    """Go to a stop of a tour. Only this browser remembers it, until it closes."""
    if not g.get("public_demo") or (to := _stop(tour, stop)) is None:
        abort(404)
    resp = redirect(to.href())
    resp.set_cookie(
        COOKIE,
        f"{tour}.{stop}",
        samesite="Lax",
        secure=current_app.config["SESSION_COOKIE_SECURE"],
        httponly=True,
    )
    return resp


@bp.get("/demo/tours/leave")
@login_required
def leave():
    if not g.get("public_demo"):
        abort(404)
    resp = redirect(url_for("tenants.dashboard"))
    resp.delete_cookie(COOKIE)
    return resp
