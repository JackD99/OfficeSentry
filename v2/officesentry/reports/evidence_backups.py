"""What packs say about backups: which backup product is connected to the client's Microsoft 365, and no more.

An app that signs in doesn't show that a backup worked, what it covers or whether it can be restored, so nothing here
ever answers the question: it stays for the engineer, with the product's name in the blank for them to confirm where one
is working. A product that stopped signing in, or was switched off, argues against a Yes. Finding none doesn't, since
some can't be seen.
"""

from __future__ import annotations

from datetime import UTC, datetime

from .. import client_backups
from ..client_backups import APPS, CONNECTED, NEVER, OFF, QUIET, REPLACED, WORKING, Product
from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from ..text import day
from .evidence_base import NOT_KNOWN, Seen
from .monthly_review import STALE_AFTER

UNREAD = "Backups aren't visible in Microsoft 365 data. Answer from the backup product's records."
RECORDS = "Check the backup product's records."
CAVEAT = "That doesn't show a backup worked or can be restored: check the backup product's records."
NONE = (
    "No backup product that Office Sentry recognises is connected to Microsoft 365. One could still be in use that "
    "it can't see."
)
PRODUCT = "[backup product or provider]"
TEMPLATE = (
    "Microsoft 365 data (Exchange Online mail, OneDrive, SharePoint and Teams) is backed up [daily] by "
    f"{PRODUCT} to storage separate from Microsoft 365. Backups are kept for [retention "
    "period], are [immutable or offline], and use credentials separate from the Microsoft 365 administrator "
    "accounts. Restores were last tested on [date]."
)


def answer(snap: TenantSnapshot, results: dict, now: datetime | None = None):
    now = now or datetime.now(UTC)
    found = client_backups.look(snap, client_backups.added(snap.conn), now)
    run = snap.runs.get(APPS)
    if found is None or run is None or (not found.products and run["truncated"]):
        return NOT_KNOWN, UNREAD
    read = parse_ts(run["finished_at"])
    dated = f" That was on {day(run['finished_at'])}." if read is None or read < now - STALE_AFTER else ""
    if found.main is None:
        return NOT_KNOWN, f"{NONE}{dated} Answer from the backup product's records.", Seen(f"{NONE}{dated}")
    working = [p for p in found.products if p.state in WORKING]
    said = " ".join(_said(p) for p in working or found.products) + dated
    said += f" {CAVEAT if working else RECORDS}"
    # Square brackets are how the text marks what's left to fill in, so a name can't bring its own.
    name = " and ".join(p.name.replace("[", "(").replace("]", ")") for p in working)
    return (
        NOT_KNOWN,
        said,
        Seen(said, TEMPLATE.replace(PRODUCT, f"[{name}, once checked]") if working else "", worry=not working),
    )


def _said(p: Product) -> str:
    last = f"last signed in on {day(p.last.isoformat())}" if p.last else ""
    if p.state == CONNECTED:
        return f"{p.name} is connected to Microsoft 365 and {last}."
    if p.state == QUIET:
        return f"{p.name} is connected to Microsoft 365 but {last}."
    if p.state == NEVER:
        return f"{p.name} is connected to Microsoft 365 but has no sign-in on record."
    if p.state == OFF:
        return f"{p.name}'s app is switched off in Microsoft 365" + (f"; it {last}." if last else ".")
    if p.state == REPLACED:
        return f"{p.name}'s app in Microsoft 365 is an old one its maker has replaced."
    return f"{p.name} is connected to Microsoft 365. When it last signed in isn't known."
