"""What a client's record in Hudu or IT Glue says: its parts, built from what was collected, as plain HTML tables.

It's documentation, not a review, for people who may not have access to these reports here. So a part never repeats a
report's own words, which can carry a verdict ("On, but never applies"): it's built from the stored data, and a column
such as State holds only words from a list in this file. Left out on purpose: findings and what to do about them,
prices, who has no MFA, which accounts are break-glass, policies that aren't on, and that a policy leaves anyone out.
Two clients that differ only in those things have the same record (tests/test_documentation_content.py).

Names come from the client's tenant and are sent as they are. Every value is escaped, and the only markup is ours.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from html import escape

from .. import authmethods, clouds, coverage, dnscheck, mailprotection, outsiders
from ..devices import parse_ts
from ..formatting import CAPABILITY_LABELS
from ..licences import sku_name
from ..reports.data_reports import DOMAIN_SERVICES
from ..reports.identity_reports import _roles as role_holders
from ..reports.subscriptions import STATUS
from ..reports.subscriptions import _next_dates as next_dates
from ..snapshot import TenantSnapshot
from ..values import as_text

ROWS = 200  # rows of one table sent at most
CELL = 300  # characters of one cell
# IT Glue is said to drop a text box over 65,535 bytes without an error, so a part stays well under it.
PART_BYTES = 48_000
NAME_MAX = 200
MORE = "And {:,} more in Office Sentry."
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]")


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]
    rows: list[list[str]]
    empty: str = "None."
    title: str = ""
    note: str = ""  # said under it, whatever its rows are
    more: int = 0  # rows left out of the record


@dataclass
class Built:
    """One part, ready to show or send: its tables, or why there are none."""

    key: str
    title: str
    tables: list[Table] = field(default_factory=list)
    missing: str = ""

    @property
    def html(self) -> str:
        if self.missing:
            return f"<p>{_text(self.missing)}</p>"
        return "".join(_table_html(t) for t in self.tables)


@dataclass(frozen=True)
class Part:
    key: str
    title: str
    sends: str  # what it sends, for the settings page
    reports: tuple[str, ...]  # the detail reports that show the same: whoever sends or previews it can open them
    build: Callable[[Source], list[Table]]
    collector: str  # where most of it comes from: how old that is is how old the part is
    careful: str = ""  # why to think before sending it


class Missing(Exception):
    """Why a part has nothing to say, in words."""


NOT_YET = "Not collected yet."


class Source:
    """A client's stored data, as the parts read it."""

    def __init__(self, conn, tenant, now: datetime | None = None):
        self.tenant = tenant
        self.now = now or datetime.now(UTC)
        self.snap = TenantSnapshot(conn, tenant)

    def objects(self, collector: str, kind: str) -> list[dict]:
        found = self.snap.objects(collector, kind)
        if found is None:
            raise Missing(NOT_YET)
        return [o for o in found if isinstance(o, dict)]


def _plain(value) -> str:
    """A cell as one line of text."""
    text = " ".join(_CONTROL.sub(" ", "" if value is None else str(value)).split())
    return text if len(text) <= CELL else text[: CELL - 1] + "…"


def _table(columns: tuple[str, ...], rows, empty: str = "None.", title: str = "", note: str = "") -> Table:
    return Table(columns, [[_plain(v) for v in row] for row in rows], empty, title, note)


def _yes(value) -> str:
    return "Yes" if value else "No"


# -- The parts -----------------------------------------------------------------


def _tenant(src: Source) -> list[Table]:
    found = src.objects("tenant_profile", "organization")
    if not found:
        raise Missing(NOT_YET)
    org = found[0]
    domains = [d for d in org.get("verifiedDomains") or [] if isinstance(d, dict)]
    default = next((d.get("name") for d in domains if d.get("isDefault")), "")
    initial = next((d.get("name") for d in domains if d.get("isInitial")), "")
    covered = src.snap.capabilities or {}
    rows = [
        ("Organisation", org.get("displayName")),
        ("Tenant ID", org.get("id") or org.get("_id")),
        ("Default domain", default),
        ("First domain", initial),
        ("Country", org.get("countryLetterCode")),
        ("Microsoft cloud", clouds.of(src.tenant).label),
        ("Directory sync from on-premises", "On" if org.get("onPremisesSyncEnabled") else "Off"),
        ("Licences include", ", ".join(name for key, name in CAPABILITY_LABELS.items() if covered.get(key))),
    ]
    return [_table(("Setting", "Value"), [(name, value or "Not known") for name, value in rows])]


SIGNS_IN = {"Managed": "Microsoft Entra ID", "Federated": "Another identity provider"}


