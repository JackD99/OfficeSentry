"""The rows behind the reports on what was noticed overnight: what differed from one night's read to the next
(``officesentry/overnight.py``). Nothing here says who did it, because nobody wrote it down; the directory's own log
does for what's in it (``activity_tables.py``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime, timedelta

from ... import overnight, phone_numbers
from ...devices import parse_ts
from ...mailflow import tenant_domains
from ...overnight import Looked, Noticed
from ...snapshot import TenantSnapshot
from ...text import plural
from ..data_reports import DataReport, Section, _describe_actions, _describe_conditions, _when
from ..intune_policies import _group_names, assigned_to
from ..registry import source

NOTICED, BEFORE_THAT = "Noticed (UTC)", "Last read before (UTC)"


def _looked(
    snap: TenantSnapshot, now: datetime, report: DataReport, collector: str, watches, beside=()
) -> tuple[Looked, str]:
    """What a data source's nights say, and how far back they go in words. The report says when that's less than it
    covers: nothing noticed isn't an answer for a time before the first read."""
    end = parse_ts(snap.as_of) or now
    start = overnight.since(end)
    looked = overnight.look(snap.conn, snap.tenant["id"], collector, watches, start, end, beside)
    if not looked.first or looked.first == looked.last:
        report.unavailable = "This has to be read on two nights before one can be compared with the other."
        return looked, ""
    first = max(parse_ts(looked.first), start)
    if first - start <= timedelta(days=1):
        return looked, f"The last {overnight.DAYS} days"
    report.notes.append(
        f"Nights before {first:%d %b %Y} weren't read, or are no longer kept, so older changes aren't here."
    )
    return looked, f"The last {plural(max((end - first).days, 1), 'day')}, as far back as its nightly reads go"


def _table(
    title: str,
    columns: list[str],
    span: str,
    about: str,
    collector: str,
    rows: Iterable[tuple[Noticed, list]],
    optional: tuple[str, ...] = (),
    change: str = "Change",
) -> Section:
    table = Section(
        title,
        [NOTICED, change, *columns, BEFORE_THAT],
        intro=f"{span}. {about} Found by comparing one night's read with the next, so who did it isn't known.",
        empty="Nothing noticed in this time.",
        compare=False,
        optional=(BEFORE_THAT, *optional),
        ask=change,
        needs=(collector,),
    )
    for n, row in sorted(rows, key=lambda r: r[0].at, reverse=True):
        table.add([_when(n.at), *row, _when(n.since)])
    return table


def _ours(snap: TenantSnapshot) -> set[str]:
    return tenant_domains(snap) or set()


def _gap(*spans: str) -> str:
    """The span to give for a table made from two data sources: the shorter, which comes with its own words."""
    return max(spans, key=len)


# -- Mail -----------------------------------------------------------------------------------------


@source(
    "night-mailboxes",
    "Mailbox changes noticed overnight",
    "Mailboxes that appeared or went, and forwarding, holds and ways in that changed.",
    ("mailboxes",),
    needs=("reports.email",),
    dated=False,
)
def mailboxes(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "mailboxes", overnight.MAILBOXES)
    if span:
        report.sections.append(
            _table(
                "Mailbox changes",
                ["Mailbox", "Before", "After", "Stands out"],
                span,
                "Mailboxes added and gone, and settings that changed.",
                "mailboxes",
                ((n, list(row)) for n, *row in overnight.mailbox_changes(looked, _ours(snap))),
            )
        )


@source(
    "night-mailbox-access",
    "Mailbox access that changed overnight",
    "Who could open or send as whose mailbox one night and not the next.",
    ("mailboxes",),
    needs=("reports.email",),
    dated=False,
)
def mailbox_access(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "mailboxes", overnight.MAILBOX_ACCESS, overnight.MAILBOX_ACCESS_BESIDE)
    if span:
        report.sections.append(
            _table(
                "Mailbox access changes",
                ["Person", "Mailbox", "What it allows"],
                span,
                "Access given to somebody, and taken away.",
                "mailboxes",
                ((n, list(row)) for n, *row in overnight.access_changes(looked)),
            )
        )


def _does(rule: dict) -> str:
    return f"{_describe_conditions(rule.get('conditions') or {})}: {_describe_actions(rule)}"


