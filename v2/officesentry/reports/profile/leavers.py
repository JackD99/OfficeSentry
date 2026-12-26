"""Before you close this account: what to reclaim, and the leaver sheet.

``reclaim`` works out what is still attached to one account. The person's page and the sign-off sheet show it for
one leaver, and the Leavers report (``reports/leavers.py``) for everyone who has left, with one ``Stored`` shared
between them so the client's data is only indexed once.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property

from ... import azure, azure_facts, devices, happenings, usage
from ...item_access import shared_items
from ...licences import assignments, load_prices, shared_needing_licence, why_licensed
from ...mailflow import inbox_rule_risk, is_external, mailbox_forwarding, tenant_domains
from ...snapshot import TenantSnapshot
from ...text import listed
from ...text import plural as _plural
from ...values import int_or_none
from ..data_reports import Opens, Section, _type, everything
from ..distribution_lists import _Owners
from ..identity_reports import Money, _roles
from ..mail_reports import _Directory, _grants, _no_exchange, _size
from ..mobile_devices import ACTIVE_DAYS, _device
from .base import CLOSED, Part, Person, _currency, _day, part
from .leaver_record import LAST_SIGN_IN, Record, record
from .licences import _held, _skus
from .onedrive import _size_text
from .page import find_user

# What ``reclaim`` reads.
LEAVER_COLLECTORS = (
    "users",
    "mailboxes",
    "mailbox_usage",
    "inbox_rules",
    "mobile_devices",
    "sharepoint_usage",
    "shared_files",
    "devices",
    "groups",
    "distribution_lists",
    "admin_roles",
)
NAMED = 3  # shared files and lists named in one line before "and N more"


@dataclass
class ReclaimItem:
    area: str
    found: str  # what's still there
    todo: str  # what to do about it, in plain English
    severity: str | None = None
    # Whether it's something nobody has dealt with yet. False for what a leaver's account may well keep (its
    # mailbox, its files, a colleague's access to the mailbox): worth knowing, not left undone.
    open: bool = True
    cost: float | None = 0.0  # a licence's price a month, None when it has none yet


@dataclass
class Reclaim:
    """What's still attached to a leaver's account, for the checklist part and its sign-off PDF."""

    items: list[ReclaimItem] = field(default_factory=list)
    monthly: float = 0.0  # licence cost a month, where priced
    currency: str = "GBP"
    unpriced: int = 0  # licences with no price yet
    missing: list[str] = field(default_factory=list)  # areas not collected or not readable, so not checked
    closed: str = ""  # what was left out because the reader can't open the report it's from

    @property
    def costs(self) -> list[float | None]:
        """What each licence that can come back costs a month (None: not priced yet)."""
        return [i.cost for i in self.left_open if i.area == "Licence"]

    @property
    def left_open(self) -> list[ReclaimItem]:
        return [i for i in self.items if i.open]


class Stored:
    """A client's stored data, indexed by whose it is. Each part is read when it's first asked for."""

    def __init__(self, snap: TenantSnapshot, now: datetime):
        self.snap = snap
        self.now = now

    def _by_owner(self, rows, field_: str) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = defaultdict(list)
        for r in rows or []:
            if isinstance(r, dict) and isinstance(r.get(field_), str) and r[field_]:
                out[r[field_].lower()].append(r)
        return out

    @cached_property
    def no_exchange(self) -> bool:
        return _no_exchange(self.snap)

    @cached_property
    def skus(self) -> dict[str, dict]:
        return _skus(self.snap)

    @cached_property
    def prices(self):
        return load_prices(self.snap.conn, self.snap.tenant)

    @cached_property
    def currency(self) -> str:
        return _currency(self.snap)

    @cached_property
    def shared_licences(self) -> set[str]:
        """Accounts whose shared mailbox needs the licence it has."""
        return shared_needing_licence(self.snap)

    @cached_property
    def group_names(self) -> dict[str, str]:
        return {g["_id"]: g.get("displayName") for g in self.snap.objects("groups", "group") or []}

    @cached_property
    def boxes(self) -> list[dict] | None:
        return self.snap.objects("mailboxes", "mailbox")

    @cached_property
    def directory(self) -> _Directory:
        return _Directory(self.boxes or [], self.snap.objects("users", "user") or [])

    def mailbox(self, p: Person) -> dict | None:
        found = (self.directory.mailbox(k) for k in (p.id, *sorted(p.keys)))
        return next((box for box in found if box), None)

    def shared_box(self, user: dict) -> bool:
        """Whether an account belongs to a shared mailbox, a room or a piece of equipment rather than to a person."""
        names = (user.get("_id"), user.get("userPrincipalName"), user.get("mail"))
        box = next(filter(None, (self.directory.mailbox(n.lower()) for n in names if isinstance(n, str) and n)), None)
        return (box or {}).get("RecipientTypeDetails") not in (None, "", "UserMailbox")

    @cached_property
    def sizes(self) -> dict[str, dict]:
        return {s.get("mailboxId"): s for s in self.snap.objects("mailbox_usage", "mailbox_size") or []}

    @cached_property
    def used(self) -> dict[str, dict]:
        return usage.people(self.snap)

    @cached_property
    def usage_days(self) -> int:
        return (usage.status(self.snap) or {}).get("days") or usage.ACTIVE_DAYS

    @cached_property
    def domains(self) -> set[str]:
        return tenant_domains(self.snap) or set()

    @cached_property
    def _access(self) -> tuple[dict, dict]:
        """Who can open each mailbox (by its id), and the mailboxes each person can open (by account id, else by
        the name Exchange gave)."""
        into, held = defaultdict(set), defaultdict(set)
        for box, box_label, who, user, _right in _grants(self.snap, self.directory) if self.boxes else []:
            box_id = box["_id"] if box is not None else None
            if box_id is not None:
                into[box_id].add(who)
            held[user["_id"] if user else who.lower()].add((box_id, box_label))
        return into, held

    def who_opens(self, box: dict) -> list[str]:
        return sorted(self._access[0].get(box["_id"], ()), key=str.lower)

    def opens(self, p: Person, box: dict | None) -> list[str]:
        """The mailboxes a person can open or send from, their own left out."""
        own = box["_id"] if box is not None else None
        found = {(box_id, label) for key in (p.id, *p.keys) for box_id, label in self._access[1].get(key, ()) if label}
        return sorted({label for box_id, label in found if box_id is None or box_id != own}, key=str.lower)

    @cached_property
    def rules(self) -> dict[str, list[dict]] | None:
        rows = self.snap.objects("inbox_rules", "inbox_rule")
        return None if rows is None else self._by_owner(rows, "mailbox")

    @cached_property
    def phones(self) -> dict[str, list[dict]] | None:
        rows = self.snap.objects("mobile_devices", "mobile_device")
        return None if rows is None else self._by_owner(rows, "mailboxId")

    @cached_property
    def drives(self) -> dict[str, list[dict]] | None:
        """OneDrives by their owner's sign-in name, or None when they weren't read or Microsoft hides the names."""
        rows = self.snap.objects("sharepoint_usage", "onedrive")
        if rows is None or ((self.snap.objects("sharepoint_usage", "usage_status") or [{}])[0] or {}).get("concealed"):
            return None
        return self._by_owner([r for r in rows if not r.get("deleted")], "ownerPrincipalName")

    @cached_property
    def shared(self) -> dict[str, list[dict]] | None:
        """What each OneDrive shares with anyone or outside, by its owner. None when files weren't read."""
        status = (self.snap.objects("shared_files", "scan_status") or [None])[0]
        if not status or not (status.get("available") or status.get("reason") == "no_sharepoint"):
            return None
        rows = shared_items(self.snap, self.now) or []
        return self._by_owner(
            [r for r in rows if r.get("personal") and r.get("exposure") in ("anyone", "external")], "owner"
        )

    @cached_property
    def computers(self) -> dict[str, list[dict]] | None:
        """Devices in Intune by their user. None when they weren't read; empty where there's no Intune."""
        rows = devices.objects(self.snap, "managed_device")
        status = (devices.objects(self.snap, "intune_status") or [{}])[0]
        if rows is None or (status.get("available") is False and self.snap.capabilities.get("intune") is not False):
            return None
        return self._by_owner(rows, "userPrincipalName")

    @cached_property
    def owned(self) -> dict[str, list[dict]] | None:
        """Groups whose owners were read, by each owner's sign-in name."""
        rows = self.snap.objects("groups", "group")
        if rows is None:
            return None
        out: dict[str, list[dict]] = defaultdict(list)
        for g in sorted(rows, key=lambda g: (g.get("displayName") or "").lower()):
            if g.get("examined"):
                for name in {o["upn"].lower() for o in g.get("owners") or [] if isinstance(o.get("upn"), str)}:
                    out[name].append(g)
        return out

    @cached_property
    def lists(self) -> dict[str, list[str]] | None:
        """Distribution lists only people who can't sign in own, by each owner's account id."""
        rows = self.snap.objects("distribution_lists", "distribution_list")
        if rows is None:
            return None
        owners, out = _Owners(self.snap), defaultdict(list)
        for g in rows:
            found = [owners.resolve(o)[1] for o in g.get("ManagedBy") or [] if isinstance(o, str) and o]
            if found and all(u is not None and u.get("accountEnabled") is False for u in found):
                for uid in {u["_id"] for u in found}:
                    out[uid].append(g.get("DisplayName") or g.get("Name") or "Unnamed list")
        return out

    @cached_property
    def assignments(self) -> dict[str, set[str]] | None:
        """Admin role names by the account that holds them."""
        rows = self.snap.objects("admin_roles", "role_assignment")
        if rows is None:
            return None
        out: dict[str, set[str]] = defaultdict(set)
        for r in rows:
            if r.get("principalId"):
                name = r.get("roleName") or "Unknown role"
                out[r["principalId"]].add(name if r.get("assignment") == "active" else f"{name} (eligible)")
        return out

    @cached_property
    def azure_roles(self) -> dict[str, list[tuple[str, str, str]]] | None:
        """Roles in Azure by the account that holds them in its own name: the role, where, and how much it allows.
        None when they weren't all read; empty for a client Azure isn't switched on for."""
        if not azure.shown(self.snap.conn, self.snap.tenant):
            return {}
        status = next(iter(self.snap.objects("azure_security", "azure_status") or []), None)
        if not azure_facts.known(status, azure_facts.ROLES):
            return None
        names = {s["_id"]: s.get("name") for s in self.snap.objects("azure_security", "azure_subscription") or []}
        out: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        for r in self.snap.objects("azure_security", "azure_role") or []:
            name = r.get("role") or "A role"
            place = r.get("place") or names.get(r.get("subscription")) or "every subscription"
            out[(r.get("who") or "").lower()].append(
                (f"{name} (eligible)" if r.get("eligible") else name, place, r.get("level") or azure_facts.UNKNOWN)
            )
        return out

    @cached_property
    def roles(self) -> dict[str, dict]:
        return _roles(self.snap) or {}

    def missing(self, may: Callable[[str], bool] = everything) -> list[str]:
        """The parts that weren't collected or couldn't be read, so nobody's was checked: never those the client has
        no licence for (there's nothing there to leave open), nor those ``may`` leaves out."""
        exchange = {
            "mailboxes": self.boxes is None and ("mailbox-size", "mailboxes", "mailbox-permissions"),
            "inbox rules": self.rules is None and ("inbox-rules",),
            "phones and tablets": self.phones is None and ("mobile-devices",),
            "distribution lists": self.lists is None and ("distribution-lists",),
        }
        rest = {
            "OneDrive": self.drives is None and ("onedrive",),
            "shared files": self.shared is None and ("shared-files",),
            "devices": self.computers is None and ("devices",),
            "groups": self.owned is None and ("groups",),
            "admin roles": self.assignments is None and ("admins",),
            "Azure roles": self.azure_roles is None and ("azure-security",),
        }
        return [
            name
            for name, keys in ((rest if self.no_exchange else exchange | rest).items())
            if keys and any(may(k) for k in keys)
        ]


