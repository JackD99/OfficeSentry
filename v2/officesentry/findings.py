"""Findings lifecycle: turn each evaluation into durable history.

``sync()`` runs after collections finish. For every check that could run:
  * findings seen now are inserted, or have last_seen/severity refreshed
    (and are reopened if they had been resolved);
  * open findings no longer reported are marked resolved.
Checks that are "unavailable" leave their findings untouched, so missing data
never looks like a fix; so does a check for the objects it lists in ``keep``,
and for what's only missing because a source was read in part (``_keep_unread``).
Several findings for one object are stored as one, at the worst severity.
It returns counts, plus ``opened``: the ids of findings new or reopened by
this sync (for alerts).

A release that changes what a check finds sets the check's ``revised``. The
first sync of a client with it opens and closes findings although nothing
changed at the client, so those are marked (``check_update``), counted apart
as ``updated`` and left out of ``opened``: an upgrade alerts nobody and no
page counts them as new or fixed. A finding that closes only because a link or
somebody's access reached its end date is marked too (``ENDED``): nobody fixed it,
so it isn't counted or sent as fixed. A check whose data takes several nights to
be read again says so (``settled``), and stays in that first look until it has
been, for ``SETTLE_DAYS`` at most: a problem that's really new is quiet then too.
A check for what's new (``starts_quiet``) has such a first look with every client,
new ones included: it starts from what was there, and alerts on what comes after.
With what it looks at switched off for the client (``absent`` is "none") it hasn't
looked: its findings close without counting as fixed, and it starts over from
whatever is there when it's switched on again.
One that found nothing in the part it could read (``looked``) has had its look too.

Each time a finding opens and closes is kept, with how it closed (``finding_history.py``, ``closing.py``).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from . import closing, finding_history, roles, store
from .change_ledger import GIVE_UP_AFTER, next_try
from .checks import RULES, SEVERITY_RANK, Finding, RuleResult, evaluate
from .collectors.base import UNANSWERED
from .db import audit, transaction
from .devices import parse_ts
from .snapshot import TenantSnapshot
from .text import WHOLE_ORGANISATION, day, plural, subject_label, verb

ISO = "%Y-%m-%dT%H:%M:%SZ"

# What a changed check did to a finding the first time it ran (findings.check_update).
OPENED, CLOSED = "opened", "closed"
# Kept in the same column: closed because a link or somebody's access reached its end date (RuleResult.ended).
ENDED = "ended"
# SQL conditions for a finding that is news about the client: new or back, and fixed.
IS_NEWS = f"IFNULL(check_update, '') <> '{OPENED}'"
IS_FIXED = f"IFNULL(check_update, '') NOT IN ('{CLOSED}', '{ENDED}')"
# Open and not an accepted risk now, and that handed to somebody, whatever its age: a job stays theirs until it's
# done. Each takes the time now (ISO) as its one parameter.
IS_OPEN = "resolved_at IS NULL AND (accepted_at IS NULL OR (accepted_until IS NOT NULL AND accepted_until <= ?))"
IS_HANDED = f"handed_to IS NOT NULL AND {IS_OPEN}"
# For how many were open on an earlier day: one a changed check opened was there all along as far as anyone can
# tell, so a trend doesn't jump on the day of an upgrade. Leave out those it closed with WAS_OPEN: unlike one that
# ended, they may never have been a problem.
OPEN_FROM = f"CASE WHEN check_update = '{OPENED}' THEN '' ELSE first_seen END AS first_seen"
WAS_OPEN = f"IFNULL(check_update, '') <> '{CLOSED}'"


# How long a changed check waits for its data to be read again before what it finds is news, whatever the data says.
SETTLE_DAYS = 14
# The checks a read by day can answer (``daytime.py``).
BY_DAY = {r.key for r in RULES if r.by_day}
# A finding of one of those that closes and comes back sooner than this is the same problem still: a list can lose
# something and have it back within the hour. It's less than a day, so what one night closed and the next found again
# is news, as it always was.
BACK_WITHIN = timedelta(hours=20)
SINCE = " since "  # between the release and the day of the first look, in check_revisions while it waits


def said(rule_key: str, subject: str, detail: str | None) -> str:
    """What a finding found, in one line, for wherever it's named: Today, tickets, emails, What changed. Never lead
    with the check's title: that's how things should be ("No accounts are at risk"), so it says the opposite."""
    if rule_key == "anyone_links" and detail in ("Anyone can edit", "Anyone can edit, link never expires"):
        expires = " (link never expires)" if detail.endswith("never expires") else ""
        return f"Anyone with the link can edit {subject}{expires}"
    if rule_key == "admin_routes" and detail:  # its subject is only a reference, so it goes where that's looked up
        return detail.replace("under this reference", f"under {subject}")
    if detail and subject in WHOLE_ORGANISATION:
        return detail
    return f"{subject_label(subject)}: {detail}" if detail else subject_label(subject)


def said_fixed(rule_key: str, subject: str, detail: str | None) -> str:
    """What a finding that's no longer there had found (``said``). A route to admin leaves its report once it's
    closed, so there's nothing left to look up: its reference only says which one it was."""
    if rule_key == "admin_routes":
        return f"A way for an account to give itself admin rights was closed ({subject})"
    return said(rule_key, subject, detail)