@source(
    "night-inbox-rules",
    "Inbox rules that changed overnight",
    "Rules that appeared in a mailbox, went, or do something else now.",
    ("inbox_rules", "mailboxes"),
    needs=("reports.email",),
    dated=False,
)
def inbox_rules(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "inbox_rules", overnight.INBOX_RULES, overnight.INBOX_RULES_BESIDE)
    if span:
        report.sections.append(
            _table(
                "Inbox rule changes",
                ["Mailbox", "Rule", "Before", "After", "Stands out"],
                span,
                "Rules added, removed and changed.",
                "inbox_rules",
                ((n, list(row)) for n, *row in overnight.rule_changes(looked, _ours(snap), _does)),
            )
        )


@source(
    "night-mail-phones",
    "Phones that got mail, noticed overnight",
    "Phones and tablets added to a mailbox, gone from one, allowed or blocked.",
    ("mobile_devices",),
    needs=("reports.email",),
    dated=False,
)
def mail_phones(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "mobile_devices", overnight.PHONES)
    if span:
        report.sections.append(
            _table(
                "Phones on mailboxes",
                ["Mailbox", "Phone", "Mail app", "Before", "After"],
                span,
                "Phones added, gone, allowed and blocked.",
                "mobile_devices",
                ((n, list(row)) for n, *row in overnight.phone_changes(looked)),
            )
        )


@source(
    "night-mail-lists",
    "Distribution lists that changed overnight",
    "Lists added and gone, and who joined, left or owns each.",
    ("distribution_lists",),
    needs=("reports.email",),
    dated=False,
)
def mail_lists(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "distribution_lists", overnight.LISTS)
    if span:
        report.sections.append(
            _table(
                "Distribution list changes",
                ["List", "Address", "Who"],
                span,
                "Lists added and gone, and who's on them. Lists of 200 people or more aren't compared by person.",
                "distribution_lists",
                ((n, list(row)) for n, *row in overnight.list_changes(looked)),
                ("Address",),
            )
        )


