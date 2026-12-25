"""Telling people about what our own checks find (``own_checks.py``): Teams, Slack and webhooks like any new finding,
and the emails of whoever may read it (``delivery.after_own_checks``).

A finding waits (``post_due``, ``mail_due``) until it has gone, or for ``GIVE_UP``. Every title says the check is our
own. Nothing says which check it was to somebody who can't open its report: an email goes out for each report, to those
who can, and to the client's own people only for a check that's shared with them.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from . import alerts, gate, mail_access, own_checks
from .client_portal import Portal
from .own_checks import Check
from .report_access import report_capability
from .reports import registry
from .severity import SEVERITY_RANK
from .times import ISO

GIVE_UP = timedelta(days=3)
MARK = " (our own check)"


def items(conn, tenant_id: int, finding_ids, min_severity: str) -> list[alerts.Item]:
    """The findings among these that are still open, not accepted and from a check that alerts, worst first."""
    wanted, limit = set(finding_ids), SEVERITY_RANK[min_severity]
    out = []
    for result in own_checks.of_client(conn, tenant_id):
        check = result.check
        if not check.alerts or SEVERITY_RANK[check.severity] > limit:
            continue
        out += [
            alerts.Item(
                check.severity,
                check.problem + MARK,
                f["subject"],
                f["detail"],
                # Not "id": that's a number among the built-in checks' findings, which the API can be asked for.
                {
                    "own_finding": f["id"],
                    "check": check.key,
                    "first_seen": f["first_seen"],
                    "reopened": f["opened_at"] != f["first_seen"],
                },
                key=f"own-finding:{f['id']}",
            )
            for f in sorted(result.open, key=lambda f: f["subject"].casefold())
            if f["id"] in wanted
        ]
    return out


def waiting(conn, tenant_id: int, what: str, now: datetime) -> list[int]:
    """The findings somebody is still to be told about: ``what`` is "post_due" or "mail_due". Those that waited too
    long, and those of a check that doesn't alert any more, stop waiting."""
    conn.execute(
        f"UPDATE own_findings SET {what} = 0 WHERE tenant_id = ? AND {what} = 1 AND (opened_at < ? OR check_id IN"
        " (SELECT id FROM own_checks WHERE alerts = 0))",
        (tenant_id, (now - GIVE_UP).strftime(ISO)),
    )
    found = conn.execute(f"SELECT id FROM own_findings WHERE tenant_id = ? AND {what} = 1 ORDER BY id", (tenant_id,))
    return [r["id"] for r in found.fetchall()]


def told(conn, finding_ids: list[int], what: str) -> None:
    conn.executemany(f"UPDATE own_findings SET {what} = 0 WHERE id = ?", [(i,) for i in finding_ids])


def once_key(conn, finding_ids: list[int]) -> str:
    """The same for the same findings, each opened when it was, so a worker that stopped half-way sends none twice."""
    marks = ",".join("?" * len(finding_ids))
    rows = conn.execute(f"SELECT id, opened_at FROM own_findings WHERE id IN ({marks}) ORDER BY id", finding_ids)
    said = ";".join(f"{r['id']}@{r['opened_at']}" for r in rows)
    return "own:" + hashlib.sha256(said.encode()).hexdigest()[:24]


def announce(conn, alerting: alerts.Alerting, tenant, run_id: int | None = None, now: datetime | None = None) -> None:
    """Post what's new at one client to Teams, Slack or a webhook. What no destination took goes on waiting."""
    due = waiting(conn, tenant["id"], "post_due", now or datetime.now(UTC))
    if not due or gate.quiet(conn):
        return
    current = alerts.alerted_tenant(conn, tenant["id"])
    if current is not None:
        s = alerts.settings(conn, tenant["id"])
        # Every severity: each destination keeps those at or above its own (``alerts.at_least``).
        found = items(conn, tenant["id"], due, "low") if alerts.wanted(conn, s) else []
        if found:
            link = f"{alerts.tenant_link(alerting.base_url, current)}/own-checks"
            message = alerts.findings_message(link, current, found)
            message.once = once_key(conn, due)
            took = alerts.deliver(conn, alerting, message, run_id, s)
            if took is False or (took is None and gate.quiet(conn)):
                return
    told(conn, due, "post_due")


def capabilities(report: str) -> frozenset[str]:
    """What somebody has to hold to read a check of this report: findings, and everything it's made from."""
    declared = registry.DECLARED.get(report)
    made_from = (report, *(declared.draws_on if declared else ()))
    return frozenset({"reports.security", *map(report_capability, made_from)})


def needs(tenant, report: str) -> mail_access.Needs:
    return mail_access.Needs({tenant["id"]: capabilities(report)}, {tenant["id"]: tenant["name"]})


def client_reads(check: Check, portal: Portal) -> bool:
    """Whether a client's own people are told about a check, and see it: it's shared with them, and their portal has
    Findings and everything its report is made from."""
    return check.shared and portal.shows_page("findings") and registry.opens_all(check.report, portal.shows_report)
