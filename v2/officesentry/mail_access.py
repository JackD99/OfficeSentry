"""Who may still get an email: the one check every sender of reports, summaries, lists and alerts asks at the moment it
sends (``sort_out``).

A contact is an address, not an account. When it's an account's own address, the email goes there only while that
account could open what the email holds: it isn't disabled, it sees every client the email covers, and it holds what
each report in it needs. An address belongs to an account when it's the username or the Microsoft sign-in name, which an
administrator or Microsoft set. Never when it's only the account's alert address: anybody sets that themselves, so
somebody could stop a shared mailbox's emails by entering it. If several accounts have the address, one that can open
everything is enough.

* An address with no account goes on: a client's own people and shared mailboxes mostly have none, and nothing here can
  tell who reads them. Unless its account was deleted: ``account_gone`` marks the contact as that happens.
* A client's own account is only asked whether it's disabled, and whether it was given the client and lost it
  (``client_lost``). What its people see in the portal is narrower than what the MSP chose to email them, and that was
  somebody's decision: so is emailing one client's report to somebody whose sign-in only opens another.
* Nothing is cut down for one person. An email that covers a client they can't see doesn't go to them.
* Somebody who manages the settings can keep an address on (``contact_choices``): a leaver's mailbox that a colleague
  reads now ("gone": it holds for every email), or somebody who should get one email without the access ("access": for
  that email alone, and not once their account is disabled).

What each email holds is worked out by whoever sends it, as ``Needs`` (``delivery.schedule_needs``)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from . import permissions, roles
from .db import utcnow
from .text import plural

GONE, ACCESS = "gone", "access"
KEEP, LEAVE = "keep", "leave"


@dataclass(frozen=True)
class Needs:
    """What somebody has to be able to open to get an email."""

    clients: dict[int, frozenset[str]] = field(default_factory=dict)  # by client: what it shows of it
    names: dict[int, str] = field(default_factory=dict)
    anywhere: frozenset[str] = frozenset()  # and what it takes on no client in particular


@dataclass(frozen=True)
class About:
    """Which email it is, for what was decided about it. Neither: the alerts that go to the whole team."""

    schedule_id: int | None = None
    alert_id: int | None = None


@dataclass(frozen=True)
class LeftOut:
    contact: dict
    reason: str  # GONE or ACCESS
    why: str  # "the account can't see Bravo Inc"
    user_id: int | None = None  # the account to give access to
    noted: bool = False  # somebody has said that's fine (LEAVE)

    @property
    def email(self) -> str:
        return self.contact["email"]

    @property
    def text(self) -> str:
        return f"{self.email} ({self.why})"


class Accounts:
    """Every account by its addresses, and what each may see, worked out once however many emails ask."""

    def __init__(self, conn):
        self.conn = conn
        self._by_address: dict[str, list] = {}
        for user in conn.execute("SELECT * FROM users ORDER BY id"):
            for address in {(user["username"] or "").casefold(), (user["entra_upn"] or "").casefold()} - {""}:
                self._by_address.setdefault(address, []).append(user)
        self._reach: dict[int, tuple[roles.Access, set[int] | None]] = {}

    def of(self, address: str) -> list:
        return self._by_address.get(address.casefold(), [])

    def reach(self, user) -> tuple[roles.Access, set[int] | None]:
        """What the account may do, and the clients it sees (None: every one)."""
        if user["id"] not in self._reach:
            from .web.access import can_see_tenant, tenant_ids  # which clients somebody sees is decided there alone

            access = roles.access_for(self.conn, user)
            sees = tenant_ids(self.conn, user)
            if sees is not None and not access.is_staff:  # a grant outside their own Microsoft organisation is none
                sees = {t for t in sees if can_see_tenant(self.conn, user, t)}
            self._reach[user["id"]] = (access, sees)
        return self._reach[user["id"]]


def _title(capability: str) -> str:
    return permissions.BY_KEY[capability].title


def _missing(accounts: Accounts, user, needs: Needs) -> str:
    """Why this account can't open all of what an email holds, in words that follow "the account", or ""."""
    access, sees = accounts.reach(user)
    unseen = [t for t in needs.clients if sees is not None and t not in sees]
    if unseen:
        if len(needs.clients) == 1:
            return f"can't see {needs.names.get(unseen[0], 'the client')}"
        return f"can't see {len(unseen):,} of its {plural(len(needs.clients), 'client')}"
    if not access.is_staff:
        return ""
    for capability in sorted(needs.anywhere):
        if not access.can(capability):
            return f"doesn't have “{_title(capability)}”"
    for capability in sorted(set().union(*needs.clients.values()) if needs.clients else ()):
        without = [t for t, caps in needs.clients.items() if capability in caps and not access.can(capability, t)]
        if without:
            where = ""
            if len(needs.clients) > 1 and len(without) < len(needs.clients):
                where = f" on {len(without):,} of its {plural(len(needs.clients), 'client')}"
            return f"doesn't have “{_title(capability)}”{where}"
    return ""


def may_open(conn, user, needs: Needs) -> bool:
    """Whether somebody on the team may still get an email about something, going by their account."""
    return user["role"] != "client" and not user["disabled"] and not _missing(Accounts(conn), user, needs)