@source(
    "night-mail-protection",
    "Mail protection that changed overnight",
    "Spam, phishing and malware settings, mail flow rules, connectors, and who gets past the filters.",
    ("mail_protection", "email_threats"),
    needs=("reports.email",),
    dated=False,
)
def mail_protection(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    policies, span = _looked(
        snap, now, report, "mail_protection", overnight.MAIL_PROTECTION, overnight.MAIL_PROTECTION_BESIDE
    )
    if not span:
        return
    # A client whose allow list can't be compared yet still has its policies.
    aside = replace(report, notes=[], sections=[])
    allows, allow_span = _looked(snap, now, aside, "email_threats", overnight.ALLOWS, overnight.ALLOWS_BESIDE)
    if allow_span and allow_span != span:
        report.notes.append("The Tenant Allow/Block List was first read on another day than the policies.")
    report.sections += [
        _table(
            "Mail protection changes",
            ["What", "Name", "Before", "After"],
            span,
            "Policies, mail flow rules and connectors added, gone and changed.",
            "mail_protection",
            ((n, list(row)) for n, *row in overnight.protection_changes(policies)),
        ),
        _table(
            "Let past the filters",
            ["Kind", "Who or what", "Where it's set"],
            _gap(span, allow_span),
            "Senders, links, files and addresses allowed through, and those that no longer are.",
            "mail_protection",
            ((n, list(row)) for n, *row in overnight.allow_changes(policies, allows)),
        ),
    ]


@source(
    "night-mail-records",
    "Email records that changed overnight",
    "Each domain's MX, SPF, DKIM, DMARC and MTA-STS records, before and after.",
    ("domain_health",),
    needs=("reports.email",),
    dated=False,
)
def mail_records(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "domain_health", overnight.DNS)
    if span:
        report.sections.append(
            _table(
                "Email record changes",
                ["Domain", "Before", "After"],
                span,
                "What public DNS said about each domain's email.",
                "domain_health",
                ((n, list(row)) for n, *row in overnight.record_changes(looked)),
                change="Record",
            )
        )


# -- Files and Teams ------------------------------------------------------------------------------


@source(
    "night-shared-files",
    "Sharing that ended, noticed overnight",
    "Files and folders that were shared one night and not the next.",
    ("shared_files",),
    needs=("reports.files",),
    dated=False,
)
def shared_files(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "shared_files", overnight.SHARED_FILES, overnight.SHARED_FILES_BESIDE)
    if span:
        report.sections.append(
            _table(
                "Sharing that ended",
                ["File or folder", "Where", "Outside people", "Shared by"],
                span,
                "The sharing was stopped, or the file was deleted or moved.",
                "shared_files",
                (
                    (n, [was, name, where, people, by])
                    for n, name, where, was, people, by in overnight.sharing_ended(looked)
                ),
                change="Who could open it",
            )
        )


@source(
    "night-sites",
    "Site changes noticed overnight",
    "Sites that appeared or went, and who gained or lost one.",
    ("site_access",),
    needs=("reports.files",),
    dated=False,
)
def sites(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "site_access", overnight.SITES, overnight.SITES_BESIDE)
    if not span:
        return
    report.sections += [
        _table(
            "Site changes",
            ["Site", "Link"],
            span,
            "Sites added and gone, and whether they can be shared outside.",
            "site_access",
            ((n, list(row)) for n, *row in overnight.site_changes(looked)),
        ),
        _table(
            "Site access changes",
            ["As", "Who", "Site"],
            span,
            "Who gained or lost a site: its admins, its guests, and what its main library is shared with.",
            "site_access",
            ((n, list(row)) for n, *row in overnight.site_access_changes(looked)),
        ),
    ]


@source(
    "night-teams",
    "Team changes noticed overnight",
    "Teams, channels and team apps that appeared or went.",
    ("teams",),
    needs=("reports.files",),
    dated=False,
)
def teams(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "teams", overnight.TEAMS)
    if span:
        report.sections.append(
            _table(
                "Team changes",
                ["Team", "Channel or app"],
                span,
                "Teams, channels and apps added and gone.",
                "teams",
                ((n, list(row)) for n, *row in overnight.team_changes(looked)),
            )
        )


# -- Computers ------------------------------------------------------------------------------------


@source(
    "night-computers",
    "Computer changes noticed overnight",
    "Devices that joined or left Intune, and compliance, encryption and antivirus that changed.",
    ("devices", "device_health"),
    needs=("reports.devices",),
    dated=False,
)
def computers(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "devices", overnight.COMPUTERS, overnight.COMPUTERS_BESIDE)
    if not span:
        return
    report.sections.append(
        _table(
            "Device changes",
            ["Device", "Person", "System", "Before", "After"],
            span,
            "Devices that joined or left Intune, and whether each meets the rules and is encrypted.",
            "devices",
            ((n, list(row)) for n, *row in overnight.computer_changes(looked)),
            ("System",),
        )
    )
    aside = replace(report, notes=[], sections=[])
    protected, protected_span = _looked(snap, now, aside, "device_health", overnight.ANTIVIRUS)
    if not protected_span:
        report.notes.append("Antivirus hasn't been read on two nights yet, so its changes aren't here.")
        return
    named = {d["_id"]: d for d in snap.objects("devices", "managed_device") or []}
    report.sections.append(
        _table(
            "Antivirus changes",
            ["Device", "Person"],
            protected_span,
            "Protection that was on one night and off the next, or back on.",
            "device_health",
            (
                (n, [change, d.get("deviceName") or "A device that's gone", d.get("userPrincipalName")])
                for n, change, device in overnight.antivirus_changes(protected)
                for d in (named.get(device, {}),)
            ),
        )
    )


@source(
    "night-device-policies",
    "Device policies that changed overnight",
    "Intune policies added, gone and changed, with the settings before and after.",
    ("intune_policies", "groups"),
    needs=("reports.devices",),
    dated=False,
)
def device_policies(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(
        snap, now, report, "intune_policies", overnight.DEVICE_POLICIES, overnight.DEVICE_POLICIES_BESIDE
    )
    if span:
        groups = _group_names(snap)
        report.sections.append(
            _table(
                "Device policy changes",
                ["What", "Name", "Before", "After"],
                span,
                "Policies added, gone and changed.",
                "intune_policies",
                (
                    (n, list(row))
                    for n, *row in overnight.policy_changes(looked, lambda policy: assigned_to(policy, groups))
                ),
            )
        )


@source(
    "night-intune-admins",
    "Intune admins who changed overnight",
    "Who gained or lost an Intune admin role.",
    ("intune_roles",),
    needs=("reports.identity",),
    dated=False,
)
def intune_admins(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "intune_roles", overnight.INTUNE_ADMINS, overnight.INTUNE_ADMINS_BESIDE)
    if span:
        report.sections.append(
            _table(
                "Intune admin changes",
                ["Person", "Through the group"],
                span,
                "Who gained or lost an Intune admin role.",
                "intune_roles",
                ((n, list(row)) for n, *row in overnight.intune_admin_changes(looked)),
            )
        )


# -- Sign-in, and the client as a whole -----------------------------------------------------------


@source(
    "night-mfa",
    "MFA that changed overnight",
    "Who set up MFA, who lost it, and whose methods changed.",
    ("mfa_registration",),
    needs=("reports.identity",),
    dated=False,
)
def mfa(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "mfa_registration", overnight.MFA)
    if span:
        report.sections.append(
            _table(
                "MFA changes",
                ["Person", "Before", "After"],
                span,
                "What each person could prove who they are with. Guests aren't here.",
                "mfa_registration",
                ((n, list(row)) for n, *row in overnight.mfa_changes(looked)),
            )
        )


@source(
    "night-secure-score",
    "Secure Score steps gained and lost",
    "Which of Microsoft's steps gained or lost points, and when.",
    ("secure_score",),
    needs=("reports.tenant",),
    dated=False,
)
def secure_score(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "secure_score", overnight.SCORE)
    if span:
        titles = {p["_id"]: p.get("title") for p in snap.objects("secure_score", "secure_score_control_profile") or []}
        report.sections.append(
            _table(
                "Secure Score changes",
                ["Step", "Points before", "Points after"],
                span,
                "Steps whose points moved. Microsoft also moves them itself, when it changes how a step is counted.",
                "secure_score",
                (
                    (n, [change, titles.get(step) or step, _points(old), _points(new)])
                    for n, change, step, old, new in overnight.score_changes(looked)
                ),
            )
        )


def _points(value: float) -> int | float:
    return int(value) if value == int(value) else round(value, 2)


@source(
    "night-sharing-rules",
    "SharePoint sharing rules that changed overnight",
    "The client's own limits on sharing files, before and after.",
    ("tenant_policies",),
    needs=("reports.tenant",),
    dated=False,
)
def sharing_rules(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "tenant_policies", overnight.SHARING_RULES)
    if span:
        report.sections.append(
            _table(
                "Sharing rule changes",
                ["Setting", "Before", "After"],
                span,
                "The limits on sharing for every site.",
                "tenant_policies",
                ((n, list(row)) for n, *row in overnight.sharing_rule_changes(looked)),
            )
        )


@source(
    "night-data-rules",
    "Data protection rules that changed overnight",
    "Data loss, label and retention rules added, gone and changed.",
    ("data_protection",),
    needs=("reports.tenant",),
    dated=False,
)
def data_rules(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "data_protection", overnight.DATA_RULES, overnight.DATA_RULES_BESIDE)
    if span:
        report.sections.append(
            _table(
                "Data rule changes",
                ["What", "Name", "Before", "After"],
                span,
                "Rules added, gone, switched on or off and changed.",
                "data_protection",
                ((n, list(row)) for n, *row in overnight.data_rule_changes(looked)),
            )
        )


@source(
    "night-phone-numbers",
    "Phone numbers that moved",
    "Who has each number now, and who had it before.",
    ("phone_numbers", "users"),
    needs=("reports.tenant",),
    dated=False,
)
def numbers(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "phone_numbers", overnight.NUMBERS, overnight.NUMBERS_BESIDE)
    if not span:
        return
    people = {u["_id"].lower(): u for u in snap.objects("users", "user") or [] if isinstance(u.get("_id"), str)}

    def holder(row: dict) -> str:
        target = row.get("target")
        user = people.get(target.lower()) if isinstance(target, str) else None
        found = phone_numbers.Number("", row, user, bool(people))
        return found.holder or ("An account that's gone" if row.get("use") == phone_numbers.PERSON else found.use)

    report.sections.append(
        _table(
            "Phone number changes",
            ["Number", "Before", "After"],
            span,
            "Numbers added, gone and given to somebody else.",
            "phone_numbers",
            (
                (n, list(row))
                for n, *row in overnight.number_changes(looked, holder, phone_numbers.show_full(snap.conn))
            ),
        )
    )


@source(
    "night-domain-names",
    "Domain names that changed overnight",
    "Each domain's registrar, name servers and end date, before and after.",
    ("domain_registration",),
    needs=("reports.tenant",),
    dated=False,
)
def domain_names(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    looked, span = _looked(snap, now, report, "domain_registration", overnight.REGISTRATIONS)
    if span:
        report.sections.append(
            _table(
                "Domain name changes",
                ["Domain", "Before", "After"],
                span,
                "What the public registries said about each domain.",
                "domain_registration",
                ((n, list(row)) for n, *row in overnight.registration_changes(looked)),
            )
        )
