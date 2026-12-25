"""What's new or worse for a client since its last report: what a month-end review opens with, what the Reviews list
says beside each client, and which clients have nothing new, so that they can be approved together.

It errs towards showing too much. A finding is news if the client's last report didn't have it, for whatever reason:
it's new, it came back, it got worse, a risk is no longer accepted, or Office Sentry only started to look for it. So is
a check somebody left out of the last report that is in this one again. A client with no earlier report to compare with
never counts as having nothing new.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

from .checks import RULES, SEVERITY_RANK
from .findings import IS_FIXED, OPENED, acceptances, accepted_at, said
from .text import plural
from .times import ISO

REASONS = {
    "new": "new",
    "back": "back again",
    "worse": "more severe",
    "ended": "no longer an accepted risk",
    "check": "from a new or changed check",
}
LEFT_OUT = "left out of the last report"
# A percentage moves a little every week, with who joined and what Microsoft counts: fewer points than this isn't news.
POINTS = 2
_ORDER = {r.key: n for n, r in enumerate(RULES)}


@dataclass
class Item:
    """One check with something new in it."""

    key: str
    severity: str
    text: str
    reasons: dict[str, int] = field(default_factory=dict)  # REASONS key -> how many findings
    marks: dict[str, str] = field(default_factory=dict)  # a finding's object id -> its reason
    left_out: bool = False  # left out of the last report, and in this one

    @property
    def why(self) -> str:
        parts = [f"{n:,} {REASONS[k]}" for k in REASONS if (n := self.reasons.get(k))]
        return ", ".join([*parts, *([LEFT_OUT] if self.left_out else [])])


@dataclass
class Figure:
    label: str
    before: str
    now: str


@dataclass
class News:
    since: str | None  # when the last report went; None: there's no earlier one to compare with
    items: list[Item] = field(default_factory=list)  # most severe first
    figures: list[Figure] = field(default_factory=list)  # the key figures that moved the wrong way
    returned: list[str] = field(default_factory=list)  # other parts left out of the last report and in this one
    fixed: int = 0  # findings of the last report that are fixed

    @property
    def compared(self) -> bool:
        return self.since is not None

    @property
    def nothing(self) -> bool:
        """Compared with the last report, and nothing is new or worse."""
        return self.compared and not (self.items or self.figures or self.returned)

    @property
    def keys(self) -> set[str]:
        return {i.key for i in self.items}

    @property
    def lines(self) -> list[str]:
        """Each thing that's new, in a line, for the Reviews list."""
        out = []
        for i in self.items:
            # One finding says it all itself, unless why it's here needs saying.
            plain = i.reasons == {"new": 1} and not i.left_out
            out.append(i.text if plain else f"{i.text} ({i.why})")
        out += [f"{f.label} went from {f.before} to {f.now}" for f in self.figures]
        if self.returned:
            out.append(f"{plural(len(self.returned), 'part')} {LEFT_OUT}")
        return out


def _reason(row, since: str, spans) -> str | None:
    opened = row["opened_at"] or max(row["first_seen"], row["reopened_at"] or "")
    if opened >= since:
        if row["check_update"] == OPENED:
            return "check"
        return "new" if row["first_seen"] >= since else "back"
    if accepted_at(spans, since):
        return "ended"
    return "worse" if (row["worse_at"] or "") >= since else None


def since_last_report(
    conn,
    tenant_id: int,
    since: str | None,
    now,
    *,
    found: Mapping[str, str],
    figures: Collection = (),
    left_out: Collection[str] = (),
    left_out_before: Collection[str] = (),
    parts: Mapping[str, str] | None = None,
) -> News:
    """What a client's review has that the report of ``since`` didn't. ``found`` is what each failing check found, by
    key, and ``figures`` the key figures (both from ``month_end.ReviewFacts``). ``left_out`` and ``left_out_before``
    are what's left out of this month's copy and what was left out of the last one (``month_end.hidden``), and
    ``parts`` what to call them."""
    if since is None:
        return News(None)
    ts = now.strftime(ISO)
    rows = conn.execute(
        "SELECT * FROM findings WHERE tenant_id = :t AND resolved_at IS NULL"
        " AND (accepted_at IS NULL OR (accepted_until IS NOT NULL AND accepted_until <= :now))"
        " AND (first_seen >= :since OR opened_at >= :since OR reopened_at >= :since OR worse_at >= :since"
        "  OR accepted_at IS NOT NULL OR id IN (SELECT finding_id FROM finding_acceptances WHERE tenant_id = :t))",
        {"t": tenant_id, "now": ts, "since": since},
    ).fetchall()
    spans = acceptances(conn, [tenant_id]) if rows else {}
    by_check: dict[str, list] = {}
    for row in rows:
        if reason := _reason(row, since, spans.get(row["id"], ())):
            by_check.setdefault(row["rule_key"], []).append((reason, row))
    items = {}
    for key, new in by_check.items():
        worst = min((row["severity"] for _, row in new), key=lambda s: SEVERITY_RANK.get(s, 9))
        if len(new) == 1 or key not in found:
            text = said(key, new[0][1]["subject"], new[0][1]["detail"])
        else:
            text = found[key]
        item = items[key] = Item(key, worst, text.rstrip("."))
        for reason, row in new:
            item.reasons[reason] = item.reasons.get(reason, 0) + 1
            item.marks[row["object_id"]] = reason
    again = [i for i in left_out_before if i not in left_out]
    returned = []
    for name in sorted(again):
        kind, _, key = name.partition(":")
        if kind != "check":
            returned.append((parts or {}).get(name, "Part of a custom report"))
        elif key in items:
            items[key].left_out = True
        elif key in found:
            items[key] = Item(key, "", found[key].rstrip("."), left_out=True)
    fixed = conn.execute(
        "SELECT COUNT(*) FROM findings WHERE tenant_id = ? AND resolved_at >= ? AND IFNULL(opened_at, first_seen) < ?"
        f" AND {IS_FIXED}",
        (tenant_id, since, since),
    ).fetchone()[0]
    return News(
        since,
        sorted(items.values(), key=lambda i: (SEVERITY_RANK.get(i.severity, 9), _ORDER.get(i.key, 999))),
        [f for k in figures if (f := _worse_figure(k, since))],
        returned,
        fixed,
    )


def _worse_figure(kpi, since: str) -> Figure | None:
    """A key figure (``figure_facts``) that moved the wrong way since the last report, or None."""
    label, unit, better, value, history = kpi
    before = next((v for day, v in reversed(history) if day <= since[:10]), None)
    if value is None or before is None or better not in ("up", "down"):
        return None
    worse = before - value if better == "up" else value - before
    if worse < (POINTS if unit == "%" else 1):
        return None
    return Figure(label, f"{before:g}{unit}", f"{value:g}{unit}")


def figure_facts(kpis) -> list[list]:
    """The key figures with a history, as ``ReviewFacts`` keeps them."""
    return [[k.label, k.unit, k.better, k.value, [list(point) for point in k.history]] for k in kpis if k.history]
