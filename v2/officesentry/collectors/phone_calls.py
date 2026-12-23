"""What Teams calls to and from outside phone numbers cost, and who made them, as monthly totals (``phone_calls``).

Needs CallRecord-PstnCalls.Read.All, added in Office Sentry 2.10 (``permission_batch``): the narrow one, which opens the
two call logs and nothing else. CallRecords.Read.All would open every call and meeting, so it's never asked for or
fallen back on. Until the client approves it, nothing is read and the status says waiting, so the run doesn't fail.

Microsoft's rows name both people on a call. They're added up a page at a time and dropped: a row never goes in the
database, a log line, a warning or an error. This month is read again every time, since Microsoft takes a day or two to
list a call, and last month until its first few days are past. A read that goes wrong fails the run, so the last good
totals stay instead of lower ones.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from .. import phone_calls as calls
from .. import phone_numbers, retention, store
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..phone_calls import PERMISSION
from .base import Collector, RunContext, register
from .batch_reads import READ, UNLICENSED, WAITING
from .connection import awaiting, granted
from .phone_numbers import REFUSED

PLAN_CALLS = "/communications/callRecords/getPstnCalls(fromDateTime={},toDateTime={})"
DIRECT_CALLS = "/communications/callRecords/getDirectRoutingCalls(fromDateTime={},toDateTime={})"
MAX_PAGES = 300  # a month's, for each log: 1,000 calls a page
BACK = 2  # months before this one read on the first collection, or after a gap
SETTLED = 4  # the day of the month by which Microsoft has listed all of last month's calls


def _now() -> datetime:
    return datetime.now(UTC)


@register
class PhoneCalls(Collector):
    key = "phone_calls"
    title = "Teams phone calls"
    description = "What calls to and from outside numbers cost each month and who made them, as totals only."
    permissions = (PERMISSION,)

    def collect(self, ctx: RunContext) -> None:
        today = _now().date()
        before = self._before(ctx)
        if awaiting(ctx, PERMISSION):
            ctx.log(f"Waiting for the client to approve {PERMISSION}; phone calls are skipped")
            self._store(ctx, before, WAITING)
            return
        own = self._own_numbers(ctx)
        this = f"{today:%Y-%m}"
        try:
            for month in [calls.month_back(this, n) for n in range(BACK, -1, -1)]:
                if before[calls.MONTH].get(month, {}).get("final"):
                    continue
                totals, cut = self._month(ctx, month, today, own or {})
                if cut:
                    ctx.truncated = True
                    ctx.warn(f"There were more calls in {month} than Office Sentry reads, so its totals are too low")
                for kind in calls.CALL_KINDS:  # what was stored for the month goes: this is all of it
                    before[kind] = {k: v for k, v in before[kind].items() if k[:7] != month}
                final = month < calls.month_back(this, 1) or (month < this and today.day >= SETTLED)
                for kind, rows in totals.objects(cut=cut, final=final, numbers=own is not None).items():
                    before[kind].update(rows)
                ctx.log(f"Added up the phone calls of {month}")
        except LicenseRequired as exc:
            ctx.log(f"The tenant has no Teams Phone: {exc.message}")
            self._store(ctx, before, UNLICENSED)
            return
        except PermissionMissing as exc:
            if granted(ctx, PERMISSION):
                ctx.warn(f"Microsoft refused the phone calls although {PERMISSION} is approved: {exc.message}")
                self._store(ctx, before, REFUSED)
            else:
                ctx.log(f"Phone calls skipped: {PERMISSION} isn't approved yet ({exc.message})")
                self._store(ctx, before, WAITING)
            return
        except GraphError as exc:
            if exc.status != 404:
                raise
            ctx.log(f"The tenant has no Teams phone calls: {exc.message}")
            self._store(ctx, before, UNLICENSED)
            return
        self._store(ctx, before, READ)

    # -- What's kept ------------------------------------------------------------------------------------

    @staticmethod
    def _before(ctx: RunContext) -> dict[str, dict[str, dict]]:
        """The totals the last collection left, by kind and ID."""
        run = store.latest_run(ctx.conn, ctx.tenant["id"], calls.COLLECTOR)
        return {
            kind: {
                o["_id"]: {k: v for k, v in o.items() if not k.startswith("_")}
                for o in (store.run_objects(ctx.conn, run["id"], kind) if run else [])
            }
            for kind in calls.CALL_KINDS
        }

    @staticmethod
    def _store(ctx: RunContext, totals: dict[str, dict[str, dict]], state: str) -> None:
        """Store every total that's still to be kept, whether or not this time's read worked."""
        now = _now()
        first = {
            calls.MONTH: calls.month_back(f"{now:%Y-%m}", calls.MONTHS_KEPT - 1),
            **dict.fromkeys(retention.CALL_KINDS, retention.first_call_month(ctx.conn, ctx.tenant["id"], now)),
        }
        for kind, rows in totals.items():
            ctx.objects(kind, [(k, v) for k, v in rows.items() if not calls.expired(k, first[kind])])
        ctx.objects(calls.STATUS, [("status", {"state": state})])

    @staticmethod
    def _own_numbers(ctx: RunContext) -> dict[str, str] | None:
        """The client's own numbers and their IDs, from the last whole list; None when there isn't one."""
        run = store.latest_run(ctx.conn, ctx.tenant["id"], phone_numbers.COLLECTOR)
        found = store.run_objects(ctx.conn, run["id"], "phone_numbers_status") if run else []
        if not found or found[0].get("state") != READ or found[0].get("cut"):
            return None
        rows = store.run_objects(ctx.conn, run["id"], "phone_number")
        return {number: r["_id"] for r in rows if (number := calls.digits(r.get("number")))}

    # -- Reading ------------------------------------------------------------------------------------------

    def _month(self, ctx: RunContext, month: str, today: date, own: dict[str, str]) -> tuple[calls.MonthTotals, bool]:
        first, after = _first(month), _first(calls.month_back(month, -1))
        end = min(after, today + timedelta(days=1))  # the day after the last one wanted
        totals = calls.MonthTotals(month, own)
        # The first log's last day is included, the second's isn't.
        plan = self._read(ctx, PLAN_CALLS.format(first, end - timedelta(days=1)), totals.add_plan_calls)
        direct = self._read(ctx, DIRECT_CALLS.format(first, end), totals.add_direct_calls)
        return totals, plan or direct

    @staticmethod
    def _read(ctx: RunContext, path: str, add) -> bool:
        """Give each page's rows to ``add`` and forget them. Whether there was more than ``MAX_PAGES``."""
        url = path
        for _ in range(MAX_PAGES):
            data = ctx.graph.get(url)
            rows = data.get("value") if isinstance(data, dict) else None
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                raise GraphError(200, "UnexpectedAnswer", "Microsoft's answer wasn't a list of calls")
            add(rows)
            url = data.get("@odata.nextLink")
            if not url:
                return False
        return True


def _first(month: str) -> date:
    return date(int(month[:4]), int(month[5:7]), 1)