def _some(names: list[str]) -> str:
    rest = len(names) - NAMED
    return ", ".join(names[:NAMED]) + (f" and {rest} more" if rest > 0 else "")


def reclaim(
    p: Person, stored: Stored | None = None, may: Callable[[str], bool] = everything, costs: bool = True
) -> Reclaim:
    """Licences, mailbox, forwarding, phones, OneDrive, shared files, devices, groups, mailbox access, admin roles
    and Azure roles still tied to the account. ``may`` says whether what a report shows can be used, for a reader who
    can't open every report this repeats, and ``costs`` whether what licences cost can be said."""
    stored = stored or Stored(p.snap, p.now)
    out = Reclaim(currency=stored.currency, missing=stored.missing(may))
    add = out.items.append

    held = _held(p.user, stored.skus, stored.prices) if may("licences") else []
    if held:
        _reclaim_licences(p, stored, held, out, costs)
    box = stored.mailbox(p)
    if box is not None:
        if may("mailbox-size"):
            _reclaim_mailbox(stored, p, box, held, add, may)
        if may("mailboxes") and (target := mailbox_forwarding(box)):
            outside = is_external(target, stored.domains)
            copies = bool(box.get("DeliverToMailboxAndForward"))
            add(
                ReclaimItem(
                    "Forwarding",
                    f"{'Sends a copy of every email' if copies else 'Sends every email'} to {target}"
                    + (", outside the organisation" if outside else ""),
                    "Turn forwarding off, unless you've agreed that this address should keep getting the mail.",
                    "high" if outside else "low",
                )
            )
    if may("inbox-rules"):
        for rule in [r for k in sorted(p.keys) for r in (stored.rules or {}).get(k, ())]:
            risk = inbox_rule_risk(rule, stored.domains)
            if risk.external and rule.get("isEnabled", True):
                add(
                    ReclaimItem(
                        "Forwarding",
                        f"The inbox rule {rule.get('displayName') or 'with no name'} forwards mail to "
                        f"{_some(sorted(risk.external))}, outside the organisation",
                        "Turn the rule off. Inbox rules keep running after sign-in is blocked.",
                        "high",
                    )
                )
    if may("mailbox-permissions"):
        _reclaim_access(stored, p, box, add)
    if may("mobile-devices"):
        for d in (stored.phones or {}).get(p.id.lower(), ()):
            last = devices.parse_ts(d.get("LastSuccessSync"))
            days = (p.snap.read_at("mobile_devices", p.now) - last).days if last else None
            add(
                ReclaimItem(
                    "Phone",
                    f"{_device(d)}, " + (f"last synced {_day(last)}" if last else "with no record of a sync"),
                    "Remove company data from it if it's lost or their own, then remove it from the mailbox in the "
                    "Exchange admin centre.",
                    "high" if days is not None and days < ACTIVE_DAYS else "medium",
                )
            )

    drive = next((d for k in sorted(p.keys) for d in (stored.drives or {}).get(k, ())), None)
    # A size or count Microsoft left blank may be something, so only one that's 0 says there's nothing in it.
    if may("onedrive") and drive and (drive.get("storageUsed") != 0 or drive.get("files") != 0):
        add(
            ReclaimItem(
                "OneDrive",
                _drive_holds(drive),
                "Give their manager access or move what's needed elsewhere. Microsoft deletes the OneDrive "
                "some time after the account is deleted (30 days unless the tenant has changed it).",
                "medium",
                open=False,
            )
        )
    if may("shared-files"):
        _reclaim_shared(stored, p, add)

    if may("devices"):
        for dev in sorted(
            (d for k in sorted(p.keys) for d in (stored.computers or {}).get(k, ())),
            key=lambda x: (x.get("deviceName") or "").lower(),
        ):
            add(
                ReclaimItem(
                    "Device",
                    f"{dev.get('deviceName') or 'A device'}, {devices.os_label(dev)}",
                    "Collect it, then wipe or retire it in Intune."
                    if devices.is_computer(dev)
                    else "Collect it if it's a company device, or retire it in Intune to remove company data.",
                    "medium",
                )
            )

    if may("groups"):
        found = {g["_id"]: g for k in sorted(p.keys) for g in (stored.owned or {}).get(k, ())}
        for g in found.values():
            if (g.get("enabledOwnerCount") or 0) - (1 if p.enabled else 0) > 0:
                continue
            kind = "team" if g.get("isTeam") else "group"
            add(
                ReclaimItem(
                    "Group owner",
                    f"Only owner of {g.get('displayName') or 'a group'} ({kind})",
                    f"Make someone else an owner, or nobody will be able to manage the {kind}.",
                    "medium",
                )
            )
    if may("distribution-lists") and (names := sorted((stored.lists or {}).get(p.id, ()), key=str.lower)):
        add(
            ReclaimItem(
                "List owner",
                f"Nobody else who can sign in owns {_plural(len(names), 'distribution list')}: {_some(names)}",
                f"Give {'the list' if len(names) == 1 else 'each list'} an owner who still works here.",
                "medium",
            )
        )

    if may("admins"):
        for name in sorted((stored.assignments or {}).get(p.id, ())):
            add(
                ReclaimItem(
                    "Admin role",
                    name,
                    "Remove the role. Admin roles left on an unused account are a common way in for attackers.",
                    "high",
                )
            )
    if may("azure-security"):
        for name, place, level in sorted((stored.azure_roles or {}).get(p.id.lower(), ())):
            add(
                ReclaimItem(
                    "Azure role",
                    f"{name} on {place}",
                    "Remove the role in Azure. Blocking the account doesn't take it away.",
                    "high" if level in azure_facts.STRONG else "medium" if level != azure_facts.READS else "low",
                )
            )
    return out


