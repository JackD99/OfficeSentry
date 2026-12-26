"""Microsoft 365 usage per person, and licence right-sizing.

Reads the snapshot written by ``collectors/usage.py``. ``people(snap)`` gives
everyone's usage keyed by lower-case sign-in name, and ``person(snap, upn)``
one person's, for any page that shows a single account. ``rightsize`` decides
whether someone could move to a cheaper licence; it reads usage only, never
Graph.

Microsoft's usage reports run a couple of days behind and cover the last
``ACTIVE_DAYS`` days. When the tenant conceals names in usage reports, every
sign-in name is a 32-character code; the codes are stable across reports, so
people still line up with each other, just not with the tenant's accounts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

from .devices import parse_ts
from .licences import FREE_SKUS, SKU_NAMES, base_plan, same_edition
from .snapshot import TenantSnapshot
from .text import plural

ACTIVE_DAYS = 30
NEW_LICENCE_DAYS = 14  # a licence given this recently isn't called unused yet: the reports may not have it
COLLECTOR = "m365_usage"
DETAIL = "user_usage_detail"  # what each person does in Teams, OneDrive and SharePoint: only reports read it

# (key, label) in the order pages show them. "office" is the Office apps on any platform.
SERVICES = (
    ("exchange", "Email"),
    ("teams", "Teams"),
    ("onedrive", "OneDrive"),
    ("sharepoint", "SharePoint"),
    ("office", "Office apps"),
)
# What somebody used Teams on, as ``user_usage_detail`` keeps it.
TEAMS_DEVICES = (
    ("windows", "Windows"),
    ("mac", "Mac"),
    ("linux", "Linux"),
    ("chromeos", "Chromebook"),
    ("web", "Web"),
    ("iphone", "iPhone or iPad"),
    ("android", "Android"),
)
TEAMS_PHONES = {"iphone", "android"}
APPS = (
    ("outlook", "Outlook"),
    ("word", "Word"),
    ("excel", "Excel"),
    ("powerPoint", "PowerPoint"),
    ("oneNote", "OneNote"),
    ("teams", "Teams"),
)
PLATFORMS = (("windows", "Windows"), ("mac", "Mac"), ("mobile", "Mobile"), ("web", "Web"))
# (key, label) of the mail apps in Microsoft's email apps report. Each person's ``mailApps`` holds, per key, the
# versions Microsoft saw ("Undetermined" when it can't tell), and nothing for an app they didn't use.
MAIL_APPS = (
    ("windows", "Outlook for Windows"),
    ("mac", "Outlook for Mac"),
    ("mobile", "Outlook mobile"),
    ("web", "Outlook on the web"),
    ("macMail", "Mail for Mac"),
    ("otherMobile", "Other mobile mail apps"),
    ("pop", "POP"),
    ("imap", "IMAP"),
    ("smtp", "SMTP"),
)
PROTOCOLS = ("pop", "imap", "smtp")
# When each Outlook release for Windows and Mac leaves Microsoft's support (its lifecycle dates), by the year in
# its name. Microsoft 365's Outlook ("Outlook M365") is kept up to date, so it has none.
OUTLOOK_SUPPORT_ENDS = {
    2007: date(2017, 10, 10),
    2010: date(2020, 10, 13),
    2013: date(2023, 4, 11),
    2016: date(2025, 10, 14),
    2019: date(2025, 10, 14),
    2021: date(2026, 10, 13),
    2024: date(2029, 10, 9),
}
_YEAR = re.compile(r"\b(20\d\d)\b")

NAMES = "names"  # a report's part (``names_part``)
HASHED = re.compile(r"^[0-9A-Fa-f]{32}$")

CONCEALED_NOTICE = (
    "Microsoft is hiding people's names in this tenant's usage reports, so people show as codes and can't be "
    "matched to their accounts or licences by name. To show names: sign in to admin.microsoft.com as a Global "
    'Admin, open Settings, then Org settings, then Reports on the Services tab. Untick "Display concealed user, '
    'group, and site names in all reports" and save. Names appear after the next collection.'
)

# -- Licences -------------------------------------------------------------------------------

COPILOT = "Microsoft_365_Copilot"
EXCHANGE_P1, EXCHANGE_P2 = "EXCHANGESTANDARD", "EXCHANGEENTERPRISE"
# The sets below name plans by their ordinary edition; ``base_plan`` finds it for one sold without Teams.
# Plans that include the desktop Office apps, and what the same plan costs without them.
# None: there's no like-for-like plan without desktop apps (the security features would go too).
# "": an apps-only plan, so the cheaper option is no plan at all.
WITHOUT_DESKTOP = {
    "O365_BUSINESS_PREMIUM": "O365_BUSINESS_ESSENTIALS",
    "ENTERPRISEPACK": "STANDARDPACK",
    "SMB_BUSINESS": "",
    "OFFICESUBSCRIPTION": "",
    "SPB": None,
    "SPE_E3": None,
    "SPE_E5": None,
    "ENTERPRISEPREMIUM": None,
}
# Suites that include a mailbox, so someone who only uses email could have an Exchange Online plan instead.
MAIL_SUITES = {
    "O365_BUSINESS_ESSENTIALS",
    "O365_BUSINESS_PREMIUM",
    "SPB",
    "STANDARDPACK",
    "ENTERPRISEPACK",
    "ENTERPRISEPREMIUM",
    "SPE_E3",
    "SPE_E5",
    "SPE_F1",
    "DESKLESSPACK",
}
# Suites whose security features (Intune, Entra ID P1, Defender) a mail-only plan doesn't have.
SECURITY_SUITES = {"SPB", "SPE_E3", "SPE_E5", "ENTERPRISEPREMIUM"}
# Plans whose mailbox is 50 GB with no litigation hold: no home for a bigger mailbox, an archive or a hold.
SMALL_MAILBOX = {"O365_BUSINESS_ESSENTIALS", "STANDARDPACK", EXCHANGE_P1}
# Plans right-sizing can suggest; the prices page lists them so savings can be priced.
TARGETS = ("O365_BUSINESS_ESSENTIALS", "STANDARDPACK", EXCHANGE_P1, EXCHANGE_P2)
# Exchange Online Plan 1 holds 50 GB with no archive; leave headroom before suggesting it.
PLAN1_MAX_BYTES = 45 * 1024**3

_BY_PRODUCT: dict[str, str] = {}
for _part, _name in SKU_NAMES.items():
    _BY_PRODUCT.setdefault(_name.upper(), _part)  # the first where Microsoft has used several


def part_for_product(name: str | None) -> str | None:
    """SKU part number for a usage report's product name ("MICROSOFT 365 BUSINESS STANDARD")."""
    return _BY_PRODUCT.get((name or "").strip().upper())


