"""One declaration per detail report.

A builder decorated with ``@report(...)`` is a detail report: it gets a page, a
place in the menus and the report library, XLSX, CSV and PDF downloads, a
cross-tenant rollup, a place in What changed and in the email schedule form.
Nothing else needs to change::

    @report("mfa", "MFA coverage", "Who has set up MFA, who is required to use it, ...",
            ("users", "mfa_registration"), group="identity", order=10,
            keywords="multi-factor two-factor 2fa", uses=("insurance",))
    def mfa(snap, now, report): ...

``group`` is the menu group (a key of ``GROUP_TITLES``; none puts it under
"More reports") and ``order`` its place there, spaced by 10 so a new report
slots in between. ``keywords`` are words people search the library for that
aren't in the title or description, and ``uses`` adds it to jobs in
``library.USES``. ``capability`` is for a report fewer people should open than the
rest of its group. A builder's module must be imported in ``reports/__init__.py``.

``draws_on`` is for a report put together from what other reports show (People to look at first): their keys.
Not everyone who opens it can open all of those, so its builder asks ``report.may_use(key)`` before it uses
anything that report shows (``data_reports.build``). Someone who can open none of them is refused, unless the
report is ``alone``: it has an answer of its own, and only adds to it from the others.

``quietly`` is for a report whose content is added only for somebody who can open it and everything it draws on
(Routes to admin, in People to look at first). For anybody else it's as if this version didn't have it: nothing says
it was left out, and nobody needs its area to open the report or be sent it. An email is one file for everybody who
gets it, so it never has that part (``data_reports.emailed``). Its data sources come with it, so they aren't declared
again.

``part_of`` is for a report that belongs on another one's page (Risk detections on Risky users). It has no entry of its
own in the menus: that report's page shows it under ``heading``, after its own tables, and so do a download and an API
answer that ask for its parts. Nothing gets a part without asking (``data_reports.build`` never adds one). It keeps its
key everywhere a key is stored or checked (a client's portal, an email, a report design), and each reader's access to
it is asked by that key, so nobody sees more or less because two reports were joined. ``tables`` names its tables, for
a link that has to know whose a table is without building anything. Both must be in one group with one capability
(``check_parts``).

``compared=False`` is for a report of events, histories or figures that move by themselves: every table in it is
``Section(compare=False)``, so What changed doesn't build it a second time as it stood at the start of the period.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

# Menu groups, in menu order.
GROUP_TITLES: tuple[tuple[str, str], ...] = (
    ("identity", "Identity and access"),
    ("email", "Email"),
    ("files", "Files and Teams"),
    ("devices", "Devices and apps"),
    ("tenant", "Tenant and licences"),
)

# The order ``REPORTS`` lists these reports in, which What changed follows within each area. It predates
# declarations; a report that isn't listed comes after these, in menu order, so new reports leave it alone.
LISTED_ORDER: tuple[str, ...] = (
    "mailboxes",
    "inbox-rules",
    "mailbox-permissions",
    "shared-mailboxes",
    "mailbox-size",
    "legacy-auth",
    "mailbox-holds",
    "admin-activity",
    "apps",
    "conditional-access",
    "tenant-settings",
    "domains",
    "guests",
    "deleted-items",
    "groups",
    "group-membership",
    "devices",
    "hybrid",
    "mfa",
    "auth-methods",
    "admins",
    "subscriptions",
    "licences",
    "usage",
    "licence-rightsizing",
    "inactive",
    "sign-ins",
    "risky-users",
    "secure-score",
    "sharepoint",
    "sharepoint-storage",
    "onedrive",
    "shared-files",
)


@dataclass(frozen=True)
class Declaration:
    key: str
    title: str
    description: str
    collectors: tuple[str, ...]
    builder: Callable
    group: str | None
    order: int
    uses: tuple[str, ...]
    keywords: str
    # An add-on's report, or Azure's: (conn, tenant or None) -> whether it's there for that tenant (or, without
    # one, at all). None for every other report, which is always there.
    shown: Callable | None = None
    # The capability (permissions.py) it needs instead of its menu group's, for a report fewer people should open.
    capability: str = ""
    draws_on: tuple[str, ...] = ()  # the reports whose content this one repeats; see the module docstring
    quietly: tuple[str, ...] = ()  # those it says nothing about to whoever can't open them; see the module docstring
    compared: bool = True  # False: none of its tables is compared in What changed; see the module docstring
    # With ``shown``: what has to be on for the report to be there, as it reads in the middle of a sentence.
    comes_from: str = ""
    alone: bool = False  # with ``draws_on``: worth opening without any of them; see the module docstring
    part_of: str = ""  # the report whose page shows this one; see the module docstring
    heading: str = ""  # with ``part_of``: what it's called there
    tables: tuple[str, ...] = ()  # with ``part_of``: the titles of its tables


@dataclass
class ReportGroup:
    key: str
    title: str
    reports: list[tuple[str, str, str]]  # (report key, title, description)


DECLARED: dict[str, Declaration] = {}
# Read by the rest of the app; rebuilt in place as reports are declared, so imports of them stay current.
REPORTS: dict[str, tuple[str, str, tuple[str, ...], Callable]] = {}  # key: (title, description, collectors, builder)
GROUPS: list[tuple[str, str, tuple[str, ...]]] = []  # (group key, title, report keys in menu order)
KEYWORDS: dict[str, str] = {}  # report key: extra search words for the library


def report(
    key: str,
    title: str,
    description: str,
    collectors: tuple[str, ...],
    *,
    group: str | None = None,
    order: int = 0,
    uses: tuple[str, ...] = (),
    keywords: str = "",
    shown: Callable | None = None,
    capability: str = "",
    draws_on: tuple[str, ...] = (),
    quietly: tuple[str, ...] = (),
    compared: bool = True,
    comes_from: str = "",
    alone: bool = False,
    part_of: str = "",
    heading: str = "",
    tables: tuple[str, ...] = (),
):
    """Declare a detail report; see the module docstring."""
    if group is not None and group not in dict(GROUP_TITLES):
        raise ValueError(f"Report {key!r} names an unknown menu group {group!r}")
    if alone and not draws_on:
        raise ValueError(f"Report {key!r} is alone, but draws on no other report")
    if bool(part_of) != bool(heading and tables):
        raise ValueError(f"Report {key!r} needs part_of, heading and tables together, or none of them")

    def decorator(builder):
        if key in DECLARED:
            raise ValueError(f"Report {key!r} is declared twice")
        DECLARED[key] = Declaration(
            key,
            title,
            description,
            tuple(collectors),
            builder,
            group,
            order,
            tuple(uses),
            keywords,
            shown,
            capability,
            tuple(draws_on),
            tuple(quietly),
            compared,
            comes_from,
            alone,
            part_of,
            heading,
            tuple(tables),
        )
        _rebuild()
        return builder

    return decorator


def _menu_position(d: Declaration) -> tuple[int, int]:
    groups = [g for g, _ in GROUP_TITLES]
    return (groups.index(d.group) if d.group else len(groups), d.order)


def _rebuild() -> None:
    listed = {k: i for i, k in enumerate(LISTED_ORDER)}
    ordered = sorted(DECLARED.values(), key=lambda d: (listed.get(d.key, len(listed)), _menu_position(d)))
    REPORTS.clear()
    REPORTS.update((d.key, (d.title, d.description, d.collectors, d.builder)) for d in ordered)
    GROUPS[:] = [
        (g, title, tuple(d.key for d in sorted(DECLARED.values(), key=_menu_position) if d.group == g))
        for g, title in GROUP_TITLES
    ]
    KEYWORDS.clear()
    KEYWORDS.update((d.key, d.keywords) for d in DECLARED.values() if d.keywords)


# -- Reports shown on another one's page ---------------------------------------------------


def parts_of(key: str) -> tuple[str, ...]:
    """The reports shown on ``key``'s page after its own tables, in order."""
    return tuple(d.key for d in sorted(DECLARED.values(), key=lambda d: d.order) if d.part_of == key)


