"""The rows behind the reports on access people ask for, reviews, workflows, risk, Microsoft's support, lists taken away
and account sync (``directory_access.py``)."""

from __future__ import annotations

from datetime import datetime

from ... import directory_access as access
from ... import directory_changes as changes
from ...directory_changes import Change
from ...snapshot import TenantSnapshot
from ..data_reports import DataReport, Section
from ..registry import source
from .activity_tables import NEEDS, READS, YEAR, _by, _failed, _lines, _logged, _start, _table, _types


def _rows(title: str, about: str, span: str, found: list[Change], subject: str, what: str) -> Section:
    named = (
        [*_start(c)[:2], *([c.subject] if subject else []), _lines(c.what), *_by(c)] for c in found if not c.failed
    )
    return _table(title, [*([subject] if subject else []), what], span, about, named)


@source(
    "log-access",
    "Access packages, reviews and workflows",
    "Access people asked for and were given, what reviews decided, and workflows for joiners and leavers.",
    READS,
    needs=NEEDS,
    dated=False,
)
def packages(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    kinds = (access.PACKAGES, access.PACKAGE_SETTINGS, access.REVIEWS, access.WORKFLOWS)
    logged, span = _logged(snap, now, report, YEAR, changes.wants(*kinds))
    if report.unavailable:
        return
    types = _types(snap)
    given, rules, reviews, workflows = (access.of_kind(logged, names, types) for names in kinds)
    report.sections = [
        _rows(
            "Access asked for", "Who asked for an access package, and what came of it.", span, given, "Account", "About"
        ),
        _rows(
            "Access package settings", "What packages give and who may ask for them.", span, rules, "", "What changed"
        ),
        _rows(
            "Access reviews", "What reviewers decided, and what was done about it.", span, reviews, "Account", "About"
        ),
        _rows(
            "Workflows",
            "Workflows for joiners, movers and leavers, and when they ran.",
            span,
            workflows,
            "",
            "Workflow",
        ),
        _failed("Access changes that failed", span, [*given, *rules, *reviews, *workflows], "About"),
    ]


@source(
    "log-watch",
    "Risk, Microsoft's support and lists taken away",
    "Who settled a risky account, let Microsoft's support in, or downloaded or changed many things at once.",
    READS,
    needs=NEEDS,
    dated=False,
)
def watch(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    def keep(category: str, activity: str) -> bool:
        if category.lower() == access.SUPPORT_CATEGORY:
            return True
        name = access.finished(activity)
        return name in access.RISK or name in access.LISTS

    logged, span = _logged(snap, now, report, YEAR, keep)
    if report.unavailable:
        return
    types = _types(snap)
    support = [e for e in logged if str(e.get("category") or "").lower() == access.SUPPORT_CATEGORY]
    others = [e for e in logged if str(e.get("category") or "").lower() != access.SUPPORT_CATEGORY]
    risk, lists = (access.of_kind(others, names, types) for names in (access.RISK, access.LISTS))
    asked = access.of_kind(support, access.SUPPORT, types)
    report.sections = [
        _rows(
            "Risky accounts settled",
            "What somebody decided about an account or app Microsoft thought was at risk.",
            span,
            risk,
            "Account",
            "App",
        ),
        _rows(
            "Microsoft's support",
            "When Microsoft's support asked to see this client's directory, and who let them.",
            span,
            asked,
            "",
            "Request",
        ),
        _rows(
            "Lists downloaded and bulk jobs",
            "Lists saved from the admin centre, and jobs that changed many things from a file.",
            span,
            lists,
            "",
            "About",
        ),
    ]