def _reclaim_licences(p: Person, stored: Stored, held, out: Reclaim, costs: bool) -> None:
    paths = assignments(p.user) or {}
    needed = p.id in stored.shared_licences
    for sid, name, price in held:
        a = paths.get(sid)
        via = [stored.group_names.get(g) or "a group" for g in a.groups] if a else []
        if not costs:
            pass
        elif price is None:
            out.unpriced += 1
        else:
            out.monthly += price
        cost = "free" if price == 0.0 else ("not priced" if price is None else f"{Money(price, out.currency)} a month")
        if needed:
            todo = (
                "Keep it while the shared mailbox needs one: it's over 50 GB, has an archive or is on litigation hold."
            )
        else:
            todo = "Remove the licence once the mailbox and files below are dealt with."
        if via and not needed:
            todo += (
                f" It comes from {', '.join(via)}, so take them out of "
                f"{'that group' if len(via) == 1 else 'those groups'}"
                + (" and remove the direct assignment too." if a and a.direct else ".")
            )
        free = price == 0.0
        out.items.append(
            ReclaimItem(
                "Licence",
                f"{name} ({cost})" if costs else name,
                todo,
                None if free or needed else "medium",
                open=not free and not needed,
                cost=price if costs else None,
            )
        )


def _reclaim_access(stored: Stored, p: Person, box: dict | None, add) -> None:
    into = stored.who_opens(box) if box is not None else []
    if into:
        add(
            ReclaimItem(
                "Mailbox access",
                f"{_plural(len(into), 'person', 'people')} can open or send from this mailbox: {', '.join(into)}",
                "Keep access for whoever takes over the mail and remove it for everyone else.",
                "low",
                open=False,
            )
        )
    out_of = stored.opens(p, box)
    if out_of:
        add(
            ReclaimItem(
                "Mailbox access",
                f"Can open or send from {', '.join(out_of)}",
                f"Remove this person's access to {'that mailbox' if len(out_of) == 1 else 'those mailboxes'}.",
                "medium",
            )
        )