# -- Reading the snapshot ---------------------------------------------------------------------


def concealed(upn: str | None) -> bool:
    return bool(HASHED.match(upn or ""))


def label(row: dict) -> str:
    """The person's name, or a short stable code when Microsoft hides names."""
    if row.get("concealed"):
        return f"Hidden name ({(row.get('upn') or '?')[:6]})"
    return row.get("upn") or row.get("name") or "Unknown"


def names_part(status: dict) -> dict[str, str]:
    """For a report's ``parts``: whether Microsoft hid names that day. A code for someone on one day and their name
    on the other would read as one person gone and another arrived, so What changed doesn't compare the two."""
    return {NAMES: "hidden" if status.get("concealed") else "shown"}


def owner_label(row: dict) -> str | None:
    """A SharePoint site's or OneDrive's owner from the usage reports, a hidden one shown as ``label`` shows people
    (the OneDrive report's code is the usage reports' code in lower case)."""
    owner = row.get("ownerPrincipalName") or row.get("owner")
    if (isinstance(owner, str) and concealed(owner)) or (row.get("concealed") and not owner):
        return label({"concealed": True, "upn": owner.upper() if isinstance(owner, str) else None})
    return owner


def status(snap: TenantSnapshot) -> dict | None:
    """The collector's status object, or None when usage hasn't been collected."""
    rows = snap.objects(COLLECTOR, "usage_status")
    return rows[0] if rows else None


