"""One declaration per detail report.

A builder decorated with ``@report(...)`` is a detail report: it gets a page, a
place in the menus and the report library, XLSX, CSV and PDF downloads, a
cross-tenant rollup, a place in What changed and in the email schedule form.
Nothing else needs to change::

    @report("mfa", "MFA coverage", "Who has set up MFA, who is required to use it, ...",
            ("users", "mfa_registration"), group="identity", order=10,
            keywords="multi-factor two-factor 2fa", uses=("insurance",))
    def mfa(snap, now, report): ...

``group`` is the report's area (a key of ``GROUP_TITLES``), which decides who can open it
(``permissions.AREA_CAPABILITY``), and ``order`` its place in that area's list, spaced by 10. Where it's *shown* is
``SECTIONS`` below: the short groups of every menu and list, which take reports from more than one area. Add a new
report's key there; one that's missing shows under "More reports", and ``tests/test_report_groups.py`` says so.
``keywords`` are words people search the library for that aren't in the title or description, and ``uses`` adds it to
jobs in ``library.USES``. ``capability`` is for a report fewer people should open than the
rest of its group. A builder's module must be imported in ``reports/__init__.py``.

``draws_on`` is for a report put together from what other reports show (People to look at first): their keys.
Not everyone who opens it can open all of those, so its builder asks ``report.may_use(key)`` before it uses
anything that report shows (``data_reports.build``). Someone who can open none of them is refused, unless the
report is ``alone``: it has an answer of its own, and only adds to it from the others.

``unsent`` names those of ``draws_on`` whose content is only in tables no email has (``Section(private=True)``).
The page and its downloads still ask for them, but nobody needs their areas to be sent the report.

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

``@source(...)`` declares rows only the report library reads (``specific/``): a table put together from what several
reports show, say, that no detail report has. It's built, linked and dated like a report, but it isn't one: it's in none
of the lists above, so no menu, comparison, portal choice, own check, API or AI tool has it. ``needs`` names all the
capabilities its reader has to hold, which is the area of each thing it shows. Its other marks hold for every entry
made from it, and are kept by the engine, not by whoever writes the entry:

* ``staff_only``: never for a client's own people, whatever their role or portal choice. Never sent either.
* ``sent=False``: on screen and as a download only. No email, issued file or schedule has its rows.
* ``across=False``: one client at a time, never a table of every client's.
* ``dated=False``: only ever as things stand now. Any source that stops at some number of days has to say so, or
  opening it as it was on an earlier day goes further back.
* ``recorded``: who opened or downloaded it, for which client and with which filters, is logged first. It has to have
  the three marks above, since only its own page and files write the log.
* ``kept=False``: its rows and numbers are never stored ready-made, only built when they're asked for.

``compared=False`` is for a report of events, histories or figures that move by themselves: every table in it is
``Section(compare=False)``, so What changed doesn't build it a second time as it stood at the start of the period.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .. import permissions

# Report areas: who can open a report goes by these (``permissions.AREA_CAPABILITY``), and the API names them. Moving
# a report to another one changes who sees it.
GROUP_TITLES: tuple[tuple[str, str], ...] = (
    ("identity", "Identity and access"),
    ("email", "Email"),
    ("files", "Files and Teams"),
    ("devices", "Devices and apps"),
    ("tenant", "Tenant and licences"),
)

# The groups people pick a report from, and each one's reports in order: the report menus, the Reports page, a client's
# Reports tab, the search, the email forms and the README. Short enough to take in at a glance (``SECTION_MOST``), named
# in words a client would use, and about what's shown only: moving a report here never changes who can open it.
SECTIONS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("users", "Users", ("all-users", "new-starters", "leavers", "inactive", "deleted-items")),
    (
        "sign-in",
        "Sign-in and MFA",
        ("mfa", "auth-methods", "conditional-access", "ca-in-practice", "legacy-auth", "hybrid"),
    ),
    (
        "admin-rights",
        "Admin rights",
        ("admins", "routes-to-admin", "pim-activations", "access-reviews", "intune-admins", "admin-units"),
    ),
    (
        "alerts",
        "Alerts and activity",
        ("people-first", "security-alerts", "risky-users", "sign-ins", "admin-activity", "files-and-mailboxes"),
    ),
    (
        "outside",
        "Sharing and outside access",
        ("guests", "outside-organisations", "shared-files", "file-permissions", "trusted-access"),
    ),
    (
        "sites",
        "SharePoint and OneDrive",
        ("sharepoint", "site-access", "site-permissions", "sharepoint-storage", "onedrive"),
    ),
    (
        "teams",
        "Teams, groups and phones",
        ("teams", "groups", "group-membership", "group-structure", "phone-numbers", "phone-calls"),
    ),
    (
        "mailboxes",
        "Mailboxes",
        (
            "mailboxes",
            "inbox-rules",
            "mailbox-permissions",
            "shared-mailboxes",
            "mailbox-size",
            "mailbox-holds",
            "mailbox-auditing",
            "auto-replies",
            "distribution-lists",
        ),
    ),
    (
        "mail-security",
        "Email security and delivery",
        ("email-threats", "quarantine", "mail-protection", "domains", "mail-flow", "phishing-training", "mail-apps"),
    ),
    (
        "computers",
        "Computers and phones",
        (
            "devices",
            "laptop-protection",
            "software-weaknesses",
            "installed-apps",
            "intune-policies",
            "autopilot",
            "laptop-replacement",
            "mobile-devices",
        ),
    ),
    ("apps", "Apps and Copilot", ("apps", "unused-apps", "ai-tools", "copilot-ready", "copilot")),
    (
        "licences",
        "Licences and usage",
        (
            "licences",
            "licence-rightsizing",
            "subscriptions",
            "licence-changes",
            "licence-features",
            "usage",
            "cloud-pcs",
        ),
    ),
    (
        "whole-tenant",
        "The whole tenant",
        (
            "secure-score",
            "tenant-settings",
            "data-protection",
            "domain-names",
            "microsoft-deadlines",
            "service-health",
        ),
    ),
    ("azure", "Azure", ("azure-overview", "azure-security", "azure-backup")),
)
SECTION_MOST = 9  # a group longer than this is split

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
    unsent: tuple[str, ...] = ()  # those of draws_on no emailed copy shows; see the module docstring
    quietly: tuple[str, ...] = ()  # those it says nothing about to whoever can't open them; see the module docstring
    compared: bool = True  # False: none of its tables is compared in What changed; see the module docstring
    # With ``shown``: what has to be on for the report to be there, as it reads in the middle of a sentence.
    comes_from: str = ""
    alone: bool = False  # with ``draws_on``: worth opening without any of them; see the module docstring
    part_of: str = ""  # the report whose page shows this one; see the module docstring
    heading: str = ""  # with ``part_of``: what it's called there
    tables: tuple[str, ...] = ()  # with ``part_of``: the titles of its tables


@dataclass(frozen=True)
class Source(Declaration):
    """Rows only the report library reads; see the module docstring."""

    needs: tuple[str, ...] = ()  # every capability its reader has to hold
    staff_only: bool = False
    sent: bool = True
    across: bool = True
    dated: bool = True
    recorded: bool = False
    kept: bool = True


@dataclass
class ReportGroup:
    key: str
    title: str
    reports: list[tuple[str, str, str]]  # (report key, title, description)


DECLARED: dict[str, Declaration] = {}
SOURCES: dict[str, Source] = {}  # never listed with the reports: ask ``source`` for one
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
    unsent: tuple[str, ...] = (),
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
    if not set(unsent) <= set(draws_on):
        raise ValueError(f"Report {key!r} leaves out of emails what it doesn't draw on")
    if bool(part_of) != bool(heading and tables):
        raise ValueError(f"Report {key!r} needs part_of, heading and tables together, or none of them")

    def decorator(builder):
        if key in DECLARED or key in SOURCES:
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
            tuple(unsent),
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


def source(
    key: str,
    title: str,
    description: str,
    collectors: tuple[str, ...],
    *,
    needs: tuple[str, ...],
    shown: Callable | None = None,
    comes_from: str = "",
    staff_only: bool = False,
    sent: bool = True,
    across: bool = True,
    dated: bool = True,
    recorded: bool = False,
    kept: bool = True,
):
    """Declare rows for the report library; see the module docstring. The builder is written as a report's is."""
    if not needs or not set(needs) <= permissions.BY_KEY.keys():
        raise ValueError(f"Source {key!r} has to name the permissions its reader needs")
    sent = sent and not staff_only
    if recorded and (sent or across or dated):
        raise ValueError(f"Source {key!r} can't be recorded unless it's never sent, across clients or as it was")

    def decorator(builder):
        if key in DECLARED or key in SOURCES:
            raise ValueError(f"Report {key!r} is declared twice")
        SOURCES[key] = Source(
            key,
            title,
            description,
            tuple(collectors),
            builder,
            None,
            0,
            (),
            "",
            shown,
            comes_from=comes_from,
            compared=False,
            needs=tuple(needs),
            staff_only=staff_only,
            sent=sent,
            across=across,
            dated=dated,
            recorded=recorded,
            kept=kept,
        )
        return builder

    return decorator


