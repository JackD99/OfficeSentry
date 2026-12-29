"""Mailbox holds and archiving: which mailboxes keep mail (litigation hold, retention policies, archive) and
which should.

Reads the mailbox rows from ``collectors/exchange.py`` (ArchiveStatus, LitigationHoldEnabled, InPlaceHolds),
the organisation's retention policies (its InPlaceHolds) and the sizes from ``collectors/mail_usage.py``. Hold
dates, policy names and archive sizes aren't read, so they aren't shown.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ..collectors.exchange import SYSTEM_MAILBOX_TYPES
from ..licences import last_sign_in
from ..mailflow import org_holds, retention_hold
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from ..values import as_text
from .data_reports import DataReport, Rows, Section, Tile, _type
from .mail_reports import NOT_COLLECTED, _no_exchange, _size
from .registry import report
from .set_aside import NoLicence

GB = 1024**3
# A mailbox without an archive is "large" at 80% of what it may send (40 GB of a 50 GB quota), or at
# 40 GB when Exchange reported no quota.
NEAR_QUOTA = 0.8
LARGE_BYTES = 40 * GB

EVERY = "Every mailbox"
LEAVERS = "Leavers without a hold"
LARGE = "Large mailboxes without an archive"


def _archive_on(box: dict, size: dict) -> bool:
    status = box.get("ArchiveStatus")
    if status is None:
        return bool(size.get("archive"))
    return status not in ("", "None")


def _on_hold(box: dict, size: dict) -> bool:
    hold = box.get("LitigationHoldEnabled")
    return bool(size.get("litigationHold") if hold is None else hold)


def _account(user: dict | None) -> str:
    if user is None:
        return "Not found in the directory"
    return "Active" if user.get("accountEnabled") else "Sign-in blocked"


def _leaver(box: dict, user: dict | None, now: datetime) -> str | None:
    """Why this mailbox looks like someone who has left, or None. A shared one that's signed in to these days is in use,
    by a scanner or a team."""
    if user is None:
        return None
    kind = box.get("RecipientTypeDetails")
    if kind == "UserMailbox" and not user.get("accountEnabled"):
        return "Sign-in blocked"
    last = last_sign_in(user) if kind == "SharedMailbox" else None
    if last and last < now - timedelta(days=30):
        return "Shared mailbox that was signed in to as a person (likely converted from a leaver)"
    return None


def _large(size: dict) -> tuple[bool, float | None]:
    total, quota = size.get("totalBytes"), size.get("sendQuotaBytes")
    if total is None:
        return False, None
    if quota:
        return total >= NEAR_QUOTA * quota, total / quota
    return total >= LARGE_BYTES, None


@report(
    "mailbox-holds",
    "Mailbox holds and archiving",
    "Which mailboxes are on litigation hold or have an archive, leavers' mailboxes that aren't "
    "held, and large mailboxes that need an archive.",
    ("mailboxes", "users", "mailbox_usage"),
    group="email",
    order=60,
    keywords="litigation hold archive retention ediscovery",
)
def holds(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    boxes = snap.objects("mailboxes", "mailbox")
    if boxes is None:
        report.unavailable = NOT_COLLECTED
        return
    if _no_exchange(snap):
        report.unavailable = NoLicence("This tenant has no Exchange Online licence.")
        return
    boxes = [m for m in boxes if m.get("RecipientTypeDetails") not in SYSTEM_MAILBOX_TYPES]
    users = {u["_id"]: u for u in snap.objects("users", "user") or []}
    size_rows = snap.objects("mailbox_usage", "mailbox_size")
    sizes = {s.get("mailboxId"): s for s in size_rows or []}

    every = Section(
        EVERY,
        ["Mailbox", "Type", "Account", "Litigation hold", "Retention or eDiscovery hold", "Archive", "Mailbox size"],
        empty="No mailboxes.",
        drifts=("Mailbox size",),
    )
    leavers = Section(
        LEAVERS,
        ["Mailbox", "Type", "Why it looks like a leaver", "Archive", "Mailbox size"],
        drifts=("Mailbox size",),
        empty="Every leaver's mailbox is on hold, or there are no leavers.",
        needs=("users",),
    )
    large = Section(
        LARGE,
        ["Mailbox", "Type", "Mailbox size", "Stops sending at", "Used"],
        drifts=("Mailbox size", "Used"),
        empty="No mailbox without an archive is close to its quota.",
        needs=("mailbox_usage",),
    )
    org = org_holds(snap)
    held = kept = archived = 0
    read_holds = False
    for m in sorted(boxes, key=lambda m: as_text(m.get("PrimarySmtpAddress")).lower()):
        size = sizes.get(m["_id"]) or {}
        user = users.get(m.get("ExternalDirectoryObjectId"))
        hold, archive = _on_hold(m, size), _archive_on(m, size)
        policy = retention_hold(m, org)
        held += hold
        kept += bool(policy)
        read_holds |= policy is not None
        archived += archive
        address, kind, total = (
            m.get("PrimarySmtpAddress"),
            _type(m.get("RecipientTypeDetails")),
            _size(size.get("totalBytes")),
        )
        why = _leaver(m, user, now)
        unheld = why and not hold and not policy
        if unheld:
            leavers.add([address, kind, why, archive, total], "medium")
        every.add(
            [address, kind, _account(user), hold, "Not read" if policy is None else policy, archive, total],
            "medium" if unheld else None,
        )
        big, used = _large(size)
        if big and not archive:
            large.add(
                [
                    address,
                    kind,
                    total,
                    _size(size.get("sendQuotaBytes")) or "No limit",
                    f"{used:.0%}" if used is not None else "",
                ],
                "low",
            )

    n = len(boxes)
    retention = (
        f", {kept} {verb(kept, 'is', 'are')} kept by a retention policy or eDiscovery hold," if read_holds else ""
    )
    every.intro = (
        f"{held} of {plural(n, 'mailbox')} {verb(held, 'is', 'are')} on litigation hold{retention} and "
        f"{archived} {verb(archived, 'has', 'have')} an archive turned on."
    )
    leavers.intro = (
        f"{plural(len(leavers.rows), 'mailbox')} of people who seem to have left "
        f"{verb(len(leavers.rows), 'is', 'are')} on no hold: not litigation hold, and no retention policy "
        "or eDiscovery hold that keeps mail. A hold keeps every message, "
        "including deleted ones, after the leaver's licence is removed or the mailbox is converted; "
        "without one, mail can be deleted and is gone for good once the licence goes. If the client "
        "needs to keep a leaver's mail, put the mailbox on hold (Exchange admin centre, Recipients > "
        "Mailboxes > the mailbox > Others > Manage litigation hold) before removing the licence."
    )
    if size_rows is not None:
        large.intro = (
            f"{plural(len(large.rows), 'mailbox')} without an archive "
            f"{verb(len(large.rows), 'is', 'are')} over {NEAR_QUOTA:.0%} of quota (or over "
            f"{LARGE_BYTES // GB} GB). Turning on the archive moves old mail out of the mailbox before "
            "sending stops."
        )

    report.tiles = [
        Tile(
            "Mailboxes on litigation hold",
            f"{held} of {n}",
            "Mail kept even if deleted",
            rows=Rows(EVERY, {"Litigation hold": "Yes"}),
        ),
        Tile(
            "Archive turned on",
            f"{archived} of {n}",
            "Mailboxes with an online archive",
            rows=Rows(EVERY, {"Archive": "Yes"}),
        ),
        Tile(
            "Leavers' mailboxes without a hold",
            len(leavers.rows),
            "Blocked or converted, on no hold",
            "warn" if leavers.rows else "ok",
            Rows(LEAVERS),
            needs=("users",),
        ),
    ]
    report.sections = [every, leavers, large]