def people(snap: TenantSnapshot) -> dict[str, dict]:
    """Everyone in the usage reports, keyed by lower-case sign-in name (or code)."""
    return {(r.get("upn") or "").lower(): r for r in snap.objects(COLLECTOR, "user_usage") or []}


def person(snap: TenantSnapshot, upn: str | None) -> dict | None:
    """One person's usage for a page about a single account, or None when they aren't in the reports.

    The row has ``active`` and ``lastActive`` per service key in ``SERVICES``,
    ``licensed`` per service, ``platforms`` (Office apps by platform, None when
    unknown), ``apps``, ``activations``, ``email`` and ``teamsCounts``. A count in
    any of them is None when Microsoft left it blank: not known, which isn't 0.
    """
    return people(snap).get((upn or "").lower()) if upn else None


def blocked(snap: TenantSnapshot) -> set[str]:
    """Lower-case sign-in names of accounts blocked from signing in. They can't use anything, so adoption
    figures leave them out; Licence waste counts their licences."""
    return {
        u["userPrincipalName"].lower()
        for u in snap.objects("users", "user") or []
        if u.get("accountEnabled") is False and isinstance(u.get("userPrincipalName"), str)
    }


def desktop_licensed(row: dict) -> bool:
    """Holds a plan that includes the desktop Office apps (Business Standard, E3), not a web-only one (Business
    Basic, E1, F3)."""
    return any(base_plan(part_for_product(p)) in WITHOUT_DESKTOP for p in row.get("products") or [])


def office_licensed(row: dict) -> bool:
    """Holds a plan that includes the Office apps: on the web, or on the desktop too."""
    bases = {base_plan(part_for_product(p)) for p in row.get("products") or []}
    return bool(bases & (MAIL_SUITES | set(WITHOUT_DESKTOP)))


def targets(parts) -> set[str]:
    """The plans right-sizing could suggest where these licences are held, so their prices can be asked for."""
    cheaper = {same_edition(p, target) for p in parts if (target := WITHOUT_DESKTOP.get(base_plan(p)))}
    return set(TARGETS) | cheaper


def licensed(row: dict) -> bool:
    """Holds a licence for a service, or any product that isn't a free one (Power Automate Free and the like)."""
    return any((row.get("licensed") or {}).values()) or any(
        "FREE" not in (p or "").upper() for p in row.get("products") or []
    )


def any_activity(row: dict) -> bool:
    return any((row.get("active") or {}).values()) or bool(row.get("copilotActive"))


def used(row: dict, key: str) -> bool | None:
    """Whether they used a service (a key of ``SERVICES``) in the period. None for the Office apps when Microsoft's
    report on those has nothing about them. The rest come from its active users report, which has everyone and
    leaves the date blank for a service never used."""
    if (row.get("active") or {}).get(key):
        return True
    platforms = row.get("platforms")
    if key == "office" and office_licensed(row) and (platforms is None or None in platforms.values()):
        return None
    return False


def used_nothing(row: dict) -> bool | None:
    """Whether they used nothing in the period. None when that can't be said: Microsoft doesn't say its Office apps
    report leaves out only people who used none (``used``)."""
    if any_activity(row):
        return False
    return None if used(row, "office") is None else True


def gets_email(row: dict) -> int | None:
    """The emails their mailbox received in the period: 0 with no licence for one, None when it isn't known."""
    return counts(row, "email")["received"] if (row.get("licensed") or {}).get("exchange") else 0


