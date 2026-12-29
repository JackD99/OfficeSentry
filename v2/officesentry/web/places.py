"""The menu's places with more than one page, and the pages in each: what needs somebody now, what to plan (what's
coming and what goes to clients), and the reports.

``PLACES`` is the one list. The menu has an entry for each place, which keeps it short, and every page in one shows
links to the others at its top (both in ``base.html``). The shortcuts and the jump box take their names from here too.
So a place or a page is renamed, moved to another place or put in another order here and nowhere else. The home pages'
own names are in ``home.HOMES``.

Pages that answer one question share a link (``View.tab``): Planning has what's coming up, what to propose, what to send
and the seats to bill. Each keeps its own address, name and rules, and is a choice at the top of the others
(``choices``, drawn by ``_places.html``).

No page lost its address or its rules when they were put together: a page is only named to somebody who may open it,
and a place with none of them isn't in the menu. A place opens on the person's home page when it has it, or on the
first page they may open.

A page can say how much is waiting on it (``waiting``), in the figure that page gives itself. It's counted from what's
stored and never makes a page wait: where some client's rows are out of date there's no number, rather than one that's
too small, and the worker is asked for them so there's one next time.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from flask import g, request, url_for

from .. import home
from . import home as home_pages
from . import my_work, old_findings, projects, renewals, reporting
from .access import can_open, is_staff
from .one_company import one_company


@dataclass(frozen=True)
class View:
    """One page of a place: its endpoint and name, the paths under it, and the letter that opens it after "g"."""

    endpoint: str
    title: str
    under: tuple[str, ...]
    go: str = ""
    shown: Callable[[], bool] | None = None  # beyond what the route itself needs
    waiting: Callable[[], tuple[int, str] | None] | None = None  # how many, and of what in words
    unless: tuple[str, ...] = ()  # paths under it that belong elsewhere
    tab: str = ""  # the link it shares with the pages beside it; "" when it has its own
    choice: str = ""  # what it's called among them

    @property
    def link(self) -> str:
        return self.tab or self.title

    def opens(self) -> bool:
        return can_open(self.endpoint) and (self.shown is None or self.shown())

    def has(self, path: str) -> bool:
        def below(prefixes) -> bool:
            return any(path == p or path.startswith(p + "/") for p in prefixes)

        return below(self.under) and not below(self.unless)


@dataclass(frozen=True)
class Place:
    title: str  # "": it goes by the name of its first page
    icon: str
    views: tuple[View, ...]
    deep: bool = True  # the links show on every page under these, not only on the pages themselves


def _opens_on(key: str) -> Callable[[], bool]:
    return lambda: home_pages.home_key(g.user) == key


def _for_clients() -> bool:
    """Pages for selling work to several clients. For one company, its own page has the work that's worth doing."""
    return not one_company()


COMING, PROPOSE, SEND = "Coming up", home.HOMES[home.CLIENTS][0], "To send"

PLACES = (
    Place(
        "",  # Today, or Helpdesk for whoever starts there
        "home",
        (
            View(
                "home.today",
                home.HOMES[home.TODAY][0],
                ("/today",),
                shown=lambda: home.TODAY in home_pages.open_to(g.user),
            ),
            View("home.helpdesk", "Helpdesk", ("/helpdesk",), shown=_opens_on(home.HELPDESK)),
            View(
                "my_work.index",
                "My work",
                ("/my-work",),
                "y",
                shown=lambda: my_work.open_to(g.user),
                waiting=my_work.waiting,
            ),
            View("old_findings.index", "Old findings", ("/across/old-findings",), waiting=old_findings.waiting),
            View("across.changes", "What changed", ("/changes",), "w"),
        ),
    ),
    Place(
        "Planning",  # what's coming, what to propose, what to send, and what to bill
        "calendar",
        (
            View("upcoming.index", COMING, ("/upcoming",), "u", tab=COMING, choice="Everything"),
            View(
                "renewals.index",
                "Renewals to prepare",
                ("/renewals",),
                waiting=renewals.waiting,
                tab=COMING,
                choice="Renewals",
            ),
            View(
                "change_plan.index",
                "Microsoft's changes",
                ("/microsoft-changes",),
                tab=COMING,
                choice="Microsoft's changes",
            ),
            View(
                "home.clients",
                home.HOMES[home.CLIENTS][0],
                ("/clients",),
                shown=_for_clients,
                tab=PROPOSE,
                choice="By client",
            ),
            View(
                "projects.index",
                "Projects",
                ("/projects",),
                "p",
                _for_clients,
                projects.waiting,
                tab=PROPOSE,
                choice="By project",
            ),
            View("email.overview", SEND, ("/emails",), "e", tab=SEND, choice="Everything that's sent"),
            View(
                "reporting.index",
                "Reviews",
                ("/reporting",),
                "m",
                waiting=reporting.waiting,
                unless=("/reporting/designs",),  # custom reports are Reports
                tab=SEND,
                choice="Reviews to approve",
            ),
            View("seats.index", "Seats to bill", ("/seats",), "b", _for_clients),
        ),
    ),
    Place(
        "Reports",
        "library",
        (
            # Reports lists the custom ones too.
            View("reports.overview", "Reports", ("/reports", "/reporting/designs"), "r"),
            View("specific.index", "Report library", ("/library", "/across/library"), "l"),
        ),
        deep=False,  # a report has its own way back
    ),
)


