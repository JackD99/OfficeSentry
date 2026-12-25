"""Windows 365 Cloud PCs: who has one, its plan, state and when it was last used, and the ones nobody uses with what
they cost.

Reads what ``collectors/cloud_pcs.py`` stores (through ``cloud_pcs``) with the people in Users and the licences the
tenant subscribes to, so nothing here calls Microsoft. A Cloud PC Microsoft gives no sign-in for is never counted as
unused; it's counted separately.
"""

from __future__ import annotations

from datetime import datetime

from .. import cloud_pcs as cpc
from .. import clouds
from ..devices import parse_ts
from ..licences import load_prices
from ..permission_batch import waiting_text
from ..snapshot import TenantSnapshot
from ..text import day, plural, verb
from .data_reports import Chart, DataReport, Rows, Section, Tile, metric_trend
from .identity_reports import Money
from .monthly_review import setting
from .registry import report
from .set_aside import NoLicence

UNUSED = "Cloud PCs nobody uses"
EVERY = "Cloud PCs"
NOT_COLLECTED = 'Cloud PCs haven\'t been collected yet. Refresh "Windows 365 Cloud PCs" on the client page.'
NO_WINDOWS_365 = NoLicence("This tenant doesn't have Windows 365, so there are no Cloud PCs to show.")
FAILED = "Cloud PCs couldn't be read; see the Windows 365 Cloud PCs collection's log."
NOT_AVAILABLE = "Not available"
NO_SIGN_IN = "No sign-in recorded"


def _last_used(pc: cpc.CloudPc, known: bool) -> str:
    if not known:
        return NOT_AVAILABLE
    return pc.last_used.date().isoformat() if pc.last_used else NO_SIGN_IN


def _state(pc: cpc.CloudPc) -> str:
    """Its state, with the day Microsoft removes one whose licence has gone."""
    if pc.leaving:
        return f"{cpc.GRACE}, removed on {day(pc.leaving.date().isoformat())}"
    return pc.state


