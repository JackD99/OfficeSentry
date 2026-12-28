"""What somebody needs to see all of a report: for the pages (``web/access.py``) and for who gets an email
(``mail_access.py``)."""

from __future__ import annotations

from collections.abc import Iterable
from functools import cache

from . import client_portal, permissions, roles
from .reports import data_reports, designs, findings_report
from .reports.registry import DECLARED, SOURCES, source_of


def report_capability(key: str) -> str:
    """The capability a detail report needs: its own when it declares one, else its menu group's. One this version
    doesn't know (made by a newer one, say) could hold anything, so it takes managing settings."""
    declared = DECLARED.get(key)
    if declared is None:
        return "settings.manage"
    return declared.capability or permissions.area_capability(declared.group)


def report_capabilities(key: str) -> tuple[str, ...]:
    """Every capability somebody needs to open this: a detail report's one, or all of those that rows made for the
    report library name (``registry.source``)."""
    made = source_of(key)
    return made.needs if made else (report_capability(key),)


def readers(conn, tenant_id: int) -> list[data_reports.Opens]:
    """What each kind of person who can sign in and see this client opens there, for the worker to make what they'll
    ask for. It decides what is made ahead of time and never who sees what: a page asks ``web/access.opens_on``."""
    held = set()
    for user in conn.execute("SELECT * FROM users WHERE disabled = 0").fetchall():
        a = roles.access_for(conn, user)
        if roles.sees(conn, a, tenant_id):
            held.add((a.is_staff, frozenset(c for c in permissions.KEYS if a.can(c, tenant_id))))
    portal = client_portal.for_tenant(conn, tenant_id) if any(not staff for staff, _ in held) else None

    def opens(staff: bool, holds: frozenset[str]) -> data_reports.Opens:
        def one(key: str) -> bool:
            if summary := permissions.SUMMARY_CAPABILITY.get(key):
                return staff and summary in holds
            return holds.issuperset(report_capabilities(key)) and (staff or portal.shows_report(key))

        return one

    return [opens(*kind) for kind in held]


# Lists about people that are only ever shown as a library report shows them: cut short, added up or with each opening
# written down. Nobody gets their stored rows. Add a list like that here before its collector is written.
ONLY_IN_REPORTS = frozenset(
    {
        "device_apps",
        "protected_app",
        "named_file",
        "named_file_total",
        "noted_file",
        "noted_file_total",
        "site_editors",
        "user_usage_detail",
        "mail_contact",
        "alert_item",
        "alert_item_status",
        "blocked_entry",
        "protected_person",
        "spoofed_sender",
        "priority_person",
        "mail_extras_status",
    }
)


@cache
def collector_capabilities(collector: str) -> tuple[str, ...]:
    """What the stored rows of a collector need, any one of these: what the reports made mostly from it need, or those
    that read it at all when there are none. One only the report library reads needs what all of the library's rows made
    mostly from it need. One nothing reads feeds the checks."""
    reads = [(r.collectors, report_capability(key)) for key, r in DECLARED.items() if collector in r.collectors]
    mostly = {c for collectors, c in reads if collectors[0] == collector}
    if not reads:
        source_of("")  # loads the library's rows
        made = [set(m.needs) for m in SOURCES.values() if m.collectors[0] == collector]
        mostly = set.intersection(*made) if made else set()
    return tuple(sorted(mostly or {c for _, c in reads})) or ("reports.security",)


def whole_report_capabilities(key: str) -> set[str]:
    """What seeing all of a copy of a detail report needs: its area, and the area of each report it draws on, but for
    those no copy shows (``unsent``). For a copy that isn't narrowed to one person's access: an email, or a file issued
    earlier."""
    declared = DECLARED.get(key)
    shown = [k for k in declared.draws_on if k not in declared.unsent] if declared else []
    return set().union(*(report_capabilities(k) for k in (key, *shown)))


def view_kind(key: str, others: Iterable[str] = ()) -> str:
    """What a saved view is to ``sent_report_capabilities``, and what a file of one is kept as: "view:<report key>",
    with "+<key>" for each other report it has a column from."""
    return "+".join((f"view:{key}", *(k for k in dict.fromkeys(others) if k != key)))


def kind_reports(kind: str) -> list[str]:
    """The reports in a file of this kind: a saved view's own, which is first, and those its columns are from. None
    for what isn't one of a detail report or the Findings."""
    bare = kind.removeprefix("view:").removeprefix("data:")
    return bare.split("+") if bare != kind else []


def sent_report_capabilities(conn, key: str) -> set[str]:
    """What sending, getting or downloading a report needs on its client. ``key`` is a report a schedule sends
    (``delivery.catalog``), an issued file's kind, or ``view_kind`` for a saved view: a detail
    report needs its area's capability, and those of the reports it draws on; the reviews, evidence and Findings
    need security findings, and a design those and what each detail report it shows needs."""
    if reports := kind_reports(key):
        return set().union(*(_file_capabilities(r) for r in reports))
    needs = {"reports.security"}
    if (design_id := designs.id_of(key)) is not None and (row := designs.get(conn, design_id)) is not None:
        needs |= {cap for k in designs.detail_reports(row) for cap in whole_report_capabilities(k)}
    return needs


def issued_file_capabilities(conn, kind: str) -> set[str]:
    """What opening a file sent earlier needs on its client. As ``sent_report_capabilities``, but a design's file has
    in it what the design showed when it went: each report it has ever shown counts, and for a
    design deleted before that was kept, every report one could show."""
    if (design_id := designs.id_of(kind)) is None:
        return sent_report_capabilities(conn, kind)
    shown = designs.ever_shown(conn, design_id)
    reports = data_reports.REPORTS if shown is None else shown
    return {"reports.security"}.union(*(_file_capabilities(k) for k in reports))


def _file_capabilities(report: str) -> set[str]:
    if report in findings_report.TITLES:
        return {"reports.security"}
    # A report this version doesn't have (a newer one's file, after going back) could hold anything, so its files
    # wait for someone who sees everything.
    known = report in data_reports.REPORTS or source_of(report) is not None
    return whole_report_capabilities(report) if known else set(permissions.KEYS)