@dataclass
class Open:
    """A place as the person signed in has it."""

    title: str
    icon: str
    views: list[View]
    here: View | None = None  # the page that's open, when it's one of these
    home: View | None = None  # their home page, when it's one of these
    deep: bool = True

    @property
    def tabs(self) -> dict[str, list[View]]:
        """The pages by the link they're under, in order."""
        out: dict[str, list[View]] = {}
        for v in self.views:
            out.setdefault(v.link, []).append(v)
        return out

    @property
    def reports(self) -> bool:  # after the clients in the menu; the lists of work come before them
        return self.icon == "library"

    @property
    def endpoint(self) -> str:
        return (self.home or self.views[0]).endpoint

    @property
    def href(self) -> str:
        return url_for(self.endpoint)


@dataclass
class Link:
    title: str
    href: str
    on: bool
    count: int = 0
    words: str = ""


def _count(views: list[View]) -> tuple[int, str]:
    """What's waiting on the first of these pages that counts anything, in that page's own words."""
    for v in views:
        if v.waiting:
            return v.waiting() or (0, "")
    return 0, ""


@dataclass
class Mine:
    places: list[Open] = field(default_factory=list)

    @property
    def here(self) -> Open | None:
        return next((p for p in self.places if p.here), None)

    def links(self) -> list[Link]:
        """The pages of the place that's open, with what's waiting on each. None when there's only one."""
        place = self.here
        if place is None or len(place.tabs) < 2:
            return []
        if not place.deep and request.endpoint != place.here.endpoint:
            return []
        out = []
        for name, views in place.tabs.items():
            opens = place.home if place.home in views else views[0]
            out.append(Link(name, url_for(opens.endpoint), place.here in views, *_count(views)))
        return out

    def choices(self) -> list[Link]:
        """The pages that share the link of the one that's open. None when it has the link to itself."""
        place = self.here
        views = place.tabs[place.here.link] if place else []
        if len(views) < 2:
            return []
        return [Link(v.choice, url_for(v.endpoint), v is place.here, *_count([v])) for v in views]

    def keys(self) -> list[View]:
        """The pages with a letter of their own, for the list of shortcuts."""
        return [v for p in self.places for v in p.views if v.go]


def mine() -> Mine:
    """The places the person signed in has. Worked out once a request."""
    if "places" not in g:
        g.places = _mine() if g.get("user") and is_staff() else Mine()
    return g.places


def _mine() -> Mine:
    start = home_pages.home_key(g.user)
    out = []
    for place in PLACES:
        views = [v for v in place.views if v.opens()]
        if not views:
            continue
        # One page isn't a place to look through: it goes by its own name, or by the link its pages share.
        links = list(dict.fromkeys(v.link for v in views))
        title = place.title if place.title and len(links) > 1 else views[0].title if len(views) == 1 else links[0]
        here = next((v for v in views if v.has(request.path)), None)
        own = next((v for v in views if v.endpoint == f"home.{start}"), None)
        out.append(Open(title, place.icon, views, here, own, place.deep))
    return Mine(out)


def title_of(endpoint: str) -> str:
    return next(v.title for p in PLACES for v in p.views if v.endpoint == endpoint)