def name_of(rule_key: str, object_id: str) -> str:
    """What names a finding at a client for as long as there's a row for it, however often it closes and comes back."""
    return f"{rule_key}|{object_id}"


def finding_key(f) -> str:
    return f.object_id or f.subject


def by_key(findings) -> dict:
    """One finding per key. A check can report several things about one object (a domain's SPF ending in
    +all and needing too many lookups); the stored finding takes the worst severity and lists every detail,
    worst first, so a less serious problem never hides a worse one."""
    out: dict = {}
    for f in sorted(findings, key=lambda f: SEVERITY_RANK.get(f.severity, len(SEVERITY_RANK))):
        key = finding_key(f)
        first = out.get(key)
        if first is None:
            out[key] = f
        elif f.detail and f.detail not in first.detail.split("; "):
            out[key] = replace(first, detail=f"{first.detail}; {f.detail}" if first.detail else f.detail)
    return out


def _settled(rule, snap: TenantSnapshot) -> bool:
    """Whether a changed check's data has been read again. One broken check mustn't stop the others being stored."""
    try:
        return rule.settled is None or rule.settled(snap)
    except Exception:
        logging.getLogger(__name__).exception("Whether check %s has settled isn't known", rule.key)
        return False


def _not_open_as_worse(found: dict, open_ids: Collection[str]) -> dict:
    """``by_key`` without the findings that are open as something worse (``Finding.worse``)."""
    return {k: f for k, f in found.items() if k in open_ids or not any(w in open_ids for w in f.worse)}


def _keep_unread(snap: TenantSnapshot, results: list[RuleResult], again) -> None:
    """Add to ``keep`` the open findings that are gone only because Microsoft didn't answer for part of a source: those
    ``again`` (the check, given a snapshot and the keys to run) still finds with the last data read in full in its
    place. They'd close as fixed, and alert as new once it answers. That's for a few days at most, and what another
    source says is fixed closes all the same (``state_history.whole``)."""
    whole = snap.read_in_full()
    if whole is None:
        return
    gone: dict[str, set[str]] = {}
    found = {r.key: by_key(r.findings) for r in results if r.status != "unavailable"}
    rows = snap.conn.execute(
        "SELECT rule_key, object_id FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (snap.tenant["id"],)
    )
    for row in rows:
        if row["object_id"] not in found.get(row["rule_key"], {row["object_id"]}):
            gone.setdefault(row["rule_key"], set()).add(row["object_id"])
    if gone:
        still = {r.key: by_key(r.findings).keys() for r in again(whole, set(gone))}
        for r in results:
            r.keep = [*r.keep, *sorted(gone.get(r.key, set()) & still.get(r.key, set()))]


