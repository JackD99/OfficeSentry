"""Email lists that name people or senders, kept unless switched off for the client (``extra_data.py``): what's on the
block list, whom a phishing policy protects by name, who sends with a faked address, and who is a priority account.

Each is asked for only while it's switched on for this client, and nothing of one that's off is asked or stored. Every
one is read on its own with a read-only ``Get-`` command: one that fails or that Exchange refuses is stored as such in
``mail_extras_status``, so a list nobody could read is never taken for an empty one. Only the newest reading is kept
(``retention.LATEST_ONLY``).

Never kept: the note beside a block list entry, which can say why somebody was blocked; anybody outside the client on
the two lists of people, who are only counted; and the rest of what ``Get-User`` returns, such as phone numbers.
"""

from __future__ import annotations

from ..devices import parse_ts
from ..exchange import ExchangeAccessDenied, ExchangeError
from ..mailflow import tenant_domains
from ..snapshot import TenantSnapshot
from ..values import as_text, positive
from .base import Collector, RunContext, register
from .email_threats import LISTS

KEY = "mail_extras"
STATUS = "mail_extras_status"
OFF = "mail_extras_off"  # says a client hasn't been told, so it isn't extra data itself
BLOCKED, PROTECTED, SPOOFED, PRIORITY = "blocked_entry", "protected_person", "spoofed_sender", "priority_person"
# What each list is called where the client's switch is kept.
ITEMS = {
    BLOCKED: "blocked_entries",
    PROTECTED: "protected_people",
    SPOOFED: "spoofed_senders",
    PRIORITY: "priority_people",
}
READ, FAILED, REFUSED, UNSURE = "read", "failed", "refused", "unsure"
LIMIT = 5000  # rows kept of a list
GUEST = "#ext#"  # in the sign-in name of somebody invited from outside


def part_of(kind: str) -> str:
    """The block list is read a kind of entry at a time, and each can fail alone."""
    return f"{BLOCKED}_{kind}"


def _text(value, limit: int = 300) -> str:
    return as_text(value).strip()[:limit]


def is_own(address: str, domains: set[str]) -> bool:
    """Whether an address is the client's own: at one of its domains, and not a guest's."""
    name, _, domain = address.rpartition("@")
    return bool(name) and GUEST not in name and domain in domains


def blocked(row: dict, kind: str) -> dict | None:
    if as_text(row.get("Action")).lower() != "block" or not (value := _text(row.get("Value"), 500)):
        return None
    return {
        "kind": kind,
        "value": value,
        "by": _text(row.get("ModifiedBy")),
        "expires": _text(row.get("ExpirationDate"), 40),
    }


def spoofed(row: dict) -> dict | None:
    if not (shown := _text(row.get("SpoofedUser")).lower()):
        return None
    seen = parse_ts(row.get("LastSeen"))
    return {
        "shown": shown,
        "from": _text(row.get("SendingInfrastructure")).lower(),
        "messages": positive(row.get("MessageCount")),
        "seen": seen.date().isoformat() if seen else "",
        "whose": _text(row.get("SpoofType"), 40),
        "action": _text(row.get("Action"), 40),
    }