def counts(row: dict, part: str) -> dict:
    """How much email (``part`` "email") or Teams ("teamsCounts") they had. When the report leaves them out nothing is
    known: Microsoft says its email report has every licensed person, so that isn't none, and doesn't say who its
    Teams report has. Somebody with no licence for it has nothing to count."""
    if row.get(part):
        return row[part]
    keys, service = COUNTS[part]
    return dict.fromkeys(keys, None if (row.get("licensed") or {}).get(service) else "")


COUNTS = {
    "email": (("sent", "received", "read"), "exchange"),
    "teamsCounts": (("messages", "calls", "meetings"), "teams"),
}


def desktop_use(row: dict) -> bool | None:
    """Used the Office apps on Windows or a Mac in the period; None when the apps report wasn't read or doesn't say."""
    platforms = row.get("platforms")
    if platforms is None:
        return None
    on = [platforms.get("windows"), platforms.get("mac")]
    return True if any(on) else None if None in on else False


def email_only(row: dict) -> bool:
    """Active in email and nothing else: no Teams, files, desktop apps or web apps other than Outlook.

    False when the apps report wasn't read, since desktop app use can't be ruled out.
    """
    active = row.get("active") or {}
    if not active.get("exchange") or any(active.get(k) for k in ("teams", "onedrive", "sharepoint")):
        return False
    if desktop_use(row) is not False:
        return False
    apps = row.get("apps") or {}
    return not any(apps.get(k) for k, _ in APPS if k != "outlook")


def outlook_support_ends(version: str) -> date | None:
    """When an Outlook version from the email apps report ("Outlook 2016") leaves support; None for Microsoft 365's
    and for a version Microsoft couldn't tell."""
    found = _YEAR.search(version or "")
    return OUTLOOK_SUPPORT_ENDS.get(int(found.group(1))) if found else None


def microsoft_365_outlook(version: str) -> bool:
    """Whether a version is Microsoft 365's own Outlook, which is kept up to date. Microsoft's per-person report
    can call it "ProPlus", after what Microsoft 365 Apps used to be called."""
    return "M365" in version or version.casefold() == "proplus"


def old_outlook(row: dict, today: date) -> list[str]:
    """The Outlook versions someone used on Windows or a Mac that are out of support by ``today``."""
    apps = row.get("mailApps") or {}
    return sorted(
        {
            v
            for key in ("windows", "mac")
            for v in apps.get(key) or []
            if (end := outlook_support_ends(v)) and end <= today
        }
    )


def used_services(row: dict) -> list[str]:
    """Services used in the period. Outlook alone counts as email, not as using the Office apps."""
    active = dict(row.get("active") or {})
    if active.get("office") and not desktop_use(row) and set(row.get("apps") or {}) <= {"outlook"}:
        active["office"] = desktop_use(row) is None  # no app detail: trust Microsoft's last activity date
        active["exchange"] = True
    return [name for key, name in SERVICES if active.get(key)]


# -- Right-sizing -----------------------------------------------------------------------------


@dataclass
class Suggestion:
    current: str  # SKU part number the person holds
    target: str | None  # cheaper part number; "" to remove the licence; None when there's no single plan
    why: str
    caution: str = ""
    keep_mailbox: bool = False  # removing it would delete a mailbox that still receives mail

    @property
    def action(self) -> str:
        if self.target == "" and self.keep_mailbox:
            return "Convert to a shared mailbox"
        if self.target == "":
            return "Remove the licence"
        if self.target is None:
            return "A plan without desktop apps"
        return SKU_NAMES.get(self.target, self.target)

    def saving(self, prices: dict[str, float]) -> float | None:
        """Monthly saving from the MSP's prices; None when either side isn't priced."""
        now = prices.get(self.current)
        if now is None or self.target is None:
            return None
        then = 0.0 if self.target == "" else prices.get(self.target)
        return None if then is None else round(max(now - then, 0), 2)