def sync(
    conn,
    tenant,
    now: datetime | None = None,
    alert: bool = False,
    by_day: bool = False,
    read_before: Mapping[str, str | None] | None = None,
) -> dict:
    """Bring the tenant's findings up to date (see the module's notes). With ``alert``, what it opened is also kept,
    in the same transaction, until someone has been told (``unsent_alerts``): a worker that stops in between
    would otherwise never alert on it, since it isn't new the next time.

    ``by_day`` judges only the checks whose data is read through the day (``Rule.by_day``), after such a read, and
    leaves every other finding alone. One of theirs that comes back within ``BACK_WITHIN`` of closing, by day or by
    night, is the same problem still: nobody is told twice.

    ``read_before`` says when each data source was last read in full before the read that's being judged, for a caller
    that knows better than the runs do. A source left out is looked up in them."""
    now = now or datetime.now(UTC)
    ts = now.strftime(ISO)
    snap = TenantSnapshot(conn, tenant)
    # By day, as of the time every page judges them.
    judge, only = (judged_at(conn, tenant["id"], now), BY_DAY) if by_day else (now, None)
    results = evaluate(snap, judge, only=only)
    _keep_unread(snap, results, lambda whole, keys: evaluate(whole, judge, only=keys))
    whole = snap.read_in_full() or snap  # how a finding closed isn't told from data with something missing
    stats = {"new": 0, "reopened": 0, "resolved": 0, "ended": 0, "updated": 0}
    opened: list[int] = []
    revised = {r.key: r.revised for r in RULES if r.revised}
    starts_quiet = {r.key for r in RULES if r.starts_quiet}
    unsettled = {r.key for r in RULES if r.revised and not _settled(r, snap)}
    with transaction(conn, immediate=True):
        first = not conn.execute("SELECT 1 FROM findings WHERE tenant_id = ? LIMIT 1", (tenant["id"],)).fetchone()
        if first:
            # A client's first sync: every check starts as it is today, also one that can't run yet. One that
            # starts quiet waits until it has run.
            for key in revised.keys() - starts_quiet:
                _judged_with(conn, tenant["id"], key, revised[key])
        rows = conn.execute("SELECT rule_key, revised FROM check_revisions WHERE tenant_id = ?", (tenant["id"],))
        reads = finding_history.Reads(conn, tenant["id"], snap.runs, read_before)
        judged = {row["rule_key"]: row["revised"] for row in rows}
        for r in results:
            if r.status == "unavailable" and r.absent != "none" and not r.looked:
                continue
            quiet = r.key in revised and judged.get(r.key) != revised[r.key]  # the first look with a changed check
            if r.key in starts_quiet and r.status == "unavailable" and not r.looked:  # switched off: no look at all
                conn.execute("DELETE FROM check_revisions WHERE tenant_id = ? AND rule_key = ?", (tenant["id"], r.key))
                quiet = True
            elif quiet:
                version, _, since = judged.get(r.key, "").partition(SINCE)
                since = since if version == revised[r.key] else ""
                if r.key not in unsettled or (since and since <= (now - timedelta(days=SETTLE_DAYS)).strftime(ISO)):
                    _judged_with(conn, tenant["id"], r.key, revised[r.key])
                    quiet = r.key not in unsettled
                elif not since:
                    _judged_with(conn, tenant["id"], r.key, f"{revised[r.key]}{SINCE}{ts}")
            # In a client's first sync everything found was there from the start: no update opened it.
            by_update = quiet and not first
            existing = {
                row["object_id"]: row
                for row in conn.execute(
                    "SELECT * FROM findings WHERE tenant_id = ? AND rule_key = ?", (tenant["id"], r.key)
                )
            }
            current = _not_open_as_worse(
                by_key(r.findings), {key for key, row in existing.items() if row["resolved_at"] is None}
            )
            for key, f in current.items():
                if f.former in existing and f.former not in current and key not in existing:
                    conn.execute("UPDATE findings SET object_id = ? WHERE id = ?", (key, existing[f.former]["id"]))
                    existing[key] = existing.pop(f.former)
                row = existing.get(key)
                # When something a changed check opens happened isn't known: it was there before.
                after = None if quiet or (row and row["resolved_at"] is None) else reads.opened(r, key)
                if row is None:
                    new_id = conn.execute(
                        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail,"
                        " first_seen, last_seen, check_update, opened_at, opened_after)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            tenant["id"],
                            r.key,
                            key,
                            f.severity,
                            f.subject,
                            f.detail,
                            ts,
                            ts,
                            OPENED if by_update else None,
                            ts,
                            after,
                        ),
                    ).lastrowid
                    stats["updated" if by_update else "new"] += 1
                    if not quiet:
                        opened.append(new_id)
                else:
                    reopened = row["resolved_at"] is not None
                    # A changed check that grades it differently says nothing about the client.
                    worse = not quiet and SEVERITY_RANK.get(f.severity, 9) < SEVERITY_RANK.get(row["severity"], 9)
                    worse_at = ts if worse else row["worse_at"]
                    if reopened:
                        finding_history.reopening(conn, row["id"])
                    if reopened and not quiet and _same_problem(row, f, now):
                        conn.execute(
                            "UPDATE findings SET severity = ?, subject = ?, detail = ?, last_seen = ?, opened_at = ?,"
                            " opened_after = ?, resolved_at = NULL, resolved_after = NULL, resolved_how = NULL"
                            " WHERE id = ?",
                            (f.severity, f.subject, f.detail, ts, ts, after, row["id"]),
                        )
                        stats["reopened"] += 1
                        continue
                    conn.execute(
                        "UPDATE findings SET severity = ?, subject = ?, detail = ?, last_seen = ?, worse_at = ?,"
                        " resolved_at = NULL, reopened_at = CASE WHEN ? THEN ? ELSE reopened_at END WHERE id = ?",
                        (f.severity, f.subject, f.detail, ts, worse_at, int(reopened and not quiet), ts, row["id"]),
                    )
                    if reopened:
                        # A problem that came back is a fresh one: nobody holds it, it isn't snoozed, and whether it's
                        # part of the service is asked again. The note stays, since why it wasn't fixed is still worth
                        # knowing. A risk accepted before it was fixed was another look at another time, so it needs a
                        # new one, unless it only seems to be back because the check changed.
                        conn.execute(
                            f"UPDATE findings SET {UNHAND}, {UNSNOOZE}, {UNOUTSIDE}, check_update = ?, opened_at = ?,"
                            " opened_after = ?, resolved_after = NULL, resolved_how = NULL WHERE id = ?",
                            (OPENED if quiet else None, ts, after, row["id"]),
                        )
                        if quiet:
                            stats["updated"] += 1
                        else:
                            _accept_again(conn, row, ts)
                            stats["reopened"] += 1
                            opened.append(row["id"])
            for key, row in existing.items():
                if key not in current and not r.keeps(key) and row["resolved_at"] is None:
                    # It keeps its holder and snooze (cleared only if it comes back), so what each person
                    # closed can be counted. A changed check closing it says nothing about the client.
                    ended = key in r.ended
                    how, after = None, None
                    if ended or not by_update:
                        how, after = closing.how(whole, r, key, now), reads.closed(r, row["last_seen"])
                    why = ENDED if ended else CLOSED if quiet else None
                    conn.execute(
                        "UPDATE findings SET resolved_at = ?, resolved_after = ?, resolved_how = ?,"
                        " check_update = COALESCE(?, check_update) WHERE id = ?",
                        (ts, after, how, why, row["id"]),
                    )
                    stats[{ENDED: "ended", CLOSED: "updated"}.get(why, "resolved")] += 1
            if r.status != "unavailable" or r.looked:
                reads.answer(r, ts)
        reads.store()
        if alert and opened:
            conn.execute(
                "INSERT INTO finding_alerts (tenant_id, finding_ids, created_at) VALUES (?, ?, ?)",
                (tenant["id"], json.dumps(opened), ts),
            )
    return {**stats, "opened": opened}