def _choices(conn, contact_ids: list[int]) -> dict[int, list]:
    out: dict[int, list] = {}
    marks = ",".join("?" * len(contact_ids))
    for r in conn.execute(f"SELECT * FROM contact_choices WHERE contact_id IN ({marks})", contact_ids):
        out.setdefault(r["contact_id"], []).append(r)
    return out


def sort_out(
    conn, contacts: Iterable, needs: Needs, about: About, accounts: Accounts | None = None, keeping: bool = True
) -> tuple[list, list[LeftOut]]:
    """The contacts who get an email now, and those left out. Without ``keeping``, somebody kept on it though their
    account can't open it is left out too: they were kept for what it held then, and this holds something else."""
    contacts = list(contacts)
    if not contacts:
        return [], []
    accounts = accounts or Accounts(conn)
    choices = _choices(conn, [c["id"] for c in contacts])
    gets, left = [], []
    for c in contacts:
        found = _stopped(accounts, c, needs)
        if found is None:
            gets.append(c)
            continue
        reason, why, user_id = found
        chosen = {
            r["choice"]
            for r in choices.get(c["id"], ())
            if r["reason"] == reason
            and (reason == GONE or (r["schedule_id"], r["alert_id"]) == (about.schedule_id, about.alert_id))
        }
        if keeping and KEEP in chosen:
            gets.append(c)
        else:
            left.append(LeftOut(dict(c), reason, why, user_id, LEAVE in chosen))
    return gets, left


def _stopped(accounts: Accounts, contact, needs: Needs) -> tuple[str, str, int | None] | None:
    owners = accounts.of(contact["email"])
    if not owners:
        return (GONE, "the account was deleted", None) if contact["account_gone_at"] else None
    enabled = [u for u in owners if not u["disabled"]]
    if not enabled:
        return GONE, "the account is disabled", owners[0]["id"]
    own = contact["tenant_id"]
    if own is not None and set(needs.clients) == {own} and not contact["account_gone_at"]:
        if any(u["role"] == "client" for u in enabled):
            return None  # a contact of this client whose account never had it, or still does
    first = None
    for user in enabled:
        missing = _missing(accounts, user, needs)
        if not missing:
            return None
        first = first or (ACCESS, f"the account {missing}", user["id"])
    return first


def words(left: Iterable[LeftOut]) -> str:
    """For the delivery history: "sam@msp.com (the account is disabled)", each address once."""
    return "; ".join(dict.fromkeys(x.text for x in left))


def nobody_left(left: list[LeftOut]) -> str:
    return (
        f"Not sent: nobody on it may still get it. Left out: {words(left)}. "
        "Give them access, or choose somebody else to send it to."
    )


# -- Deleting an account, and deciding about an address --------------------------------------------------------------


def account_gone(conn, user) -> None:
    """The account is being deleted: mark the contacts that have its address, so they don't pass for an address that
    never had one. Contacts somebody chose to keep on go on."""
    own = [a for a in (user["username"], user["entra_upn"]) if a]
    if not user["disabled"]:  # anything decided is from an earlier account with this address
        account_back(conn, user)
    conn.execute(
        f"UPDATE contacts SET account_gone_at = ? WHERE email IN ({','.join('?' * len(own))})", (utcnow(), *own)
    )


def client_lost(conn, user, tenant_ids: Iterable[int]) -> None:
    """A client's own account doesn't have these clients any more: mark its address among their contacts. Until then a
    contact whose account doesn't have the client is somebody who was only ever meant to get the emails."""
    own = [a for a in (user["username"], user["entra_upn"]) if a]
    conn.executemany(
        f"UPDATE contacts SET account_gone_at = ? WHERE tenant_id = ? AND email IN ({','.join('?' * len(own))})",
        [(utcnow(), t, *own) for t in tenant_ids],
    )


def account_back(conn, user) -> None:
    """The account is enabled again, or is being disabled or deleted afresh: what was decided about its address while it
    was gone before is over, so the address is asked about again."""
    own = [a for a in (user["username"], user["entra_upn"]) if a]
    conn.execute(
        "DELETE FROM contact_choices WHERE reason = ? AND contact_id IN"
        f" (SELECT id FROM contacts WHERE email IN ({','.join('?' * len(own))}))",
        (GONE, *own),
    )


def decide(conn, contact_id: int, reason: str, about: About, choice: str, user: str) -> None:
    """Keep sending to a contact, or leave it out without mentioning it again."""
    where = (contact_id, reason, *((None, None) if reason == GONE else (about.schedule_id, about.alert_id)))
    conn.execute(
        "DELETE FROM contact_choices WHERE contact_id = ? AND reason = ? AND schedule_id IS ? AND alert_id IS ?", where
    )
    conn.execute(
        "INSERT INTO contact_choices (contact_id, reason, schedule_id, alert_id, choice, decided_by, decided_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (*where, choice, user, utcnow()),
    )


def forget_access(conn, schedule_id: int) -> None:
    """An email sends something else now, so who was kept on it without the access is asked about again."""
    conn.execute("DELETE FROM contact_choices WHERE reason = ? AND schedule_id = ?", (ACCESS, schedule_id))