def _drive_holds(drive: dict) -> str:
    """What's in an OneDrive, as far as Microsoft's usage report says."""
    used, files = int_or_none(drive.get("storageUsed")), int_or_none(drive.get("files"))
    said = [_size_text(used)] if used is not None else []
    said += [_plural(files, "file")] if files is not None else []
    return " in ".join(said) or "Microsoft doesn't say how much is in it"


def _reclaim_shared(stored: Stored, p: Person, add) -> None:
    # A OneDrive's owner is an address, or only a name where that's all Microsoft gave.
    names = p.keys | ({p.user["displayName"].lower()} if p.user.get("displayName") else set())
    mine = {s["_id"]: s for k in sorted(names) for s in (stored.shared or {}).get(k, ())}.values()
    for exposure, words, severity in (
        ("anyone", "with anyone who has the link", "high"),
        ("external", "with people outside", "medium"),
    ):
        found = sorted(s.get("name") or s.get("path") or "?" for s in mine if s.get("exposure") == exposure)
        if found:
            add(
                ReclaimItem(
                    "Shared files",
                    f"{_plural(len(found), 'item')} in their OneDrive shared {words}: {_some(found)}",
                    "Move what's still needed to a colleague or a team, then stop sharing the rest. The links work "
                    "until the OneDrive is deleted.",
                    severity,
                )
            )