def _same_problem(row, f: Finding, now: datetime) -> bool:
    """Whether a finding that's back is the one that closed a moment ago, no worse than it was, of a check that's judged
    through the day."""
    if row["rule_key"] not in BY_DAY:
        return False
    closed = parse_ts(row["resolved_at"])
    worse = SEVERITY_RANK.get(f.severity, 9) < SEVERITY_RANK.get(row["severity"], 9)
    return closed is not None and now - closed < BACK_WITHIN and not worse and row["check_update"] != CLOSED


def _judged_with(conn, tenant_id: int, rule_key: str, revised: str) -> None:
    conn.execute(
        "INSERT INTO check_revisions (tenant_id, rule_key, revised) VALUES (?, ?, ?)"
        " ON CONFLICT (tenant_id, rule_key) DO UPDATE SET revised = excluded.revised",
        (tenant_id, rule_key, revised),
    )


def unsent_alerts(conn, tenant_id: int, now: datetime | None = None) -> list[tuple[int, list[int]]]:
    """(id, finding ids) of each sync whose alerts are still to be sent, oldest first. One that no destination took is
    left out until it's time to try it again."""
    rows = conn.execute(
        "SELECT id, finding_ids FROM finding_alerts WHERE tenant_id = ? AND IFNULL(try_at, '') <= ? ORDER BY id",
        (tenant_id, (now or datetime.now(UTC)).strftime(ISO)),
    )
    return [(r["id"], json.loads(r["finding_ids"])) for r in rows.fetchall()]


def alerts_to_retry(conn, now: datetime) -> list[int]:
    """The clients with an alert to send now: one that no destination took, or that waited until alerts could go out."""
    rows = conn.execute(
        "SELECT tenant_id, MIN(IFNULL(try_at, '')) FROM finding_alerts WHERE IFNULL(try_at, '') <= ?"
        " GROUP BY tenant_id ORDER BY 2, 1",
        (now.strftime(ISO),),
    )
    return [r["tenant_id"] for r in rows]


def hold_alerts(conn) -> None:
    """Nothing may be sent for now: none of that time counts towards giving up on an alert (``change_ledger.hold``)."""
    if conn.execute("SELECT 1 FROM finding_alerts WHERE failing_since IS NOT NULL LIMIT 1").fetchone():
        conn.execute("UPDATE finding_alerts SET failing_since = NULL WHERE failing_since IS NOT NULL")


def alerts_failed(conn, tenant_id: int, alert_id: int, now: datetime | None = None) -> None:
    """No destination took a sync's alerts: try again later, or give up after some days (``change_ledger.next_try``)."""
    row = conn.execute("SELECT * FROM finding_alerts WHERE id = ?", (alert_id,)).fetchone()
    if row is None:
        return
    if again := next_try(row["failing_since"], now or datetime.now(UTC)):
        conn.execute("UPDATE finding_alerts SET failing_since = ?, try_at = ? WHERE id = ?", (*again, alert_id))
        return
    alerts_sent(conn, alert_id)
    audit(
        conn,
        None,
        "alert_dropped",
        tenant_id,
        f"findings.new: {plural(len(json.loads(row['finding_ids'])), 'finding')} given up on after"
        f" {plural(GIVE_UP_AFTER.days, 'day')}. They're still on the client's Findings page.",
    )


def alerts_sent(conn, alert_id: int) -> None:
    conn.execute("DELETE FROM finding_alerts WHERE id = ?", (alert_id,))