@report(
    "cloud-pcs",
    "Windows 365 Cloud PCs",
    "Who has a Cloud PC, its plan, state and when it was last used, and the ones nobody uses with what they cost.",
    ("cloud_pcs", "users", "tenant_profile"),
    group="tenant",
    order=57,
    uses=("licences",),
    keywords="windows 365 w365 cloudpc cloud pc virtual desktop vdi enterprise business frontline unused idle "
    "licence waste provisioning grace period last login",
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := clouds.missing(clouds.of(snap.tenant), cpc.COLLECTOR):
        out.unavailable = why
        return
    status = cpc.status(snap)
    if status is None:
        out.unavailable = NOT_COLLECTED
        return
    state = status.get("state")
    if state == "waiting":
        out.unavailable = waiting_text(snap.tenant["name"], [cpc.PERMISSION])
        return
    if state == "unavailable":
        out.unavailable = NO_WINDOWS_365
        return
    if state != "read":
        out.unavailable = FAILED
        return

    known = status.get("lastUse") is True
    out.parts = {"last use": "read" if known else "failed"}
    pcs = cpc.cloud_pcs(snap)
    skus = [
        s for s in snap.objects("tenant_profile", "subscribed_sku") or [] if isinstance(s.get("skuPartNumber"), str)
    ]
    prices = load_prices(snap.conn, snap.tenant)
    currency = setting(snap.conn, "currency", "GBP")

    def cost(pc: cpc.CloudPc) -> object:
        if pc.shared:
            return "Shared licence"
        price = cpc.price(pc, skus, prices)
        return "Not priced" if price is None else Money(price, currency)

    unused = Section(
        UNUSED,
        ["Cloud PC", "User", "Plan", "Last used", "Why", "Cost / month"],
        intro=f"Not signed in to for {cpc.UNUSED_DAYS} days or more, or its user's account is blocked or gone. Ask "
        "whether it's still needed first: taking the licence back removes the Cloud PC and what's saved on it.",
        empty="Every Cloud PC with a recorded sign-in is being used." if known else "None found.",
    )
    every = Section(
        EVERY,
        ["Cloud PC", "User", "Plan", "State", "Last used", "Cost / month", "Set up", "Image", "Policy"],
        intro="Every Cloud PC. Ones that failed or are about to be removed come first.",
        empty="No Windows 365 Cloud PCs.",
        optional=("Set up", "Image", "Policy"),
        chart=Chart("Plan"),
    )
    idle, never, failed, leaving = [], 0, 0, 0
    rows = []
    read = snap.read_at(cpc.COLLECTOR, now)
    for pc in pcs:
        why = pc.unused(read)
        if why:
            idle.append(pc)
            unused.add([pc.name, pc.user, pc.plan, _last_used(pc, known), why, cost(pc)], "medium")
        elif known and pc.usable and pc.last_used is None:
            never += 1
        flag = None
        if pc.state == cpc.FAILED:
            failed, flag = failed + 1, "high"
        elif pc.leaving or pc.state == cpc.GRACE:
            leaving, flag = leaving + 1, "low"
        setup = parse_ts(pc.row.get("provisioned"))
        rows.append(
            (
                (flag is None, flag != "high", pc.name.lower()),
                [
                    pc.name,
                    pc.user,
                    pc.plan,
                    _state(pc),
                    _last_used(pc, known),
                    cost(pc),
                    setup.date().isoformat() if setup else "",
                    pc.row.get("image") or "",
                    pc.row.get("policy") or "",
                ],
                flag,
            )
        )
    for _, row, flag in sorted(rows, key=lambda r: r[0]):
        every.add(row, flag)
    out.sections = [unused, every]
    out.facts = {
        "known": known,
        "never": never,
        "idle": [
            {"id": pc.id, "name": pc.name, "why": why, "cost": None if pc.shared else cpc.price(pc, skus, prices)}
            for pc in idle
            if (why := pc.unused(read))
        ],
    }

    people = len({pc.user.lower() for pc in pcs if pc.user})
    out.tiles = [
        Tile(
            EVERY,
            len(pcs),
            f"For {plural(people, 'person', 'people')}" if people else ("" if pcs else "None in this tenant"),
            rows=Rows(EVERY),
            trend=metric_trend(snap, "cloud_pcs.count", now),
        ),
        Tile(
            "Unused Cloud PCs",
            len(idle) if known or idle else "Not known",
            f"No sign-in for {cpc.UNUSED_DAYS} days, or the account is blocked or gone",
            ("warn" if idle else "ok") if known or idle else None,
            Rows(UNUSED),
        ),
    ]
    wasted = [cpc.price(pc, skus, prices) for pc in idle if not pc.shared]
    priced = [p for p in wasted if p is not None]
    if idle:
        out.tiles.append(
            Tile(
                "Unused Cloud PC cost / month",
                Money(sum(priced), currency) if priced else "Not priced",
                "What the unused ones' licences cost"
                if len(priced) == len(wasted)
                else "Some licences have no price yet: add one on the Licence prices page",
                "warn" if priced else None,
                Rows(UNUSED),
            )
        )
    if failed or leaving:
        out.tiles.append(
            Tile(
                "Failed or being removed",
                failed + leaving,
                f"{failed} failed, {leaving} in {verb(leaving, 'its', 'their')} grace period",
                "bad" if failed else "warn",
                Rows(EVERY, {every.flag_name: ["high", "low"]}),
            )
        )
    if not known:
        out.notes.append(
            "Last used: not available. Microsoft didn't say when these Cloud PCs were last used, so only ones whose "
            "user's account is blocked or gone are listed as unused."
        )
    elif never:
        out.notes.append(
            f"Microsoft has no sign-in for {plural(never, 'other Cloud PC')}, so {verb(never, 'it is', 'they are')}n't "
            f'counted as unused. {verb(never, "It shows", "They show")} "{NO_SIGN_IN}" below: check '
            f"{verb(never, 'it', 'each')} is needed."
        )
    out.footnote = (
        "From Windows 365. The cost is the tenant's licence of the same size at your prices. Frontline Cloud PCs "
        "share licences, so none has a cost of its own. Change or remove Cloud PCs in the Intune admin center "
        "(Devices > Windows 365); Office Sentry only reads them."
    )