def _reclaim_mailbox(stored: Stored, p: Person, box: dict, held, add, may: Callable[[str], bool]) -> None:
    kind = box.get("RecipientTypeDetails") or ""
    total = (stored.sizes.get(box["_id"]) or {}).get("totalBytes")
    found = [f"{_type(kind)} mailbox {box.get('PrimarySmtpAddress') or ''}".strip()]
    if total is not None:
        found.append(_size(total))
    row = stored.used.get(p.upn.lower()) if p.upn and may("usage") else None
    received = ((row or {}).get("email") or {}).get("received")
    if received:
        found.append(f"still receiving mail ({received:,} in the last {stored.usage_days} days)")
    elif received == 0:
        found.append("no mail received recently")
    # Whether it's on hold is another report's: someone who can't open that is told to check, not what it says.
    sees_hold = may("mailbox-holds")
    why = why_licensed(box if sees_hold else {**box, "LitigationHoldEnabled": None}, stored.sizes.get(box["_id"]))
    check = "" if sees_hold else " Check first that it isn't on litigation hold, which needs a licence too."
    if kind == "SharedMailbox":
        todo = "Already a shared mailbox."
        if why:
            todo += f" It still needs a licence: {listed(why)}."
        else:
            todo += check
    elif why:
        todo = (
            f"Keep a licence on it for now: {listed(why)}, and a shared mailbox like that needs one too (Exchange "
            "Online Plan 2, or Plan 1 with Exchange Online Archiving). You can still convert it to a shared mailbox so "
            "colleagues can keep using it, and move it to that licence if this one costs more."
        )
    else:
        todo = (
            "Convert it to a shared mailbox so colleagues can keep using it, then remove the licence. Shared "
            f"mailboxes under 50 GB need no licence, unless they have an archive or are on hold.{check}"
        )
        if total is None:
            todo += " Its size hasn't been collected, so check it's under 50 GB first."
    if received:
        todo += " Decide who gets new mail: give someone access, forward it or set an automatic reply."
    severity = "medium" if held and kind != "SharedMailbox" else None
    add(ReclaimItem("Mailbox", ", ".join(found), todo, severity, open=False))