def _mail_by_domain(src: Source) -> dict[str, str]:
    """Where each domain's mail goes, from its public MX records."""
    out = {}
    for row in src.snap.objects("domain_health", "domain") or []:
        h = dnscheck.DomainHealth.from_dict(row)
        if h.microsoft_365:
            via = "Microsoft 365"
        elif h.sends_mail and h.mx:
            via = h.mx[0]
        else:
            via = "Not checked" if "MX" in h.failed else "Doesn't receive mail"
        out[h.domain.lower()] = via
    return out


def _domains(src: Source) -> list[Table]:
    mail = _mail_by_domain(src)
    domains = [d for d in src.objects("directory_sync", "domain") if d.get("isVerified") is not False]
    domains.sort(key=lambda d: (not d.get("isDefault"), str(d["_id"]).lower()))
    rows = [
        (
            d["_id"],
            _yes(d.get("isDefault")),
            SIGNS_IN.get(d.get("authenticationType"), "Not known"),
            # Only the services Office Sentry has a name for.
            ", ".join(DOMAIN_SERVICES[s] for s in DOMAIN_SERVICES if s in (d.get("supportedServices") or ())),
            mail.get(str(d["_id"]).lower(), "Not checked"),
        )
        for d in domains
    ]
    return [_table(("Domain", "Default", "Signs in with", "Used for", "Receives mail through"), rows, "No domains.")]


def _whole(value) -> int:
    return value if isinstance(value, int) else 0


def _licences(src: Source) -> list[Table]:
    skus = [s for s in src.objects("tenant_profile", "subscribed_sku") if isinstance(s.get("skuId"), str)]
    subs = [s for s in src.snap.objects("tenant_profile", "company_subscription") or [] if isinstance(s, dict)]
    dates = next_dates(subs, src.now)
    rows = []
    for s in skus:
        units = s.get("prepaidUnits") if isinstance(s.get("prepaidUnits"), dict) else {}
        # The ones in their grace period still work.
        bought, used = _whole(units.get("enabled")) + _whole(units.get("warning")), _whole(s.get("consumedUnits"))
        per_person = s.get("appliesTo") != "Company"
        when = dates.get(s["skuId"])
        rows.append(
            (
                sku_name(s.get("skuPartNumber")),
                STATUS.get(s.get("capabilityStatus"), "Not known"),
                bought,
                used if per_person else "Whole organisation",
                max(bought - used, 0) if per_person else "",
                day(when) if when else "Not known",
            )
        )
    rows.sort(key=lambda r: str(r[0]).lower())
    columns = ("Licence", "Status", "Bought", "Assigned", "Available", "Next renewal or end")
    return [_table(columns, rows, "No subscriptions.")]


ADMIN_KINDS = {"user": "User", "group": "Group", "servicePrincipal": "App"}


def _admins(src: Source) -> list[Table]:
    holders = role_holders(src.snap)
    if holders is None:
        raise Missing(NOT_YET)
    rows = []
    for p in holders.values():
        # Somebody who switched a role on for a few hours still holds it as eligible: the record isn't a log.
        for_now = p["activated"] and not p["for_good"]
        eligible = {*p["eligible"], *(p["active"] if for_now else ())}
        roles = [*([] if for_now else p["active"]), *(f"{name} (eligible)" for name in eligible)]
        kind = ADMIN_KINDS.get(p["type"], "Other")
        if p["type"] == "user" and p["outside"]:
            kind = outsiders.GUEST if p["userType"] == "Guest" else outsiders.OUTSIDE_MEMBER
        rows.append((p["label"], kind, ", ".join(sorted(roles))))
    # By name: the reports here put the ones that need attention first.
    rows.sort(key=lambda r: str(r[0]).lower())
    return [_table(("Account", "Kind", "Roles"), rows, "Nobody holds an admin role.")]


# On every record that has this part, whatever its policies are: said only where it's true, it would mark the
# policies worth looking at.
POLICY_NOTE = "Only policies that are on are listed. Exceptions and conditions aren't listed here."
_CONTROLS = {
    "mfa": "MFA",
    "block": "Block access",
    "compliantDevice": "Compliant device",
    "domainJoinedDevice": "Hybrid joined device",
    "approvedApplication": "Approved app",
    "compliantApplication": "App protection policy",
    "passwordChange": "Password change",
}


def _without_exceptions(policy: dict) -> dict:
    """The policy with who and what it leaves out taken away, before anything reads it."""
    conditions = policy.get("conditions") if isinstance(policy.get("conditions"), dict) else {}
    kept = {
        part: {k: v for k, v in value.items() if not k.startswith("exclude")} if isinstance(value, dict) else value
        for part, value in conditions.items()
    }
    return {**policy, "conditions": kept}