def main_of(key: str) -> str:
    """The report whose page shows ``key``: itself, unless it's a part."""
    return (DECLARED[key].part_of if key in DECLARED else "") or key


def family(key: str) -> tuple[str, ...]:
    """The report whose page shows ``key``, then every part of it."""
    main = main_of(key)
    return (main, *parts_of(main))


def owner_of(key: str, table: str) -> str:
    """The report a table (by its slug) on ``key``'s page belongs to: one of its parts, else ``key``."""
    from .views import slug

    return next((p for p in parts_of(key) if table in map(slug, DECLARED[p].tables)), key)


def listed_as(key: str, hide: frozenset[str] = frozenset()) -> str:
    """The entry ``key`` is found under: the report it's part of, or itself where that one is in ``hide`` (a client
    whose portal shows only the part)."""
    main = main_of(key)
    return key if main in hide else main


def with_parts(description: str, keys) -> str:
    """A report's description, with the parts its reader also gets named at the end."""
    names = [DECLARED[k].heading for k in keys]
    if not names:
        return description
    names = [names[0], *(n[:1].lower() + n[1:] for n in names[1:])]
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return f"{description} Also here: {listed[:1].lower()}{listed[1:]}."


def check_parts() -> None:
    """Refuse a part that not everyone who opens its report could open, or the other way round: joining them would
    change who sees what. Run once every report is declared."""
    for d in DECLARED.values():
        if not d.part_of:
            continue
        main = DECLARED.get(d.part_of)
        if main is None or main.part_of:
            raise ValueError(f"Report {d.key!r} is part of {d.part_of!r}, which isn't a report of its own")
        for name in ("group", "capability", "shown", "draws_on", "quietly"):
            if getattr(d, name) != getattr(main, name):
                raise ValueError(f"Report {d.key!r} is part of {main.key!r}, but differs from it in {name}")