def _checklist(p: Person) -> Reclaim:
    """Everything tied to the account, for whoever opens its page, but for the names of the files it shares and
    what its licences cost: those take a report that has them."""
    if (kept := getattr(p, "_kept_checklist", None)) is not None:
        return kept
    files = p.repeats("shared-files")
    r = reclaim(p, may=lambda report: files or report != "shared-files", costs=p.costs)
    r.closed = "" if files and (p.costs or not any(i.area == "Licence" for i in r.items)) else CLOSED
    p._kept_checklist = r
    return r


@part(5, "reclaim", "Before you close this account")
def reclaim_part(p: Person) -> Part | None:
    if p.enabled and not getattr(p, "leaver", False):
        return None  # only for blocked accounts, or when someone asks for the leaver checklist
    r = _checklist(p)
    result = Part("reclaim", "Before you close this account")
    if not r.items and not r.closed:
        result.summary, result.tone = "Nothing left", "ok"
        result.empty = "Nothing is left on this account in the data collected."
    elif not r.items:
        result.summary, result.empty = "Not all checked", "Nothing else is left on this account in the data collected."
    else:
        table = Section("Before you close this account", ["Area", "What's left", "What to do"], compare=False)
        for item in r.items:
            table.add([item.area, item.found, item.todo], item.severity)
        result.tables = [table]
        result.summary = (
            _plural(len(r.items), "thing")
            + " to do"
            + (f", {Money(r.monthly, r.currency)} a month" if r.monthly else "")
        )
        result.tone = "warn"
        if r.monthly:
            result.facts = [
                ("Licence cost", f"{Money(r.monthly, r.currency)} a month, {Money(r.monthly * 12, r.currency)} a year")
            ]
    notes = ["Office Sentry only reports; make these changes in the Microsoft 365 admin centre."]
    if r.unpriced:
        notes.append(
            f"{_plural(r.unpriced, 'licence')} {'has' if r.unpriced == 1 else 'have'} no price yet, so "
            "the cost leaves them out."
        )
    if r.missing:
        notes.append(
            f"Not checked, because the data hasn't been collected or couldn't be read: {', '.join(r.missing)}."
        )
    if r.closed:
        notes.append(r.closed)
    result.note = " ".join(notes)
    return result