@dataclass
class Holder:
    """The paid licences one person holds, and where that came from."""

    parts: list[str] = field(default_factory=list)
    from_products: bool = False  # read from the usage report's product names, not the account


def paid_parts(row: dict, user: dict | None, sku_parts: dict[str, str]) -> Holder:
    """Paid SKU part numbers for a person: from their account when it matches, else the report's product names."""
    if user is not None:
        parts = [sku_parts.get(s) for s in user.get("skuIds") or []]
        return Holder([p for p in dict.fromkeys(parts) if p and p not in FREE_SKUS])
    parts = [part_for_product(p) for p in row.get("products") or []]
    return Holder([p for p in dict.fromkeys(parts) if p and p not in FREE_SKUS], from_products=True)


def given(user: dict | None, sku_id: str | None, read: datetime) -> int | None:
    """Days from a licence being given (its assignment last changed) to when Users was read, when Microsoft says."""
    for state in (user or {}).get("licenceStates") or []:
        if isinstance(state, dict) and state.get("skuId") == sku_id and (when := parse_ts(state.get("updated"))):
            return max((read - when).days, 0)
    return None


def long_held(parts: list[str], user: dict | None, sku_parts: dict[str, str], read: datetime) -> list[str]:
    """The licences somebody has had long enough for the reports to say whether they use them."""
    days = {sku_parts.get(sid): given(user, sid, read) for sid in (user or {}).get("skuIds") or []}
    return [p for p in parts if (ago := days.get(p)) is None or ago >= NEW_LICENCE_DAYS]


def unsaid(row: dict, held: list[str]) -> bool:
    """Whether Microsoft's reports leave out something about somebody that a cheaper licence would depend on."""
    nothing = used_nothing(row)
    if nothing is not False:
        return nothing is None or gets_email(row) is None
    return desktop_use(row) is None and any(base_plan(p) in WITHOUT_DESKTOP for p in held)


def _gb(n: float) -> str:
    return f"{n / 1024**3:.1f} GB"


def rightsize(
    row: dict, held: list[str], mailbox: dict | None = None, relies_on_security: bool = False
) -> list[Suggestion]:
    """Cheaper licences for one person, from what they used in the last ``ACTIVE_DAYS`` days.

    Rules, most savings first: nothing used at all; Copilot unused; only email;
    no desktop Office apps; Exchange Online Plan 2 on a small mailbox with no
    archive or hold. A licence gets at most one suggestion. Someone who
    ``relies_on_security`` (a device managed by Intune, or an admin role) isn't
    moved off a suite with Intune and Entra ID P1: their device would fall out of
    compliance and Conditional Access. A mailbox over Plan 1's size, with an
    archive or on hold isn't moved to a plan that can't keep it. Nothing is suggested
    from what Microsoft's reports don't say (``unsaid``).
    """
    held = list(dict.fromkeys(held))
    if not held:
        return []
    if used_nothing(row):
        why = f"No activity in email, Teams, OneDrive, SharePoint or the Office apps in the last {ACTIVE_DAYS} days"
        received = gets_email(row)
        if received is None:
            return []  # whether the mailbox still gets email isn't known, and removing the licence deletes it
        if received:
            # Removing the licence deletes the mailbox; a shared mailbox keeps it for free (up to 50 GB).
            return [
                Suggestion(
                    p,
                    "",
                    f"{why}, but the mailbox still received {plural(received, 'message')}. A shared "
                    "mailbox keeps it without a licence, up to 50 GB and with no archive or hold",
                    keep_mailbox=True,
                )
                for p in held
            ]
        return [Suggestion(p, "", why) for p in held]
    out: list[Suggestion] = []
    if COPILOT in held and row.get("copilotActive") is False:
        out.append(Suggestion(COPILOT, "", f"Hasn't used Copilot in the last {ACTIVE_DAYS} days"))
    big = bool(
        mailbox
        and (
            (mailbox.get("totalBytes") or 0) > PLAN1_MAX_BYTES
            or mailbox.get("archive")
            or mailbox.get("litigationHold")
        )
    )
    for part in held:
        base = base_plan(part)
        if base in SECURITY_SUITES and relies_on_security:
            continue
        if base in MAIL_SUITES and email_only(row):
            if big and base == "O365_BUSINESS_ESSENTIALS":
                continue  # Exchange Online Plan 2, the plan that could keep it, costs more than Business Basic
            target = EXCHANGE_P2 if big else EXCHANGE_P1
            caution = (
                "It also includes Intune, Entra ID P1 and Defender, which an Exchange Online plan doesn't. "
                "Check the account doesn't rely on them."
                if base in SECURITY_SUITES
                else ""
            )
            out.append(Suggestion(part, target, f"Only used email in the last {ACTIVE_DAYS} days", caution))
        elif base in WITHOUT_DESKTOP and desktop_use(row) is False:
            target = WITHOUT_DESKTOP[base]
            if big and target in SMALL_MAILBOX:
                continue  # its 50 GB mailbox has no room for this one, or no hold or archive
            if target:
                target = same_edition(part, target)
            caution = (
                "No plan matches it without desktop apps; compare the web-only plans with the security "
                "features they need."
                if target is None
                else ""
            )
            out.append(
                Suggestion(
                    part,
                    target,
                    f"Hasn't used the desktop Office apps (Windows or Mac) in the last {ACTIVE_DAYS} days",
                    caution,
                )
            )
    if EXCHANGE_P2 in held and mailbox and not big:
        out.append(
            Suggestion(
                EXCHANGE_P2,
                EXCHANGE_P1,
                f"Mailbox is {_gb(mailbox.get('totalBytes') or 0)}, under Plan 1's 50 GB, with no archive or hold",
            )
        )
    return out


