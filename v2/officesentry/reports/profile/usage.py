"""Microsoft 365 usage: when the person last used each service and the Office apps."""

from __future__ import annotations

from ... import laptops
from ...licences import load_prices, sku_name
from ...text import plural as _plural
from ..data_reports import Section
from ..identity_reports import Money, _parse
from .base import NOT_KNOWN, Part, Person, _currency, _day, part
from .licences import _licences


def _n(count: int | None) -> str:
    """A count from Microsoft's usage report, which can be left blank."""
    return "not known" if count is None else f"{count:,}"


def _cheaper(sg) -> str:
    """What a suggestion is, as a sentence that can't be read as saying what the licence held includes."""
    name = sku_name(sg.current)
    if sg.keep_mailbox:
        return f"Could do without {name} by turning the mailbox into a shared one."
    if sg.target == "":
        return f"Could do without {name}."
    if sg.target is None:
        return f"Could have a cheaper plan than {name}: one without the desktop Office apps."
    return f"Could move from {name} to {sg.action}, which costs less."


def _suggestions(p: Person, row: dict, held: list[str], box: dict | None, prices) -> list:
    """The cheaper licences Licence right-sizing gives for them: it leaves the blocked and the inactive to Licence
    waste, can't judge a new account, and has nobody move for no saving."""
    from ... import usage

    if not p.enabled or p.guest or p.inactive:
        return []
    created = _parse(p.user.get("createdDateTime"))
    if created and (p.snap.read_at("users", p.now) - created).days < usage.ACTIVE_DAYS:
        return []
    # A device Intune manages, or an admin role, needs a plan with Intune and Entra ID P1.
    secured = p.admin or any(p.named(d.get("userPrincipalName")) for d in laptops.managed(p.snap))
    parts = {sid: s.get("skuPartNumber") or "" for sid, s in _licences(p)[1].items()}
    held = usage.long_held(held, p.user, parts, p.snap.read_at("users", p.now))
    found = usage.rightsize(row, held, box, relies_on_security=secured)
    return [s for s in found if not (s.target and s.saving(prices) == 0)]


@part(15, "usage", "Microsoft 365 use")
def usage_part(p: Person) -> Part | None:
    from ... import usage

    status = usage.status(p.snap)
    if status is None:
        return None  # usage isn't collected for this tenant yet; leave the area out
    result = Part("usage", "Microsoft 365 use")
    if not status.get("available"):
        result.unavailable = "Usage reports weren't readable. Check Reports.Read.All consent on the client page."
        return result
    if status.get("concealed"):
        result.unavailable = usage.CONCEALED_NOTICE
        return result
    row = usage.person(p.snap, p.upn)
    days = status.get("days") or usage.ACTIVE_DAYS
    if row is None:
        result.summary, result.empty = "Nothing recorded", f"Not in Microsoft's usage reports for the last {days} days."
        return result
    used = usage.used_services(row)
    for key, name in usage.SERVICES:
        last = (row.get("lastActive") or {}).get(key)
        if (row.get("active") or {}).get(key):
            text = f"Used (last {_day(last)})" if last else "Used"
        elif usage.used(row, key) is None:
            text = NOT_KNOWN
        else:
            text = f"Not in the last {days} days" + (f" (last {_day(last)})" if last else "")
        result.facts.append((name, text))
    platforms = row.get("platforms")
    if platforms is not None:
        on = [name for key, name in usage.PLATFORMS if platforms.get(key)]
        unsaid = any(platforms.get(key) is None for key, _ in usage.PLATFORMS)
        result.facts.append(("Office apps used on", ", ".join(on) or (NOT_KNOWN if unsaid else "None")))
    if row.get("email"):
        e = row["email"]
        result.facts.append((f"Email in {days} days", f"{_n(e.get('sent'))} sent, {_n(e.get('received'))} received"))
    if row.get("teamsCounts"):
        t = row["teamsCounts"]
        result.facts.append(
            (
                f"Teams in {days} days",
                ", ".join(
                    f"{what}s not known" if t.get(f"{what}s") is None else _plural(t[f"{what}s"], what)
                    for what in ("message", "meeting", "call")
                ).capitalize(),
            )
        )
    if row.get("activations"):
        table = Section("Office installs", ["Product", "Windows", "Mac", "Mobile", "Last activated"])
        for a in row["activations"]:
            table.add(
                [
                    a.get("product"),
                    *(NOT_KNOWN if a.get(k) is None else a[k] for k in ("windows", "mac", "mobile")),
                    _day(a.get("lastActivated")),
                ]
            )
        result.tables.append(table)

    _, skus = _licences(p)
    sku_parts = {sid: s.get("skuPartNumber") or "" for sid, s in skus.items()}
    held = usage.paid_parts(row, p.user, sku_parts).parts
    box = {s.get("mailboxId"): s for s in p.snap.objects("mailbox_usage", "mailbox_size") or []}.get(p.id)
    prices = load_prices(p.snap.conn, p.snap.tenant)
    currency = _currency(p.snap)
    suggestions = _suggestions(p, row, held, box, prices)
    if suggestions:
        table = Section(
            "Cheaper licence options", ["Licence", "Option", "Why", *(["Saving / month"] if p.costs else [])]
        )
        for sg in suggestions:
            saving = sg.saving(prices) if p.costs else None
            table.add(
                [
                    sku_name(sg.current),
                    sg.action,
                    sg.why + (f". {sg.caution}" if sg.caution else ""),
                    *([Money(saving, currency) if saving else ""] if p.costs else []),
                ],
                "low",
            )
            p.flag(
                "low",
                f"{_cheaper(sg)} {sg.why}." + (f" Saves {Money(saving, currency)} a month." if saving else ""),
                "usage",
                f"{sg.caution}." if sg.caution and not sg.caution.endswith(".") else sg.caution,
            )
        result.tables.append(table)
    if used:
        result.summary = ", ".join(used)
    elif usage.used_nothing(row) is None:
        result.summary = NOT_KNOWN
    else:
        result.summary, result.tone = f"No activity in {days} days", "warn" if held else None
    result.note = "From Microsoft's usage reports, which run a couple of days behind" + (
        f" (as of {_day(status.get('reportDate'))})." if status.get("reportDate") else "."
    )
    return result
