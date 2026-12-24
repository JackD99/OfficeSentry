"""What a client's own people are really shown: every page, report and evidence scheme in the client portal, asked
of the access checks as each of their accounts (``access.as_person``), never worked out from the boxes ticked on the
Client portal page. A role that keeps something back, an override on one account, an account from another company's
Microsoft organisation and a report whose add-on (or Azure) is off all count, because the checks that open the page
say so.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from flask import g

from .. import client_portal as portal
from .. import grades, store
from ..reports import data_reports, schemes
from ..reports.registry import DECLARED
from . import access

# The page that stands for each part of the portal. A part with none is on the client's home page.
PAGE_OF = {
    "review": "reports.tenant_report",
    "findings": "reports.tenant_findings",
    "history": "email.report_history",
    "changes": "across.tenant_changes",
    "users": "people.people",
    "emails": "email.tenant_emails",
    "replies": "client_portal.reply",
}

Item = tuple[str, str]  # ("page", "findings"), ("report", "mfa"), ("scheme", "iso27001"), as client_portal.item_for


def items(choice: portal.Choice) -> list[Item]:
    """Everything a choice shows, in the order the portal lists it."""
    return [
        *(("page", k) for k in portal.PAGE_KEYS if k in choice.pages),
        *(("report", k) for k in data_reports.REPORTS if choice.reports is None or k in choice.reports),
        *(("scheme", k) for k in schemes.SCHEMES if choice.schemes is None or k in choice.schemes),
    ]


def title(item: Item) -> str:
    kind, key = item
    if kind == "page":
        return portal.PAGE_TITLES[key]
    return DECLARED[key].title if kind == "report" else schemes.SCHEMES[key].title


def accounts(tenant_id: int) -> list:
    """The client accounts that can sign in and were given this client."""
    return g.db.execute(
        "SELECT u.* FROM users u JOIN user_tenants ut ON ut.user_id = u.id"
        " WHERE ut.tenant_id = ? AND u.role = 'client' AND u.disabled = 0 ORDER BY u.username COLLATE NOCASE",
        (tenant_id,),
    ).fetchall()


def opened(user, tenant_id: int, asked: Iterable[Item]) -> frozenset[Item]:
    """Those of ``asked`` this account is shown on this client, as the pages themselves decide it."""
    with access.as_person(user):
        hidden = data_reports.hidden(g.db, store.get_tenant(g.db, tenant_id))  # an add-on or Azure that's off

        def shows(item: Item) -> bool:
            kind, key = item
            if kind == "report":
                return key not in hidden and access.can_open("reports.data_report", tenant_id=tenant_id, key=key)
            if kind == "scheme":
                return access.can_open("evidence.scheme_page", tenant_id=tenant_id, scheme=key)
            if key in PAGE_OF:
                return access.can_open(PAGE_OF[key], tenant_id=tenant_id)
            # Their grade and how they compare are parts of the home page (client_home.py).
            return (
                access.can_open("tenants.tenant", tenant_id=tenant_id)
                and access.portal_of(tenant_id).shows_page(key)
                and access.can("reports.security", tenant_id)
                and (key != "grade" or grades.shown_to_clients(g.db))
            )

        return frozenset(i for i in asked if shows(i))


@dataclass
class Seen:
    """Accounts that are shown the same things."""

    names: list[str] = field(default_factory=list)
    role: str = ""
    shown: list[Item] = field(default_factory=list)
    kept_back: list[Item] = field(default_factory=list)  # the portal shows it, but something about the account doesn't
    off: list[Item] = field(default_factory=list)  # the portal shows it, but what it comes from is off

    def titles(self, kind: str) -> list[str]:
        return [title(i) for i in self.shown if i[0] == kind]

    @property
    def missing(self) -> list[str]:
        return [title(i) for i in self.kept_back]

    @property
    def turned_off(self) -> dict[str, list[str]]:
        """The titles in ``off``, by what they come from ("Azure", "the audit log add-on")."""
        out: dict[str, list[str]] = {}
        for item in self.off:
            out.setdefault(DECLARED[item[1]].comes_from, []).append(title(item))
        return out


def _off(tenant_id: int, asked: Iterable[Item]) -> set[Item]:
    """Those of ``asked`` nobody is shown here because the add-on or Azure they come from is off."""
    hidden = data_reports.hidden(g.db, store.get_tenant(g.db, tenant_id))
    return {i for i in asked if i[0] == "report" and i[1] in hidden}


def seen(tenant_id: int) -> list[Seen]:
    """What each of this client's accounts is shown now, with those shown the same together."""
    chosen = items(portal.for_tenant(g.db, tenant_id).choice)
    off = _off(tenant_id, chosen)
    alike: dict[tuple, Seen] = {}
    for user in accounts(tenant_id):
        shown, role = opened(user, tenant_id, chosen), access.access_of(user).role.name
        group = alike.setdefault((role, shown), Seen(role=role))
        group.names.append(user["username"])
        group.shown = [i for i in chosen if i in shown]
        group.kept_back = [i for i in chosen if i not in shown and i not in off]
        group.off = [i for i in chosen if i in off]
    return list(alike.values())


def nobody_opens(tenant_id: int, asked: Iterable[Item]) -> list[Item]:
    """Those of ``asked`` that no account at this client would be shown, whether or not add-ons and Azure are on."""
    off = _off(tenant_id, asked := list(asked))
    left = [i for i in asked if i not in off]
    for user in accounts(tenant_id):
        if not left:
            break
        shown = opened(user, tenant_id, left)
        left = [i for i in left if i not in shown]
    return left