def _requires(policy: dict) -> str:
    grant = policy.get("grantControls") if isinstance(policy.get("grantControls"), dict) else {}
    needed = sorted({_CONTROLS.get(c, "Another control") for c in coverage.grants(policy)})
    if not needed:
        return "Session controls" if policy.get("sessionControls") else "Nothing"
    return (" and " if str(grant.get("operator") or "").upper() == "AND" else " or ").join(needed)


def _sign_in(src: Source) -> list[Table]:
    defaults = src.objects("conditional_access", "security_defaults")
    directory = coverage.directory(src.snap)
    if directory is None:
        raise Missing(NOT_YET)
    on = bool(defaults and defaults[0].get("isEnabled"))
    rows = []
    for policy in src.objects("conditional_access", "ca_policy"):
        if policy.get("state") != "enabled":
            continue
        seen = coverage.describe(_without_exceptions(policy), directory)
        rows.append((coverage.policy_name(policy), seen.include_summary or seen.users, seen.apps, _requires(policy)))
    rows.sort(key=lambda r: r[0].lower())
    policies = _table(
        ("Policy", "Applies to", "Apps", "Requires"), rows, "No policies are on.", "Conditional Access", POLICY_NOTE
    )
    return [_table(("Setting", "Value"), [("Security defaults", "On" if on else "Off")]), policies, *_methods(src)]


def _methods(src: Source) -> list[Table]:
    found = src.snap.objects("auth_methods_policy", "auth_method_config")
    if found is None:
        return []
    order = {key: i for i, key in enumerate(authmethods.POLICY_ORDER)}
    rows = [
        (authmethods.POLICY_METHODS[c["_id"]].label, "On" if c.get("state") == "enabled" else "Off")
        for c in sorted(found, key=lambda c: order.get(c["_id"], len(order)))
        if c["_id"] in authmethods.POLICY_METHODS
    ]
    return [_table(("Method", "Allowed"), rows, "Not known.", "Sign-in methods")]


CONNECTOR_TYPES = {"Partner": "Partner organisation", "OnPremises": "Their own mail server"}


def _mail(src: Source) -> list[Table]:
    if mailprotection.parts(src.snap).get("connectors") != "read":
        raise Missing("Not collected yet, or the client has no Exchange Online.")
    rows = []
    for c in mailprotection.objects(src.snap, "connector"):
        incoming = c.get("direction") == "in"
        named = mailprotection.text_list(c.get("SenderDomains" if incoming else "RecipientDomains"))
        domains = ["Any domain" if d == "*" else d for d in map(mailprotection.domain_of, named)]
        rows.append(
            (
                as_text(c.get("Name")),
                "Incoming" if incoming else "Outgoing",
                CONNECTOR_TYPES.get(as_text(c.get("ConnectorType")), "Not known"),
                _yes(c.get("Enabled") is not False),
                ", ".join(domains),
            )
        )
    rows.sort(key=lambda r: (r[1], r[0].lower()))
    empty = "No connectors: mail comes and goes directly."
    return [_table(("Connector", "Direction", "Connects to", "On", "Domains"), rows, empty)]


PARTS: dict[str, Part] = {
    p.key: p
    for p in (
        Part(
            "tenant",
            "Tenant",
            "Its name, tenant ID, main domains, country and directory sync.",
            ("tenant-settings",),
            _tenant,
            "tenant_profile",
        ),
        Part(
            "domains",
            "Domains",
            "Each domain, how it signs in, what it's used for and where its mail goes.",
            ("hybrid", "domains"),
            _domains,
            "directory_sync",
        ),
        Part(
            "licences",
            "Licences",
            "Each licence with how many are bought, assigned and available, and when it renews.",
            ("subscriptions",),
            _licences,
            "tenant_profile",
        ),
        Part(
            "mail",
            "Mail routing",
            "Mail connectors, and the domains they're for.",
            ("mail-protection",),
            _mail,
            mailprotection.COLLECTOR,
        ),
        Part(
            "admins",
            "Admins",
            "Each account with an admin role, and its roles.",
            ("admins",),
            _admins,
            "admin_roles",
            "Names the accounts an attacker would want most.",
        ),
        Part(
            "sign_in",
            "Sign-in protection",
            "Security defaults, the Conditional Access policies that are on, and the sign-in methods allowed.",
            ("conditional-access", "auth-methods"),
            _sign_in,
            "conditional_access",
            "Shows what does and doesn't protect sign-in.",
        ),
    )
}
# Off until an admin ticks them: together they say who to attack and how, to everyone who can read the company there.
SENT_AT_FIRST = tuple(k for k, p in PARTS.items() if not p.careful)


# -- The record ------------------------------------------------------------------

KEPT = "Kept up to date by Office Sentry"
KEPT_BY = (
    "Office Sentry. Please don't edit this record: Office Sentry stops updating it if anyone does. "
    "Put your own notes in a record of your own."
)
STOPPED = "No longer updated by Office Sentry since"
CLEARED = "Emptied by Office Sentry. You can delete this record."
CLEARED_NAME = "Emptied by Office Sentry"