# -- Copilot ----------------------------------------------------------------------------------

# Microsoft 365 Copilot in each app: (key, label, the field prefix in Microsoft's per-person Copilot report, the
# prefix in its daily counts), in the order pages show them.
COPILOT_APPS = (
    ("chat", "Copilot Chat", "copilotChat", "copilotChat"),
    ("teams", "Teams", "microsoftTeamsCopilot", "microsoftTeams"),
    ("outlook", "Outlook", "outlookCopilot", "outlook"),
    ("word", "Word", "wordCopilot", "word"),
    ("excel", "Excel", "excelCopilot", "excel"),
    ("powerPoint", "PowerPoint", "powerPointCopilot", "powerPoint"),
    ("oneNote", "OneNote", "oneNoteCopilot", "oneNote"),
    ("loop", "Loop", "loopCopilot", "loop"),
)
# Every Microsoft 365 Copilot licence carries this service plan, whatever it's called (the add-on, Copilot Business,
# E7, a suite bundled with Copilot), so it tells a Copilot licence where part numbers keep changing.
COPILOT_PLAN = "M365_COPILOT_APPS"
COPILOT_WEEK = 7  # the days each person's Copilot actions are counted over, up to the report's refresh date


def plan_names(sku: dict) -> list[str]:
    """A licence's service plans, by name."""
    plans = sku.get("servicePlans") if isinstance(sku.get("servicePlans"), list) else []
    return [p.get("servicePlanName") or "" for p in plans if isinstance(p, dict)]


def copilot_skus(skus: list[dict] | None) -> dict[str, dict]:
    """The tenant's licences that include Microsoft 365 Copilot, by SKU ID."""
    return {
        s["skuId"]: s
        for s in skus or []
        if isinstance(s, dict) and isinstance(s.get("skuId"), str) and COPILOT_PLAN in plan_names(s)
    }


def copilot_addon(sku: dict) -> bool:
    """Copilot bought on its own, rather than as part of a suite with a mailbox (E7, a bundle): only an add-on's
    price is what an unused Copilot licence costs."""
    return not any(p.startswith("EXCHANGE_S_") for p in plan_names(sku))