@register
class MailExtras(Collector):
    key = KEY
    title = "Email block list and protected people"
    description = (
        "What's on the block list, whom phishing policies protect by name, who sends with a faked address, and "
        "priority accounts. Not for clients whose extra detail is off (needs Global Reader)."
    )
    permissions = ("Exchange.ManageAsApp",)
    needs = ("exchange",)

    def collect(self, ctx: RunContext) -> None:
        on = {kind for kind, item in ITEMS.items() if ctx.keeps_extra(item)}
        if not on:
            ctx.log("Not switched on for this client, so nothing was asked")
            # A run that stores nothing at all would count as one to compare with for good.
            ctx.objects(OFF, [("status", {"state": "off"})])
            return
        if ctx.capabilities.get("exchange") is False:
            ctx.log("Tenant has no Exchange Online licence; nothing to collect")
            ctx.objects(STATUS, [("status", {"available": False, "parts": {}})])
            return
        self.status: dict = {"available": True, "parts": {}, "cut": {}, "outside": {}}
        self.refused: ExchangeAccessDenied | None = None
        if BLOCKED in on:
            self._block_list(ctx)
        if people := on & {PROTECTED, PRIORITY}:
            domains = {d.lower() for d in tenant_domains(TenantSnapshot(ctx.conn, ctx.tenant)) or ()}
            if not domains:  # nobody can say who is the client's own, so nobody is asked for
                self.status["parts"] |= dict.fromkeys(people, UNSURE)
                ctx.warn("The client's own domains haven't been read, so its people can't be told from outsiders")
            elif PROTECTED in people:
                self._protected(ctx, domains)
            if domains and PRIORITY in people:
                self._priority(ctx, domains)
        if SPOOFED in on and (rows := self._read(ctx, SPOOFED, "Get-SpoofIntelligenceInsight")) is not None:
            found = sorted(filter(None, map(spoofed, rows)), key=lambda r: -r["messages"])
            self._keep(ctx, SPOOFED, found)
        if self.refused is not None and READ not in self.status["parts"].values():
            raise self.refused  # Exchange answers this app nothing: the role or the consent is missing
        ctx.objects(STATUS, [("status", self.status)])

    def _block_list(self, ctx: RunContext) -> None:
        found = []
        for name, kind in LISTS.items():
            rows = self._read(ctx, part_of(kind), "Get-TenantAllowBlockListItems", {"ListType": name})
            found += filter(None, (blocked(r, kind) for r in rows or []))
        self._keep(ctx, BLOCKED, found)

    def _protected(self, ctx: RunContext, domains: set[str]) -> None:
        if (policies := self._read(ctx, PROTECTED, "Get-AntiPhishPolicy")) is None:
            return
        found, outside = [], set()
        for p in policies:
            listed = p.get("TargetedUsersToProtect")
            for one in listed if isinstance(listed, list) else []:
                name, _, address = _text(one, 600).rpartition(";")  # "Ann Smith;ann@contoso.com"
                address = address.strip().lower()
                if is_own(address, domains):
                    found.append({"policy": _text(p.get("Name")), "address": address, "name": name.strip()[:100]})
                else:
                    outside.add(address)
        self.status["outside"][PROTECTED] = len(outside)
        self._keep(ctx, PROTECTED, found)

    def _priority(self, ctx: RunContext, domains: set[str]) -> None:
        params = {"IsVIP": True, "ResultSize": "Unlimited"}
        if (users := self._read(ctx, PRIORITY, "Get-User", params)) is None:
            return
        found, outside = [], 0
        for u in users:
            address = _text(u.get("UserPrincipalName")).lower()
            if is_own(address, domains):
                found.append({"id": _text(u.get("ExternalDirectoryObjectId"), 40), "address": address})
            else:
                outside += 1
        self.status["outside"][PRIORITY] = outside
        self._keep(ctx, PRIORITY, found)

    def _keep(self, ctx: RunContext, kind: str, rows: list[dict]) -> None:
        if len(rows) > LIMIT:
            self.status["cut"][kind] = len(rows)
        ctx.objects(kind, [(str(n), row) for n, row in enumerate(rows[:LIMIT])])

    def _read(self, ctx: RunContext, part: str, cmdlet: str, params: dict | None = None) -> list[dict] | None:
        parts = self.status["parts"]
        try:
            rows = [r for r in ctx.exchange.invoke(cmdlet, params) if isinstance(r, dict)]
        except ExchangeAccessDenied as exc:
            parts[part], self.refused = REFUSED, exc
            ctx.log(f"Exchange refused {cmdlet}: {exc.message}")
            return None
        except ExchangeError as exc:
            parts[part] = FAILED
            ctx.warn(f"Couldn't read {cmdlet}: {exc.message}")
            return None
        parts[part] = READ
        return rows
