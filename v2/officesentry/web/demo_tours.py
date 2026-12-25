"""Three short tours of the public demo, for a visitor with five minutes: one for whoever owns an MSP, one for its
engineers and one for whoever has to check that Office Sentry is safe.

The demo's first page offers them. Each is a few of the portal's own pages in order, with a sentence or two about
each and a bar to move on, go back or leave (``_demo_tour.html``). Which stop a visitor is at is only in their
browser's cookie, and a visitor who wanders off keeps the bar, which takes them back.

Nothing here opens a page a visitor couldn't open already, and there are no tours off the demo.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from flask import Blueprint, abort, current_app, g, redirect, request, url_for

from . import public_demo
from .access import login_required, visible_tenants

bp = Blueprint("demo_tours", __name__)

COOKIE = "officesentry_tour"
# The client the tours look at: the one the website's front page is about, whose administrator has no MFA.
CLIENT = "Fabrikam Dental Group"
CHECK = "admin_mfa"


def _client() -> int | None:
    tenants = [t for t in visible_tenants(g.db, g.user) if t["consented_at"]]
    return next((t["id"] for t in tenants if t["name"] == CLIENT), tenants[0]["id"] if tenants else None)


def _finding(tenant_id: int):
    return g.db.execute(
        "SELECT id, object_id FROM findings WHERE tenant_id = ? AND rule_key = ? AND severity = 'critical'"
        " AND resolved_at IS NULL ORDER BY id LIMIT 1",
        (tenant_id, CHECK),
    ).fetchone()


def _of_client(page: Callable[[int], str]) -> Callable[[], str]:
    """A page of the tours' client, or the client list when the demo has none."""

    def href() -> str:
        tenant_id = _client()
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


@dataclass(frozen=True)
class Tour:
    name: str
    about: str
    icon: str
    after: tuple[str, str]  # what to read next, on the website: its words and its path there
    stops: tuple[Stop, ...]


INSTALL = ("Install guide", "/docs/quick-start/")
TOURS = {
    "owner": Tour(
        "I own an MSP",
        "What clients read, and what it's worth",
        "price",
        INSTALL,
        (
            Stop(
                "Every client on one page",
                "Your whole client list, highest risk first, read from Microsoft overnight. Each line shows what "
                "needs fixing, how many people have MFA and what unused licences cost.",
                lambda: url_for("tenants.dashboard"),
            ),
            Stop(
                "What your client reads",
                "The monthly review, under your own name and logo. It opens with what matters most, then the detail. "
                "It can go out by email or as a PDF.",
                _of_client(lambda t: url_for("reports.tenant_report", tenant_id=t)),
            ),
            Stop(
                "Work worth quoting for",
                "Problems at each client, grouped into projects you could propose, with the reasons and a rough "
                "number of hours.",
                lambda: url_for("projects.index"),
            ),
            Stop(
                "Renewals and wasted licences",
                "What each client pays for and doesn't use, what renews soon, and which monthly reports still need "
                "approving.",
                lambda: url_for("home.clients"),
            ),
        ),
    ),
    "engineer": Tour(
        "I fix things",
        "From today's list to the account behind it",
        "settings",
        INSTALL,
        (
            Stop(
                "What needs you today",
                "New problems, collections that failed and dates running out, across every client. Each line opens "
                "what it's about.",
                lambda: url_for("home.today"),
            ),
            Stop(
                "One problem, with its evidence",
                "An administrator with no MFA: what Microsoft says about the account, why it matters and how to fix "
                "it. Office Sentry only reads, so the fix is yours to make.",
                _of_client(_finding_page),
                ("See the finding", "finding-sheet"),
            ),
            Stop(
                "Everything about that account",
                "The same account's sign-ins, roles, groups and licences on one page, without going from one admin "
                "centre to another.",
                _of_client(_person_page),
            ),
            Stop(
                "What changed, and where",
                "Two dates compared at every client: what's new, what was fixed and which figures moved.",
                lambda: url_for("across.changes"),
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


def place() -> Place | None:
    """The stop this visitor's browser says they're at, if it's one there is (a cookie can say anything)."""
    if not g.get("public_demo") or not g.get("user"):
        return None
    key, _, number = request.cookies.get(COOKIE, "").partition(".")
    stop = _stop(key, number)
    if stop is None:
        return None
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
