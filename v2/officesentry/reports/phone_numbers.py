"""Teams phone numbers: what each is used for, the ones held for nobody, and Calling Plan licences with no number.

Reads what ``collectors/phone_numbers.py`` stores (through ``phone_numbers``) with the people in Users and the licences
the tenant subscribes to, so nothing here calls Microsoft. Numbers are part-hidden here, before they reach a row,
unless an administrator chose to show them in full: the page, every download, All clients, What changed, the API and AI
assistants all read these rows. Nothing about calls belongs in this report, which more people can open.
"""

from __future__ import annotations

from datetime import datetime

from .. import clouds
from .. import phone_numbers as phones
from ..licences import currency, load_prices, sku_name
from ..permission_batch import waiting_text
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .data_reports import Chart, DataReport, Rows, Section, Tile, metric_trend
from .identity_reports import Money
from .registry import report
from .set_aside import NoLicence

UNUSED = "Numbers nobody uses"
NO_NUMBER = "Calling Plans without a number"
EVERY = "Phone numbers"
NOT_COLLECTED = 'Phone numbers haven\'t been collected yet. Refresh "Teams phone numbers" on the client page.'
NO_PHONE = NoLicence("This tenant doesn't have Teams Phone, so there are no phone numbers to show.")
REFUSED = (
    "Microsoft refused to list this client's phone numbers, although the permission is approved. See the Teams phone "
    "numbers collection's log."
)
FAILED = "Phone numbers couldn't be read; see the Teams phone numbers collection's log."


def _why_not(snap: TenantSnapshot, found: dict | None) -> str | None:
    if why := clouds.missing(clouds.of(snap.tenant), phones.COLLECTOR):
        return why
    if found is None:
        return NOT_COLLECTED
    state = found.get("state")
    if state == "read":
        return None
    if state == "waiting":
        return waiting_text(snap.tenant["name"], [phones.PERMISSION])
    return {"unlicensed": NO_PHONE, "refused": REFUSED}.get(state, FAILED)


@report(
    "phone-numbers",
    "Teams phone numbers",
    "Every phone number, what it's used for, the ones nobody uses, and Calling Plan licences with no number.",
    ("phone_numbers", "users", "tenant_profile"),
    group="tenant",
    order=58,
    uses=("licences",),
    keywords="telephone voice calling plan operator connect direct routing pstn did ddi unassigned unused auto "
    "attendant call queue resource account conferencing licence waste mcopstn mcoev",
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    status = phones.status(snap)
    if why := _why_not(snap, status):
        out.unavailable = why
        return
    cut = status.get("cut") is True
    full = phones.show_full(snap.conn, snap.tenant["id"])
    held = phones.numbers(snap)

    unused = Section(
        UNUSED,
        ["Number", "Why", "Was used by", "Provided by", "Place"],
        intro="Not assigned to anyone, or assigned to an account that's blocked or gone. Check a number isn't kept on "
        "purpose, for a new starter or to stop someone else getting it, before you give it up: it may not come back.",
        empty="Every number is assigned to someone or something in use." if held else "No Teams phone numbers.",
    )
    every = Section(
        EVERY,
        ["Number", "Used for", "Used by", "Provided by", "Place", "State", "Line"],
        intro="Every number and what it's assigned to. Ones Microsoft failed to assign or change come first.",
        empty="No Teams phone numbers.",
        optional=("Line",),
        chart=Chart("Used for"),
    )
    idle = unassigned = 0
    failed = []  # their states, as shown
    rows = []
    for n in held:
        number = phones.shown(n.number, full)
        if why := n.unused():
            idle += 1
            nobody = n.row.get("use") == phones.NOBODY
            unassigned += nobody
            unused.add([number, why, n.holder, n.kind, n.place], "low" if nobody else "medium")
        bad = n.row.get("state") in phones.FAILED_STATES
        failed += [n.state] if bad else []
        rows.append((not bad, [number, n.use, n.holder, n.kind, n.place, n.state, n.line], "medium" if bad else None))
    for _, row, flag in sorted(rows, key=lambda r: r[0]):
        every.add(row, flag)

    # A list that was cut says nothing about who has no number.
    without = None if cut else phones.without_a_number(snap, held)
    out.sections = [unused, every]
    out.facts = {"cut": cut, "users": snap.objects("users", "user") is not None}
    money, unpriced = 0.0, 0
    if without is not None:
        prices, code = load_prices(snap.conn, snap.tenant), currency(snap.conn)
        spare = Section(
            NO_NUMBER,
            ["Person", "Name", "Licence", "Sign-in", "Cost / month"],
            intro="People whose licence includes a Calling Plan but who have no phone number, so they can't make or "
            "take outside calls with it.",
            empty="Everyone with a Calling Plan has a number.",
        )
        for user, sku in without:
            price = prices.get(sku.get("skuPartNumber"))
            if price is None:
                unpriced += 1
            else:
                money += price
            spare.add(
                [
                    user.get("userPrincipalName") or "",
                    user.get("displayName") or "",
                    sku_name(sku.get("skuPartNumber")),
                    "Blocked" if user.get("accountEnabled") is False else "Allowed",
                    "Not priced" if price is None else Money(price, code),
                ],
                "medium",
            )
        out.sections.insert(1, spare)

    least = "At least " if cut else ""
    in_use = len(held) - idle
    out.tiles = [
        Tile(
            EVERY,
            f"{least}{len(held)}" if cut else len(held),
            f"{in_use} in use" if held else "None in this tenant",
            rows=Rows(EVERY),
            trend=metric_trend(snap, "phone_numbers.count", now),
        ),
        Tile(
            "Unused phone numbers",
            f"{least}{idle}" if cut else idle,
            f"{unassigned} not assigned, {idle - unassigned} with a blocked or deleted account",
            "warn" if idle else ("ok" if held and not cut else None),
            Rows(UNUSED),
        ),
    ]
    if without:
        out.tiles.append(
            Tile(
                "Calling Plans without a number",
                len(without),
                f"{Money(money, code)} a month"
                + (f", and {plural(unpriced, 'licence')} not priced" if unpriced else "")
                if unpriced < len(without)
                else "Not priced: add a price on the Licence prices page",
                "warn",
                Rows(NO_NUMBER),
            )
        )
    if failed:
        out.tiles.append(
            Tile(
                "Assigning failed",
                len(failed),
                "Microsoft couldn't assign or change them",
                "warn",
                Rows(EVERY, where={"State": sorted({*failed})}),
            )
        )
    if cut:
        out.notice = "Microsoft's list of numbers was cut short, so some are missing. See the collection's log."
    if held and snap.objects("users", "user") is None:
        out.notes.append(
            "Who has each number isn't known until Users has been collected, so numbers of blocked and deleted "
            "accounts aren't listed as unused yet."
        )
    unknown = sum(1 for n in held if n.use == phones.UNKNOWN)
    if unknown:
        out.notes.append(
            f"Microsoft didn't say what {plural(unknown, 'number')} {verb(unknown, 'is', 'are')} used for, so "
            f"{verb(unknown, 'it is', 'they are')}n't counted as unused."
        )
    out.footnote = (
        "From the Teams admin center. "
        + ("" if full else "Numbers are part-hidden on purpose. ")
        + "Microsoft doesn't say what a number costs. A Calling Plan number comes with its licence, and your phone "
        "provider bills Operator Connect and Direct Routing numbers. Assign or release numbers in the Teams admin "
        "center (Voice > Phone numbers); Office Sentry only reads them."
    )