def declared_uses() -> dict[str, list[str]]:
    """Job key: report keys that name it in ``uses``, in menu order."""
    out: dict[str, list[str]] = {}
    for d in sorted(DECLARED.values(), key=_menu_position):
        for use in d.uses:
            out.setdefault(use, []).append(d.key)
    return out


def hidden(conn, tenant=None) -> frozenset[str]:
    """The reports that aren't there for ``tenant`` (without one: anywhere): an add-on's report, or Azure's,
    while that's off, or isn't on for that tenant. Menus, the library, rollups and schedules leave them out."""
    return frozenset(d.key for d in DECLARED.values() if d.shown is not None and not d.shown(conn, tenant))


def grouped(hide: frozenset[str] = frozenset(), parts: bool = False) -> list[ReportGroup]:
    """Every detail report, once, under its menu group, but those in ``hide`` (``hidden()``) and the parts of
    another one that's listed. ``parts`` lists those too, each after its report, for a page where they're chosen one by
    one (an email, a client's portal). Read at call time so new reports appear."""
    seen: set[str] = set(hide) | {k for k in DECLARED if not parts and listed_as(k, hide) != k}

    def describe(key: str) -> str:
        named = () if parts else (k for k in parts_of(key) if k not in hide)
        return with_parts(REPORTS[key][1], named)

    groups = []
    for key, title, keys in GROUPS:
        items = [(k, REPORTS[k][0], describe(k)) for k in keys if k in REPORTS and k not in seen]
        seen.update(k for k, _, _ in items)
        if items:
            groups.append(ReportGroup(key, title, items))
    rest = [(k, v[0], describe(k)) for k, v in REPORTS.items() if k not in seen]
    if rest:
        groups.append(ReportGroup("more", "More reports", rest))
    return groups