def judged_at(conn, tenant_id: int, now: datetime | None = None) -> datetime:
    """The moment a tenant's findings were last brought up to date, or when its data was last collected if that
    is later (a night's first collections, before their sync). Checks with a clock in them ("inactive for 90
    days") are judged as of then on every page: judged as of each page view they disagreed with the findings
    table, and with a page built earlier the same day, although nothing had been collected in between. The few
    checks judged again by day (``BY_DAY``) don't move it, or the others would be judged as of a time nobody did."""
    now = now or datetime.now(UTC)
    others = f"tenant_id = :t AND rule_key NOT IN ({','.join(repr(k) for k in sorted(BY_DAY))})"
    row = conn.execute(
        f"SELECT MAX(IFNULL((SELECT MAX(last_seen) FROM findings WHERE {others}), ''),"
        f" IFNULL((SELECT MAX(resolved_at) FROM findings WHERE {others}), ''),"
        " IFNULL((SELECT MAX(finished_at) FROM runs WHERE tenant_id = :t AND status IN ('succeeded', 'partial')), ''))",
        {"t": tenant_id},
    ).fetchone()
    return min(datetime.strptime(row[0], ISO).replace(tzinfo=UTC), now) if row[0] else now


RECHECK_AFTER = timedelta(days=2)


def not_rechecked(last_seen: str | None, judged: datetime) -> str:
    """ "Not re-checked since 4 Oct 2026" for an open finding later collections couldn't check again; "" for one
    they did. ``judged`` is ``judged_at``'s answer."""
    seen = parse_ts(last_seen)
    return f"Not re-checked since {day(last_seen)}" if seen and judged - seen > RECHECK_AFTER else ""


def with_note(detail: str | None, note: str) -> str:
    return ". ".join(t for t in ((detail or "").rstrip("."), note) if t) if note else detail or ""


def judge(snap: TenantSnapshot, now: datetime | None = None, only: set[str] | None = None) -> list[RuleResult]:
    """Every check (or just those in ``only``) as pages show it: as of ``judged_at``, or as of now for one whose pass
    lapses. With collection stopped, ``judged_at`` stands still, and such a check would pass for ever."""
    now = now or datetime.now(UTC)
    lapses = {r.key for r in RULES if r.lapses and (only is None or r.key in only)}
    today = {r.key: r for r in evaluate(snap, now, only=lapses)}
    results = evaluate(snap, judged_at(snap.conn, snap.tenant["id"], now), only=only)
    return [today.get(r.key, r) for r in results]