def source_of(key: str) -> Source | None:
    """The report library's rows by this key, or None: a detail report's key isn't one."""
    if key not in DECLARED and not SOURCES:
        from . import specific  # noqa: F401  (declares them; it imports the reports)
    return SOURCES.get(key)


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
    names = [n if n[1:2].isupper() else n[:1].lower() + n[1:] for n in names]  # "AI agents" keeps its capitals
    listed = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return f"{description} Also here: {listed}."


def check_parts() -> None:
    """Refuse a part that not everyone who opens its report could open, or the other way round: joining them would
    change who sees what. Run once every report is declared."""
    for d in DECLARED.values():
        if not d.part_of:
            continue
        main = DECLARED.get(d.part_of)
        if main is None or main.part_of:
            raise ValueError(f"Report {d.key!r} is part of {d.part_of!r}, which isn't a report of its own")
        for name in ("group", "capability", "shown", "draws_on", "unsent", "quietly"):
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


def _described(key: str, hide: frozenset[str], parts: bool) -> tuple[str, str, str]:
    """(key, title, description), with the parts its reader also gets named, unless those are listed too."""
    title, description = REPORTS[key][:2]
    named = () if parts else (k for k in parts_of(key) if k not in hide)
    return (key, title, with_parts(description, named))


def grouped(hide: frozenset[str] = frozenset(), parts: bool = False) -> list[ReportGroup]:
    """Every detail report, once, under the group it's picked from (``SECTIONS``), but those in ``hide``
    (``hidden()``) and the parts of another one that's listed. ``parts`` lists those too, each after its report, for a
    page where they're chosen one by one (an email, a client's portal). Read at call time so new reports appear."""
    seen: set[str] = set(hide) | {k for k in DECLARED if not parts and listed_as(k, hide) != k}
    groups = []
    for section, title, keys in (*SECTIONS, ("more", "More reports", tuple(REPORTS))):
        items = []
        for key in (k for main in keys for k in (main, *parts_of(main))):
            if key in REPORTS and key not in seen:
                seen.add(key)
                items.append(_described(key, hide, parts))
        if items:
            groups.append(ReportGroup(section, title, items))
    return groups


def by_area(hide: frozenset[str] = frozenset()) -> list[ReportGroup]:
    """Every detail report but those in ``hide``, parts too, under the area that decides who can open it (``GROUPS``):
    for the API, and for saying which areas somebody doesn't see. People pick reports from ``grouped()``."""
    areas = [ReportGroup(a, t, [_described(k, hide, True) for k in keys if k not in hide]) for a, t, keys in GROUPS]
    placed = {k for _a, _t, keys in GROUPS for k in keys}
    rest = [_described(k, hide, True) for k in REPORTS if k not in placed and k not in hide]
    return [a for a in (*areas, ReportGroup("more", "More reports", rest)) if a.reports]


def opens_all(key: str, opens: Callable[[str], bool]) -> bool:
    """Whether a reader opens a report and every report it draws on: what an own check needs, since it looks at all of
    its report (``own_checks``)."""
    declared = DECLARED.get(key)
    return declared is not None and all(map(opens, (key, *declared.draws_on)))
