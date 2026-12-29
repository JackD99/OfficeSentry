"""To send: one row for each email that goes out by itself or once somebody approves it, for the list of every client's
(``email.overview``) and one client's Emails tab. Each says what goes, to whom, when, and can be stopped from its row.

The rows are made from what those pages already load, so this decides nothing about who may see what: a schedule or an
alert that isn't given to ``rows`` isn't listed.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import reporting
from .access import can, can_open

# The list's choices. "approve" is the rows whose review still needs a look this month: the same as Reviews counts.
SHOWS = {
    "": "All",
    "approve": "To approve",
    "auto": "Goes by itself",
    "team": "To your team",
    "stopped": "Stopped",
}


@dataclass
class Row:
    tenant: dict | None  # None: it's about every client, for the team
    what: str
    schedule: dict | None = None  # as ``email._decorate`` gives it
    alert: dict | None = None  # as ``email._decorate_alert`` gives it
    review: object = None  # this month's review (``month_end.QueueRow``), for a report that waits for approval

    @property
    def it(self) -> dict:
        return self.schedule or self.alert

    @property
    def stopped(self) -> bool:
        return not self.it["enabled"]

    @property
    def to_approve(self) -> bool:
        return not self.stopped and self.review is not None and reporting.needs_review(self.review)

    @property
    def to_team(self) -> bool:
        """Nobody at the client gets it."""
        return not any(c["tenant_id"] for c in self.it["recipients"]) and (
            self.tenant is None or self.alert is not None
        )

    @property
    def may_stop(self) -> bool:
        """Whether the person signed in can stop it, or start it again."""
        tenant_id = self.tenant["id"] if self.tenant else None
        if self.alert is not None:
            allowed = can_open("email.toggle_alert", alert_id=self.alert["id"], tenant=tenant_id)
            return allowed and (tenant_id is None or can("reports.security", tenant_id))
        return can_open("email.toggle_schedule", schedule_id=self.schedule["id"], tenant=tenant_id)

    def under(self, show: str) -> bool:
        return {
            "": True,
            "approve": self.to_approve,
            "auto": not self.stopped and not self.to_team and not (self.schedule and self.schedule["on_approval"]),
            "team": self.to_team and not self.stopped,
            "stopped": self.stopped,
        }[show]

    @property
    def place(self) -> tuple:
        """What waits for somebody first, then in the order it goes, and what's stopped last."""
        goes = self.schedule["next"] if self.schedule else None
        return (
            self.stopped,
            not self.to_approve,
            goes is None,
            goes.timestamp() if goes else 0,
            self.tenant["name"].lower() if self.tenant else "",
        )


def rows(tenants: dict[int, dict], schedules: list[dict], alerts: list[dict]) -> list[Row]:
    """``schedules`` and ``alerts`` as the emails pages have them, one row each. ``tenants`` are those they're for."""
    reviews = reporting.this_months() if can_open("reporting.queue", period="2000-01") else {}
    out = []
    for s in schedules:
        waits = s["on_approval"] and s["plan_id"]
        out.append(
            Row(
                tenants.get(s["tenant_id"]),
                " + ".join(s["titles"]) or "No reports chosen",
                schedule=s,
                review=reviews.get(s["tenant_id"]) if waits else None,
            )
        )
    for a in alerts:
        level = "critical" if a["min_severity"] == "critical" else "critical or high"
        out.append(Row(tenants.get(a["tenant_id"]), f"Alert when a new {level} problem is found", alert=a))
    return sorted(out, key=lambda r: r.place)