def _record(p: Person) -> Record | None:
    """What was done for this leaver, or None for an account that isn't one: a guest's, or one that was blocked all
    along because it belongs to a shared mailbox, a room or a piece of equipment."""
    if p.guest:
        return None
    found = record(p)
    if found.blocked is not None and found.blocked.exact == happenings.BY and Stored(p.snap, p.now).shared_box(p.user):
        return None
    return found


def _still_open(p: Person, found: Record) -> str:
    """Such as "2 things, 41 days after sign-in was blocked", or "" when nothing is known to be."""
    left, days = len(_checklist(p).left_open), found.days_since(p.now)
    if not left:
        return ""
    return _plural(left, "thing") + (f", {_plural(days, 'day')} after sign-in was blocked" if days else "")


RECORD = "What was done, and when"


@part(6, "leaver-record", RECORD)
def record_part(p: Person) -> Part | None:
    if p.enabled and not getattr(p, "leaver", False):
        return None
    found = _record(p)
    if found is None:
        return None
    result = Part("leaver-record", RECORD)
    done = [s for s in found.steps if s.title != LAST_SIGN_IN]
    if found.steps:
        table = Section("Steps, oldest first", ["When", "Step", "What happened", "By"], compare=False)
        for s in found.steps:
            table.add([s.when, s.area, s.title, s.who])
        result.tables = [table]
    result.summary = _plural(len(done), "step") if done else "Nothing recorded"
    result.empty = "Office Sentry has seen nothing done on this account in the last 30 days."
    if still := _still_open(p, found):
        result.facts = [("Still open", still)]
    result.note = record_note(found)
    return result


def record_note(found: Record) -> str:
    """How exactly the times are known, and what isn't here."""
    between = any(s.exact == happenings.BETWEEN for s in found.steps)
    return " ".join(
        said
        for said in (
            "From 30 days before sign-in was blocked." if found.blocked else "The last 30 days.",
            '"Between" two days means that a nightly read noticed it.' if between else "",
            "Times and names come from the client's audit log, where it has them." if found.logged else "",
            found.closed,
        )
        if said
    )


@dataclass
class LeaverSheet:
    """The checklist on its own, for the sign-off PDF."""

    tenant: dict
    user_id: str
    name: str
    upn: str
    enabled: bool
    generated_at: datetime
    checklist: Reclaim
    sources: list[tuple[str, str | None]] = field(default_factory=list)
    record: Record | None = None
    record_note: str = ""


def leaver_sheet(
    conn, tenant, user_id: str, now: datetime | None = None, opens: Opens | None = None
) -> LeaverSheet | None:
    """``opens`` is whether the reader can open a report on this client, by its key."""
    now = now or datetime.now(UTC)
    snap = TenantSnapshot(conn, tenant)
    user = find_user(snap, user_id)
    if user is None:
        return None
    p = Person(snap, user, now, opens=opens)
    from ...collectors import REGISTRY

    sources = [(REGISTRY[c].title, snap.last_read(c)) for c in LEAVER_COLLECTORS if c in REGISTRY]
    done = _record(p)
    return LeaverSheet(
        dict(tenant),
        user_id,
        user.get("displayName") or p.label,
        p.upn,
        p.enabled,
        now,
        _checklist(p),
        sources,
        done,
        record_note(done) if done else "",
    )