@dataclass(frozen=True)
class Field:
    """One field of the record type Office Sentry makes in Hudu or IT Glue. ``rich`` holds HTML; the rest are text.
    The names have only letters and spaces: Hudu's own documents don't agree on how it writes any others."""

    key: str
    name: str
    rich: bool = False
    hint: str = ""
    listed: bool = False  # a column in the tool's own list of records


TYPE_NAME = "Microsoft 365 (Office Sentry)"
FIELDS: tuple[Field, ...] = (
    Field("state", "State", listed=True),
    Field("confirmed", "Last confirmed", hint="When this was last checked with Microsoft 365", listed=True),
    Field("kept_by", "Kept by"),
    Field("link", "Office Sentry link"),
    *(Field(p.key, p.title.replace("-", " "), rich=True) for p in PARTS.values()),
    Field("reference", "Office Sentry reference", hint="How Office Sentry knows this record is its own"),
)


@dataclass
class Record:
    """A client's record as it would be sent."""

    name: str
    parts: list[Built]
    values: dict[str, str]
    # Changes when anything but the date does, so an unchanged record isn't written again every night.
    digest: str
    # When the oldest of its parts was last collected: what "Last confirmed" says. "" while nothing was.
    confirmed: str = ""


def reference(install: str, tenant) -> str:
    """What marks a record as this install's, for this client. It's how a record is found again, and checked before
    each write. Not a secret."""
    return f"office-sentry:{install}:{tenant['id']}"


def emptied(install: str) -> dict[str, str]:
    """Every field of a record that's been emptied, under ``CLEARED_NAME``. Nothing in it says whose it was: it may be
    in another client's company."""
    kept = {"state": CLEARED, "kept_by": KEPT_BY, "reference": f"office-sentry:{install}:emptied"}
    return {f.key: kept.get(f.key, "") for f in FIELDS}


def record_name(tenant) -> str:
    return _plain(f"Microsoft 365: {tenant['name']}")[:NAME_MAX]


def build(conn, tenant, *, parts, link: str, install: str, now: datetime | None = None) -> Record:
    """The client's record with the chosen ``parts``, from what's stored now."""
    src = Source(conn, tenant, now)
    built = []
    for key, part in PARTS.items():
        if key not in parts:
            continue
        one = Built(key, part.title)
        try:
            tables = part.build(src)
            one.tables = [_cut(t, PART_BYTES // max(len(tables), 1)) for t in tables]
        except Missing as exc:
            one.missing = str(exc)
        built.append(one)
    by_key = {b.key: b for b in built}
    runs = [src.snap.runs.get(PARTS[b.key].collector) for b in built if not b.missing]
    confirmed = min((r["finished_at"] for r in runs if r and r["finished_at"]), default="")
    values = {
        "state": KEPT,
        "confirmed": day(parse_ts(confirmed)) if confirmed else "Not yet",
        "kept_by": KEPT_BY,
        "link": link,
        **{key: by_key[key].html if key in by_key else "" for key in PARTS},
        "reference": reference(install, tenant),
    }
    name = record_name(tenant)
    same = {k: v for k, v in values.items() if k != "confirmed"} | {"name": name}
    digest = hashlib.sha256(json.dumps(same, sort_keys=True).encode()).hexdigest()
    return Record(name, built, values, digest, confirmed)


def worth_sending(record: Record) -> bool:
    """Whether there's anything in it yet: a client nothing was collected for gets no record of empty parts."""
    return any(not p.missing for p in record.parts)


def day(when: datetime) -> str:
    return f"{when.day} {when:%B %Y}"


def _text(value: str) -> str:
    return escape(_plain(value), quote=True)


def _row_html(row: list[str]) -> str:
    return "<tr>" + "".join(f"<td>{_text(c)}</td>" for c in row) + "</tr>"


def _cut(table: Table, limit: int) -> Table:
    """The table with only the rows that are sent, so that a preview shows those and no others."""
    kept, size = [], 0
    for row in table.rows[:ROWS]:
        size += len(_row_html(row).encode())
        if size > limit:
            break
        kept.append(row)
    return replace(table, rows=kept, more=len(table.rows) - len(kept))


def _table_html(table: Table) -> str:
    title = f"<p><strong>{_text(table.title)}</strong></p>" if table.title else ""
    said = f"<p>{_text(table.note)}</p>" if table.note else ""
    if not table.rows:
        return f"{title}<p>{_text(table.empty)}</p>{said}"
    head = "".join(f"<th>{_text(c)}</th>" for c in table.columns)
    body = "".join(map(_row_html, table.rows))
    note = f"<p>{MORE.format(table.more)}</p>" if table.more else ""
    return f"{title}<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>{note}{said}"
