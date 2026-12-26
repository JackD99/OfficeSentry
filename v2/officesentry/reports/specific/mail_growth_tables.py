"""How much bigger, smaller or busier each mailbox is than it was. Microsoft only says how things are now, so what they
were comes from the readings Office Sentry keeps (``state_history.py``)."""

from __future__ import annotations

from datetime import datetime, timedelta

from ... import state_history
from ...checks.storage import no_sizes
from ...devices import parse_ts
from ...formatting import day
from ...snapshot import TenantSnapshot
from ...usage import COLLECTOR as USAGE
from ...values import as_text
from .. import mailbox_trend as trend
from ..data_reports import DataReport, Section
from ..mail_reports import _no_exchange, _size
from ..registry import source
from .mail_tables import BOTH, NO_EXCHANGE, NOT_KNOWN, _kind, _Known

# -- Who sends far more than they did ------------------------------------------------------------

BEFORE = 30  # days between the two counts, each of 30 days, so none is counted twice
OLDEST = 45  # a count older than this is another season's
JUMP, LEAST = 3, 200  # three times as many as before, and at least this many: a busy week isn't a stolen account


@source(
    "mail-sent-more",
    "Email each person sends, and sent before",
    "How many messages each person sent in Microsoft's last 30 days, beside the count from a month earlier.",
    (USAGE, "users"),
    needs=BOTH,
    dated=False,
)
def mail_sent_more(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    people = snap.objects(USAGE, "user_usage")
    if people is None:
        out.unavailable = "Microsoft 365 usage hasn't been collected yet."
        return
    status = (snap.objects(USAGE, "usage_status") or [{}])[0]
    if status.get("concealed"):
        out.unavailable = "Microsoft hides people's names in this client's usage reports, so nobody can be told apart."
        return
    read_at = parse_ts(snap.runs[USAGE]["finished_at"])
    since, until = ((read_at - timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%SZ") for d in (OLDEST, BEFORE))
    earlier = snap.conn.execute(
        "SELECT id, finished_at FROM runs WHERE tenant_id = ? AND collector = ? AND status = 'succeeded'"
        f" AND finished_at BETWEEN ? AND ? AND {state_history.READABLE} ORDER BY finished_at DESC, id DESC LIMIT 1",
        (snap.tenant["id"], USAGE, since, until),
    ).fetchone()
    table = Section(
        "Email sent, now and before",
        ["Person", "Account", "Sent in 30 days", "Sent a month earlier", "Times as many", "Sudden jump"],
        empty="Nobody's email was counted.",
        about=("Person",),
        drifts=("Sent in 30 days", "Sent a month earlier", "Times as many"),
    )

    def sent(row: dict | None) -> int | None:
        mail = (row or {}).get("email")
        return mail.get("sent") if isinstance(mail, dict) and isinstance(mail.get("sent"), int) else None

    before = {p["_id"]: p for p in state_history.objects_of(snap.conn, earlier["id"], "user_usage")} if earlier else {}
    known = _Known(snap)
    for p in people:
        count = sent(p)
        if count is None:
            continue
        old = sent(before.get(p["_id"]))
        label, user = known.names.person(as_text(p.get("upn")))
        times = round(count / old, 1) if old else ""
        jump = NOT_KNOWN if earlier is None else "Yes" if count >= LEAST and count >= JUMP * (old or 0) else "No"
        table.add(
            [label, known.account(user), count, "" if old is None else old, times, jump],
            person=user["_id"] if user else None,
        )
    if earlier is None:
        out.notes.append("What people sent before isn't known until there are 30 days of readings.")
    known.mark(table, {"users": ("Account",)})
    out.sections = [table]


# -- Mailboxes that shrank -----------------------------------------------------------------------


@source(
    "mailbox-size-before",
    "Each mailbox's size, now and before",
    "How big each mailbox was a month ago, and how many items have gone since.",
    ("mailbox_usage", "mailboxes", "users"),
    needs=BOTH,
    dated=False,
)
def mailbox_size_before(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    sizes = snap.objects("mailbox_usage", "mailbox_size")
    if sizes is None:
        out.unavailable = trend.NOT_COLLECTED
        return
    if _no_exchange(snap):
        out.unavailable = NO_EXCHANGE
        return
    if why := no_sizes(snap):
        out.unavailable = f"{why}, so how they've changed isn't known. The next collection asks again."
        return
    history, known = trend._collections(snap, now), _Known(snap)
    latest = history[-1][0] if history else now
    accounts = {m["_id"]: known.of(m) for m in known.boxes}
    base = trend._baseline(history, latest, trend.SPANS[0], True)
    table = Section(
        "Size against a month ago",
        ["Mailbox", "Type", "Account", "Size before", "Size now", "Smaller by", "Items before", "Items now"]
        + ["Items gone", "Compared with"],
        empty="No mailboxes to compare." if base else f"Not known until there are {trend.MIN_SPAN} days of sizes.",
        needs=("mailbox_usage",),
        about=("Mailbox",),
        drifts=("Size before", "Size now", "Smaller by", "Items before", "Items now", "Items gone"),
    )
    out.sections = [table]
    if base is None:
        return
    table.intro = f"Against the sizes read on {day(base[0])}. One that shrank had mail deleted, moved or archived."
    before = {m["_id"]: m for m in state_history.objects_of(snap.conn, base[1], "mailbox_size")}
    for m in sizes:
        old, held = before.get(m["_id"], {}), m.get("totalBytes")
        was = old.get("totalBytes")
        if not isinstance(held, int) or not isinstance(was, int):
            continue
        items = [x if isinstance(x, int) else NOT_KNOWN for x in (old.get("itemCount"), m.get("itemCount"))]
        user = accounts.get(m["_id"])
        table.add(
            [
                as_text(m.get("mailbox")) or m["_id"],
                _kind(m.get("mailboxType")),
                known.account(user),
                _size(was),
                _size(held),
                f"{max(round(100 * (was - held) / was), 0) if was else 0}%",
                *items,
                NOT_KNOWN if NOT_KNOWN in items else max(items[0] - items[1], 0),
                base[0].date().isoformat(),
            ],
            person=user["_id"] if user else None,
        )
    known.mark(table, {"users": ("Account",)})