def standing(snap: TenantSnapshot, now: datetime | None = None) -> list[RuleResult]:
    """Every check's result with the findings the Findings page lists under it, so a total means the same on
    every page: judged when the findings were last synced, one finding per account or item (``by_key``), and
    with those ``sync`` leaves open because they couldn't be checked again (a check that couldn't run, an
    object in ``keep``, or one a source read in part doesn't show). Accepted risks are still in them;
    ``lifecycle_map`` says which they are."""
    conn, tenant_id = snap.conn, snap.tenant["id"]
    judged = judged_at(conn, tenant_id, now)
    results = judge(snap, now)
    _keep_unread(snap, results, lambda whole, keys: judge(whole, now, only=keys))
    stored: dict[str, list] = {}
    for row in conn.execute("SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (tenant_id,)):
        stored.setdefault(row["rule_key"], []).append(row)
    for r in results:
        found = _not_open_as_worse(by_key(r.findings), {row["object_id"] for row in stored.get(r.key, ())})
        waiting = [
            Finding(
                row["severity"],
                row["subject"],
                with_note(row["detail"], not_rechecked(row["last_seen"], judged)),
                row["object_id"],
            )
            for row in stored.get(r.key, ())
            if row["object_id"] not in found
            and ((r.status == "unavailable" and r.absent != "none") or r.keeps(row["object_id"]))
        ]
        late = {row["object_id"] for row in stored.get(r.key, ()) if not_rechecked(row["last_seen"], judged)}
        late -= set(found)
        r.findings = sorted(
            [*found.values(), *waiting],
            key=lambda f, late=late: (
                SEVERITY_RANK.get(f.severity, 9),
                f.object_id in late,
                not f.seen,
                f.subject.lower(),
            ),
        )
        r.unconfirmed = bool(waiting) and not found and all(f.object_id in late for f in waiting)
        if not waiting:
            continue
        n = len(waiting)
        again = f"{verb(n, 'it', 'they')} couldn't be checked again"
        if r.status == "pass":
            r.status = "fail"
            r.summary = f"{plural(n, 'earlier finding')} still open, since {again}"
        elif r.status == "fail" and found:  # its summary counts tonight's alone, and the list has both
            shown = min(SEVERITY_RANK.get(f.severity, 9) for f in found.values())
            if worse := sum(SEVERITY_RANK.get(f.severity, 9) < shown for f in waiting):
                which = "more serious" if worse == n else f"{worse} more serious"
                earlier = f"{plural(n, 'earlier finding')}, {which}, {verb(n, 'is', 'are')} still open, since {again}"
                r.summary = f"{earlier}. {r.summary}"
            else:
                r.summary = f"{r.summary}, and {plural(n, 'earlier finding')} still open, since {again}"
    return results


@dataclass
class Lifecycle:
    first_seen: str
    reopened_at: str | None
    accepted: bool
    accepted_by: str | None
    accepted_note: str | None
    accepted_until: str | None
    finding_id: int
    by_update: bool = False  # opened by a changed check, not by a change at the client

    def is_new_since(self, since: str) -> bool:
        return not self.by_update and (self.first_seen >= since or (self.reopened_at or "") >= since)


def lifecycle_map(conn, tenant_id: int, now: datetime | None = None) -> dict[tuple[str, str], Lifecycle]:
    ts = (now or datetime.now(UTC)).strftime(ISO)
    out = {}
    for row in conn.execute("SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (tenant_id,)):
        accepted = bool(row["accepted_at"]) and (row["accepted_until"] is None or row["accepted_until"] > ts)
        out[(row["rule_key"], row["object_id"])] = Lifecycle(
            row["first_seen"],
            row["reopened_at"],
            accepted,
            row["accepted_by"],
            row["accepted_note"],
            row["accepted_until"],
            row["id"],
            row["check_update"] == OPENED,
        )
    return out


def open_findings(conn, tenant_id: int, without: Collection[str] = ()) -> list:
    """Every open finding, accepted risks included, without those of the checks in ``without``: the ones left out
    of the client's copy of the month, for a client account (``web/reporting.left_out_checks``)."""
    rows = conn.execute("SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (tenant_id,))
    return [r for r in rows if r["rule_key"] not in without]


def outstanding(rows: Collection | None, now: datetime) -> str:
    """The open findings among ``rows`` that nobody accepted, in words ("2 findings are still open, the worst high"),
    or "". For a page whose own look at the data flags nothing: a finding that couldn't be checked again isn't over."""
    if not rows:
        return ""
    ts = now.strftime(ISO)
    left = [r for r in rows if not (r["accepted_at"] and (r["accepted_until"] is None or r["accepted_until"] > ts))]
    if not left:
        return ""
    worst = min((r["severity"] for r in left), key=lambda s: SEVERITY_RANK.get(s, len(SEVERITY_RANK)))
    if len(left) == 1:
        return f"1 {worst} finding is still open"
    return f"{len(left)} findings are still open, the worst {worst}"


def resolved_since(conn, tenant_id: int, since: str) -> list:
    """Findings fixed since then: not those a changed check stopped reporting, or whose link or access ended."""
    return conn.execute(
        f"SELECT * FROM findings WHERE tenant_id = ? AND resolved_at >= ? AND {IS_FIXED} ORDER BY resolved_at DESC",
        (tenant_id, since),
    ).fetchall()


def count_resolved(conn, tenant_id: int, since: str) -> int:
    """How many ``resolved_since`` there are, without reading each."""
    return conn.execute(
        f"SELECT COUNT(*) FROM findings WHERE tenant_id = ? AND resolved_at >= ? AND {IS_FIXED}", (tenant_id, since)
    ).fetchone()[0]


NEEDS_OWNER = ("critical", "high")  # an accepted risk this severe needs somebody to look after it, and a review date


def acceptance_needs(conn, row) -> str:
    """What an accepted risk still needs: "an owner and a review date", either, or "". Only one accepted before both
    were asked for, or whose owner can't sign in any more, needs any."""
    if not row["accepted_at"] or row["resolved_at"] or row["severity"] not in NEEDS_OWNER:
        return ""
    needs = [] if roles.on_the_team(conn, row["accepted_owner"], "reports.security", row["tenant_id"]) else ["an owner"]
    return " and ".join(needs + ([] if row["accepted_until"] else ["a review date"]))


def _accept_again(conn, row, now: str) -> None:
    """A risk that was accepted was fixed and is back: it's open until somebody accepts it again, and whoever looked
    after it is asked to look."""
    if not row["accepted_at"]:
        return
    _end_acceptance(conn, row["id"], now, renewed=False, returned=True)
    conn.execute(f"UPDATE findings SET {UNACCEPT} WHERE id = ?", (row["id"],))
    if roles.on_the_team(conn, row["accepted_owner"], "reports.security", row["tenant_id"]):
        conn.execute(
            "UPDATE findings SET handed_to = ?, handed_by = NULL, handed_at = ?, in_hand_by = NULL, in_hand_at = NULL,"
            " also_handed = NULL WHERE id = ?",
            (row["accepted_owner"], now, row["id"]),
        )


def accept(conn, finding_id: int, username: str, note: str, until: str | None, owner: int | None = None) -> None:
    """Accept the risk. ``owner`` (a user's id) looks after it. Whether one is needed, and may see the client, is the
    caller's check (``NEEDS_OWNER``, ``web/finding.holders``)."""
    with transaction(conn):
        accept_within(conn, finding_id, username, note, until, owner)


def accept_within(conn, finding_id: int, username: str, note: str, until: str | None, owner: int | None) -> None:
    """``accept``, in the caller's transaction."""
    now = datetime.now(UTC).strftime(ISO)
    _end_acceptance(conn, finding_id, now, renewed=True)
    conn.execute(
        "UPDATE findings SET accepted_by = ?, accepted_at = ?, accepted_note = ?, accepted_until = ?,"
        " accepted_owner = ? WHERE id = ?",
        (username, now, note, until, owner, finding_id),
    )


UNACCEPT = "accepted_by = NULL, accepted_at = NULL, accepted_note = NULL, accepted_until = NULL, accepted_owner = NULL"


def unaccept(conn, finding_id: int, by: str | None = None) -> None:
    with transaction(conn):
        unaccept_within(conn, finding_id, by)


def unaccept_within(conn, finding_id: int, by: str | None = None) -> None:
    """``unaccept``, in the caller's transaction."""
    _end_acceptance(conn, finding_id, datetime.now(UTC).strftime(ISO), renewed=False, by=by)
    conn.execute(f"UPDATE findings SET {UNACCEPT} WHERE id = ?", (finding_id,))


# -- Past acceptances (migration 0079) ----------------------------------------------------------------
#
# A finding's row holds the acceptance it has now. The ones before it, renewed or withdrawn, are kept in
# finding_acceptances, so a figure for an earlier day is judged with the risks accepted then.


def _end_acceptance(
    conn, finding_id: int, now: str, renewed: bool, returned: bool = False, by: str | None = None
) -> None:
    """Keep the acceptance the finding's row has, if any, before another takes its place or it's withdrawn."""
    conn.execute(
        "INSERT INTO finding_acceptances"
        " (finding_id, tenant_id, accepted_by, accepted_at, accepted_note, accepted_until, ended_at, renewed,"
        " returned, ended_by, owner)"
        " SELECT id, tenant_id, accepted_by, accepted_at, accepted_note, accepted_until, ?, ?, ?, ?,"
        " (SELECT username FROM users WHERE users.id = accepted_owner) FROM findings"
        " WHERE id = ? AND accepted_at IS NOT NULL",
        (now, int(renewed), int(returned), by, finding_id),
    )


def past_acceptances(conn, tenant_ids: Collection[int]) -> list:
    """The acceptances of these clients' findings that were renewed or withdrawn, oldest first."""
    marks = ",".join("?" * len(tenant_ids))
    return conn.execute(
        f"SELECT * FROM finding_acceptances WHERE tenant_id IN ({marks}) ORDER BY accepted_at, id", tuple(tenant_ids)
    ).fetchall()


def acceptances(conn, tenant_ids: Collection[int]) -> dict[int, list[tuple[str, str | None]]]:
    """When each finding of these clients was an accepted risk, past and present, by the finding's id: from, and
    until (its review date, or when it was renewed or withdrawn; None with no end)."""
    out: dict[int, list[tuple[str, str | None]]] = {}
    marks = ",".join("?" * len(tenant_ids))
    for r in conn.execute(
        "SELECT id AS finding_id, accepted_at, accepted_until AS until FROM findings"
        f" WHERE accepted_at IS NOT NULL AND tenant_id IN ({marks})"
        " UNION ALL SELECT finding_id, accepted_at, MIN(IFNULL(accepted_until, ended_at), ended_at)"
        f" FROM finding_acceptances WHERE tenant_id IN ({marks})",
        (*tenant_ids, *tenant_ids),
    ):
        out.setdefault(r["finding_id"], []).append((r["accepted_at"], r["until"]))
    return out


def accepted_at(spans: Collection[tuple[str, str | None]], at: str) -> bool:
    """Whether a finding with these ``acceptances`` was an accepted risk at ``at``."""
    return any(start <= at and (until is None or until > at) for start, until in spans)


def may_miss(conn, at: str) -> str:
    """What to say beside a figure for a day before past acceptances were kept, or nothing."""
    since = conn.execute("SELECT value FROM settings WHERE key = 'acceptances_since'").fetchone()
    if since is None or at >= since["value"]:
        return ""
    return (
        f"Before {day(since['value'])}, Office Sentry kept only a risk's latest acceptance. Earlier ones come from the"
        " activity log, so one may be missing here, or counted after its review date."
    )


# -- Acting on a finding (migration 0048) -------------------------------------------------------------
#
# What the team does with a finding, kept on its row in Office Sentry's own database and never written to a
# client's tenant: a staff note, who on the team holds it, and a snooze that keeps it out of Today for a
# while. None of it reaches a client's reports, PDFs, emails or pages.

NOTE_LENGTH = 2000


UNHAND = (
    "handed_to = NULL, handed_by = NULL, handed_at = NULL, do_by = NULL, in_hand_by = NULL, in_hand_at = NULL,"
    " also_handed = NULL"
)
TEAM = frozenset(
    ["handed_to", "handed_by", "handed_at", "do_by", "in_hand_by", "in_hand_at", "also_handed"]
    + ["snoozed_until", "snoozed_by", "snoozed_at"]
)
UNSNOOZE = "snoozed_until = NULL, snoozed_by = NULL, snoozed_at = NULL"
UNOUTSIDE = "outside_by = NULL, outside_at = NULL, outside_note = NULL"


def note(conn, finding_id: int, text: str | None, by: str) -> None:
    """Keep a staff note on the finding, replacing the last one. Empty text removes it."""
    text = (text or "").strip()[:NOTE_LENGTH]
    if text:
        conn.execute(
            "UPDATE findings SET note = ?, note_by = ?, note_at = ? WHERE id = ?",
            (text, by, datetime.now(UTC).strftime(ISO), finding_id),
        )
    else:
        conn.execute("UPDATE findings SET note = NULL, note_by = NULL, note_at = NULL WHERE id = ?", (finding_id,))


def hand(conn, finding_id: int, to_user_id: int | None, by: str) -> None:
    """Hand the finding to a colleague (an enabled staff account), or to nobody. Whether that colleague may
    see the client is the caller's check (``web/finding.holders``): this only refuses what no caller could
    mean, a client account or a disabled or unknown one."""
    if to_user_id is None:
        conn.execute(f"UPDATE findings SET {UNHAND} WHERE id = ?", (finding_id,))
        return
    row = conn.execute(
        "SELECT 1 FROM users WHERE id = ? AND role <> 'client' AND disabled = 0", (to_user_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"not an enabled staff account: {to_user_id}")
    conn.execute(
        "UPDATE findings SET handed_to = ?, handed_by = ?, handed_at = ?, in_hand_by = NULL, in_hand_at = NULL,"
        " also_handed = NULL WHERE id = ?",
        (to_user_id, by, datetime.now(UTC).strftime(ISO), finding_id),
    )


def do_by(conn, finding_id: int, day: str | None) -> None:
    """The day whoever holds the finding should have it done by (YYYY-MM-DD), or no day (None)."""
    conn.execute("UPDATE findings SET do_by = ? WHERE id = ?", (day, finding_id))


def in_hand(conn, finding_id: int, by: str | None) -> None:
    """Say that ``by`` says it's being dealt with, or (None) that it isn't after all."""
    at = datetime.now(UTC).strftime(ISO) if by else None
    conn.execute("UPDATE findings SET in_hand_by = ?, in_hand_at = ? WHERE id = ?", (by, at, finding_id))


def outside(conn, finding_id: int, by: str | None, note: str = "") -> None:
    """Say it isn't part of what the client pays for, or (None) that it is after all. It's a note for the team and no
    more: the finding stays open, and everything that counts findings, or judges a check, does so as before."""
    if by is None:
        conn.execute(f"UPDATE findings SET {UNOUTSIDE} WHERE id = ?", (finding_id,))
        return
    conn.execute(
        "UPDATE findings SET outside_by = ?, outside_at = ?, outside_note = ? WHERE id = ?",
        (by, datetime.now(UTC).strftime(ISO), note, finding_id),
    )


def snooze(conn, finding_id: int, until: str | None, by: str) -> None:
    """Keep the finding out of Today until ``until`` (an ISO timestamp in UTC), or end a snooze (None)."""
    if until is None:
        conn.execute(f"UPDATE findings SET {UNSNOOZE} WHERE id = ?", (finding_id,))
        return
    conn.execute(
        "UPDATE findings SET snoozed_until = ?, snoozed_by = ?, snoozed_at = ? WHERE id = ?",
        (until, by, datetime.now(UTC).strftime(ISO), finding_id),
    )


def keep(conn, finding_id: int, **values) -> None:
    """Set what the team said of the finding, all at once (``jobs.py``)."""
    if unknown := values.keys() - TEAM:
        raise ValueError(f"not what the team says of a finding: {sorted(unknown)}")
    conn.execute(
        f"UPDATE findings SET {', '.join(f'{name} = ?' for name in values)} WHERE id = ?",
        (*values.values(), finding_id),
    )


def is_snoozed(row, now: datetime | None = None) -> bool:
    until = row["snoozed_until"]
    return bool(until) and until > (now or datetime.now(UTC)).strftime(ISO)


TOO_OLD = timedelta(days=8)  # a week's collections, and a day to spare
# Its pass is only given when everything was read: what it keeps is for a licence that may come back.
READ_IN_FULL = frozenset({"admin_routes"})


def unsure(snap: TenantSnapshot, result: RuleResult, now: datetime) -> str:
    """Why a check that passed can't be promised to be fine, or "": some of what it's about wasn't read, or not lately.
    The check matrix still shows the pass; ``our_standard`` and the evidence (``schemes.context``) count it as not
    read."""
    if result.status != "pass":
        return ""
    if result.keep and result.key not in READ_IN_FULL:
        return result.summary
    runs = [snap.runs[source] for source in sorted(result.read) if source in snap.runs]
    if any(run["status"] == "partial" and store.says(snap.conn, run["id"], UNANSWERED) for run in runs):
        return "Microsoft didn't answer for part of it"
    return too_old(min((run["finished_at"] for run in runs), default=""), now)


def too_old(read: str, now: datetime) -> str:
    """Why what was read at ``read`` can't say how things are at ``now``, or ""."""
    if read and read < (now - TOO_OLD).strftime("%Y-%m-%dT%H:%M:%SZ"):
        return f"Last read on {day(read)}, too long ago to say how it is now"
    return ""
