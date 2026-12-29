"""Settings: every settings page, the subjects they're grouped in, and the front page that opens from the menu.

``SETTINGS`` lists the pages: what each is called, the question it answers and who a change there affects.
``SUBJECTS`` groups them by what somebody came to do. The front page lists the subjects with how each is set now
(``settings_now.py``); ``_settings_frame.html`` draws them down the side of a settings page, and the pages of the open
subject above it. ``OPTIONS`` names what is inside a page, for the front page's box. The jump box (``jump.py``) finds
the same pages by the same words. A page is only named to someone who may open it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace

from flask import Blueprint, g, render_template, request, url_for

from .. import autotask, connectwise, home, standards, tenant_groups, ticketing
from ..desks import DESKS
from . import settings_now
from .access import can, can_open, current, manages_groups, needs
from .home import open_to
from .one_company import one_company
from .standard_answers import manages_answers

bp = Blueprint("settings", __name__)

YOU, CLIENTS, EMAIL, TEAM, SYSTEM = "You", "Clients", "Reports and email", "Team", "System"

# Who a change affects: (as a page says it above its form, its icon).
WHO = {
    "you": ("Applies to you only.", "person"),
    "default": ("Team default for every client.", "tenants"),
    "clients": ("Applies to every client.", "tenants"),
    "chosen": ("Applies to the clients you choose.", "tenants"),
    "one": ("Each row is one client.", "tenants"),
    "team": ("Applies to everyone on your team.", "users"),
    "server": ("Applies to this Office Sentry server.", "settings"),
}
# The same where the only tenant is their own company.
ONE = frozenset({"default", "clients", "chosen", "one"})
FOR_ONE = "Applies to your company."


@dataclass(frozen=True)
class Setting:
    """One settings page: its endpoint and name, the question it answers, who a change there affects (a key of
    ``WHO``) with what that means here, and the words people might type for it."""

    area: str
    endpoint: str
    title: str
    question: str
    who: str
    effect: str = ""
    keywords: str = ""
    also: tuple[str, ...] = ()  # pages under it, which keep it marked as open
    anchor: str = ""
    query: str = ""
    shown: Callable[[], bool] | None = None  # beyond what the route itself needs
    # Left out for one company's own use (``setup_guide.py``), unless it's open or something is set there (``in_use``):
    # what still lets somebody in or sends something out can always be found.
    for_clients: bool = False
    in_use: Callable[[], bool] | None = None
    ours: tuple[str, str] | None = None  # its name and question for one company

    def opens(self) -> bool:
        if not can_open(self.endpoint) or not (self.shown is None or self.shown()):
            return False
        if self.for_clients and one_company() and request.endpoint not in (self.endpoint, *self.also):
            return self.in_use is not None and self.in_use()
        return True

    @property
    def now(self) -> settings_now.Now:
        return settings_now.of(self.endpoint)

    @property
    def href(self) -> str:
        return url_for(self.endpoint, _anchor=self.anchor or None) + self.query

    @property
    def scope(self) -> tuple[str, str, str]:
        """What the page says above its form: who, what that means here, and an icon."""
        who, icon = WHO[self.who]
        return (FOR_ONE, "", icon) if self.who in ONE and one_company() else (who, self.effect, icon)


def _any_client_sign_in() -> bool:
    return g.db.execute("SELECT 1 FROM users WHERE role = 'client' LIMIT 1").fetchone() is not None


def _any_group() -> bool:
    return bool(tenant_groups.all_groups(g.db))


def _connected(desk: ticketing.Desk) -> Callable[[], bool]:
    return lambda: desk.credentials_saved(desk.settings(g.db))


SETTINGS: tuple[Setting, ...] = (
    Setting(
        CLIENTS,
        "tenant_admin.clients",
        "Client settings",
        "Which clients need something from me?",
        "one",
        keywords="connection health onboarding paused add new client",
        ours=("Connection", "Is our Microsoft 365 connected?"),
    ),
    Setting(
        CLIENTS,
        "onboarding.index",
        "Onboarding",
        "How far has each new client got?",
        "one",
        keywords="consent pack tracker import csv approval",
        also=("onboarding.import_tenants", "onboarding.send", "onboarding.approve", "onboarding.partner_customers"),
        for_clients=True,
    ),
    Setting(
        CLIENTS,
        "groups.index",
        "Client groups",
        "Which clients belong together?",
        "team",
        "A group can also decide which clients a person sees, what they see in the portal and which settings they get.",
        keywords="tier region category",
        also=("groups.edit", "group_settings.page"),
        shown=manages_groups,
        for_clients=True,
        in_use=_any_group,
    ),
    Setting(
        CLIENTS,
        "standards.index",
        "Our standards",
        "What do we promise each group of clients?",
        "team",
        "A standard decides which checks a client is held to. It changes no finding and no grade.",
        keywords="baseline service level tier promise checks minimum sla",
        also=("standards.new", "standards.edit"),
        shown=manages_groups,
        for_clients=True,
        in_use=lambda: standards.any_kept(g.db),
    ),
    Setting(
        CLIENTS,
        "own_checks.index",
        "Our own checks",
        "Which rules of our own do clients have to pass?",
        "team",
        "Made from a report's filter. They change no grade.",
        keywords="custom check rule policy write make filter finding alert",
        also=("own_checks.new", "own_checks.edit", "own_checks.one"),
        shown=manages_groups,
        ours=("Our own checks", "Which rules of our own do we have to pass?"),
    ),
    Setting(
        CLIENTS,
        "client_portal.settings",
        "Client portal",
        "What can a client's own people see?",
        "default",
        "Groups and clients with a choice of their own keep it.",
        keywords="client pages reports replies",
        for_clients=True,
        in_use=_any_client_sign_in,
    ),
    Setting(
        CLIENTS,
        "share.settings",
        "Auditor links",
        "Who outside has a link to a client's evidence?",
        "clients",
        keywords="share evidence pack insurer link expiry revoke",
        ours=("Auditor links", "Who outside has a link to our evidence?"),
    ),
    Setting(
        CLIENTS,
        "admin.connections",
        "App connection",
        "How does Office Sentry read Microsoft 365?",
        "clients",
        "Every client on a connection is read with its certificate.",
        keywords="certificate consent entra app registration permissions",
    ),
    Setting(
        CLIENTS,
        "data_collection.settings",
        "Data collection",
        "How often is each client read?",
        "default",
        "A client or group with a choice of its own keeps it.",
        keywords="nightly daytime real time live refresh every 15 minutes schedule requests throttling",
        ours=("Data collection", "How often is our Microsoft 365 read?"),
    ),
    Setting(
        CLIENTS,
        "extra_data.settings",
        "What's collected",
        "What do we read for each client, and who has it off?",
        "clients",
        "Everything is on unless you switch it off for a client.",
        keywords="audit log unified feed activity defender for endpoint software weaknesses vulnerabilities mde "
        "extra data detail told notice privacy kept intune log apps files alerts add-on",
        also=("audit_addon.settings", "defender_app.settings"),
        ours=("What's collected", "What do we read, and is any of it off?"),
    ),
    Setting(
        CLIENTS,
        "domain_lookups.settings",
        "Domain lookups",
        "When do clients' domain names run out?",
        "clients",
        "Off until you turn it on. A client can be left out.",
        keywords="domain names renewal expiry registrar registry rdap whois nameservers",
        ours=("Domain lookups", "When do our domain names run out?"),
    ),
    Setting(
        EMAIL,
        "branding.settings",
        "Branding",
        "Whose name and logo is on the reports?",
        "clients",
        "It's on every report, PDF and email your clients get, and on the sign-in page.",
        keywords="logo colours msp name report footer support contact favicon dates time zone currency numbers",
    ),
    Setting(
        EMAIL,
        "stationery.settings",
        "Report covers and wording",
        "What do reports look like, and what small print do they carry?",
        "clients",
        "A client can have a letter, logo and wording of its own.",
        keywords="cover letter signature signed legal disclaimer confidentiality liability terms notice company number "
        "registered address vat paper size a4 us letter pdf headings stationery letterhead",
        also=("stationery.sample",),
    ),
    Setting(
        EMAIL,
        "reports.prices",
        "Licence prices",
        "What does a licence cost?",
        "clients",
        "Savings and renewal costs are worked out from these.",
        keywords="cost money currency sku margin",
        also=("reports.import_prices",),
    ),
    Setting(
        CLIENTS,
        "seats.settings",
        "What counts as a seat",
        "Who do we charge for?",
        "default",
        "A client or group with rules of its own keeps them.",
        keywords="seats to bill count people computers guests shared mailboxes service accounts stale billing",
        for_clients=True,
    ),
    Setting(
        EMAIL,
        "standard_answers.index",
        "Standard answers",
        "What do we say about our own service on every form?",
        "chosen",
        "Each answer goes only on the forms of the ones you tick for it.",
        keywords="insurance supplier questionnaire evidence form backups edr antivirus remote access reuse template",
        also=("standard_answers.edit",),
        shown=lambda: can("settings.manage") and manages_answers(),  # others reach it from a client's form
    ),
    Setting(
        EMAIL,
        "views.defaults_page",
        "Report defaults",
        "Which columns does a report open with?",
        "team",
        "Anyone can still change a report for themselves and save their own view.",
        keywords="team default saved view columns filters",
    ),
    Setting(
        EMAIL,
        "email.settings",
        "Email delivery",
        "Which mailbox do our emails come from?",
        "clients",
        "Every scheduled report, digest and emailed alert is sent this way.",
        keywords="smtp mail send graph sender from",
    ),
    Setting(
        EMAIL,
        "alerts.settings",
        "Alerts",
        "What should we be told about straight away?",
        "default",
        "A client or group with choices of its own keeps them.",
        keywords="teams slack webhook notifications",
    ),
    Setting(
        EMAIL,
        "ticketing.index",
        "Ticketing",
        "Which findings become tickets?",
        "default",
        "A client or group with choices of its own keeps them.",
        keywords="tickets psa autotask connectwise halopsa choose system",
    ),
    Setting(
        EMAIL,
        "autotask.settings",
        "Autotask PSA",
        "Which findings become tickets?",
        "default",
        "A client or group with choices of its own keeps them.",
        keywords="tickets ticketing psa datto kaseya companies",
        for_clients=True,
        in_use=_connected(autotask.DESK),
    ),
    Setting(
        EMAIL,
        "connectwise.settings",
        "ConnectWise PSA",
        "Which findings become tickets?",
        "default",
        "A client or group with choices of its own keeps them.",
        keywords="tickets ticketing psa manage connectwise companies",
        for_clients=True,
        in_use=_connected(connectwise.DESK),
    ),
    Setting(
        EMAIL,
        "halopsa.settings",
        "HaloPSA",
        "Which findings become tickets?",
        "default",
        "A client or group with choices of its own keeps them.",
        keywords="tickets ticketing psa halo haloitsm clients",
    ),
    Setting(
        EMAIL,
        "documentation.settings",
        "Hudu and IT Glue",
        "Which clients do we keep documentation for?",
        "clients",
        "Nothing is sent until a client is matched and switched on.",
        keywords="documentation hudu it glue itglue kaseya assets companies organisations records",
        ours=("Hudu and IT Glue", "Do we keep our documentation up to date?"),
    ),
    Setting(
        TEAM,
        "admin.users",
        "Users",
        "Who can sign in, and to what?",
        "team",
        keywords="people access roles accounts staff team sign-in",
        also=("admin.edit_user",),
    ),
    Setting(
        TEAM,
        "roles.index",
        "Roles",
        "What is each kind of person allowed to do?",
        "team",
        "A change reaches everyone with that role at once.",
        keywords="permissions capabilities access",
        also=("roles.edit",),
    ),
    Setting(
        TEAM,
        "api_pages.settings",
        "API",
        "Which other tools may read our data?",
        "team",
        keywords="read only personal access tokens",
    ),
    Setting(
        TEAM,
        "assistant_pages.settings",
        "AI assistants",
        "May AI assistants read our reports?",
        "team",
        keywords="claude copilot mcp connections team connection",
        also=("assistant_pages.new_team", "assistant_pages.edit_team"),
    ),
    Setting(
        TEAM,
        "sso.settings_page",
        "Microsoft sign-in",
        "Can people sign in with Microsoft?",
        "team",
        "Clients' people have a switch of their own on the same page.",
        keywords="sso entra staff single sign-on",
    ),
    Setting(
        TEAM,
        "activity.index",
        "Activity log",
        "Who did what in Office Sentry?",
        "team",
        keywords="audit who did what history",
    ),
    Setting(
        SYSTEM,
        "setup_guide.index",
        "Setup guide",
        "How do we use Office Sentry, and what's left to set up?",
        "team",
        "It decides which pages the menu and Settings offer. Nothing is deleted.",
        keywords="first time walkthrough tour wizard get started msp internal single tenant company partner gdap",
    ),
    Setting(
        SYSTEM,
        "system.status",
        "System status",
        "Is Office Sentry running as it should?",
        "server",
        keywords="health worker database disk",
    ),
    Setting(
        SYSTEM,
        "real_clients.index",
        "Ready for real clients",
        "Would we lose anything if this server went?",
        "server",
        keywords="checklist safe setup ready keys saved encryption second admin monitor go live production",
        ours=("Ready to rely on", "Would we lose anything if this server went?"),
    ),
    Setting(
        SYSTEM,
        "reach.index",
        "Who can reach it",
        "Can we keep it off the internet, and what would stop?",
        "server",
        keywords="private vpn tailscale firewall internet exposure public closed network",
    ),
    Setting(
        SYSTEM,
        "backups.index",
        "Backups",
        "Could we get everything back?",
        "server",
        "Each copy holds every client's data, and restoring one puts them all back together.",
        keywords="backup restore copies schedule",
        also=(
            "backups.cloud",
            "backups.save_cloud",
            "backups.recovery_key",
            "backups.save_recovery_key",
            "restore.choose",
            "restore.restoring_now",
            "restore.restored",
        ),
    ),
    Setting(
        SYSTEM,
        "retention.settings",
        "Data retention",
        "How long is history kept?",
        "default",
        "A client or group with periods of its own keeps them.",
        keywords="prune keep days history delete",
    ),
    Setting(
        SYSTEM,
        "trouble.index",
        "Something's wrong",
        "Has somebody got in who shouldn't have?",
        "server",
        "A lockdown reaches your whole team and every client. Below it, one account is dealt with alone.",
        keywords="security hacked compromised breach lock down lockdown recovery",
        also=("trouble.account",),
    ),
    Setting(
        SYSTEM,
        "own_app.index",
        "Our app",
        "Has anyone else signed in as our Microsoft app?",
        "clients",
        keywords="misuse secret certificate copied sign-ins address microsoft app",
        also=("own_app.sign",),
    ),
    Setting(
        SYSTEM,
        "key_checklist.index",
        "Replace every key",
        "When were our keys and passwords last replaced?",
        "server",
        keywords="rotate keys certificates secrets checklist leaked",
    ),
    Setting(
        SYSTEM,
        "updates.index",
        "Updates",
        "Is there a newer version?",
        "server",
        keywords="upgrade release version new",
    ),
    Setting(
        SYSTEM,
        "support.index",
        "Support",
        "Where do I get help?",
        "server",
        keywords="package diagnostics zip bug help",
    ),
)


@dataclass(frozen=True)
class Subject:
    """What somebody came to do, and the settings pages for it. It opens on the first this person may open."""

    area: str
    title: str  # empty: called what its one page is
    question: str
    endpoints: tuple[str, ...]
    parts: tuple[Setting, ...] = ()  # of those, the ones this person may open

    @property
    def href(self) -> str:
        return self.parts[0].href

    @property
    def now(self) -> settings_now.Now:
        """How it's set: whichever page needs somebody, or else its first."""
        said = [p.now for p in self.parts]
        return next((n for n in said if n.needs), said[0])

    @property
    def others(self) -> list[Setting]:
        """What to name under it: every page but the one it's called after."""
        return [p for p in self.parts if p.title != self.title] if len(self.parts) > 1 else []

    def has(self, endpoint: str) -> bool:
        return any(endpoint == p.endpoint or endpoint in p.also for p in self.parts)


_DESKS = {d.endpoint: d for d in DESKS}

# Settings' own order: what an MSP sets for its clients, what goes out, who gets in, and the server itself.
SUBJECTS: tuple[Subject, ...] = (
    Subject(
        CLIENTS,
        "Clients and onboarding",
        "Which clients need something from me?",
        ("tenant_admin.clients", "onboarding.index"),
    ),
    Subject(CLIENTS, "", "", ("groups.index",)),
    Subject(
        CLIENTS,
        "Standards and checks",
        "What do we hold clients to?",
        ("standards.index", "own_checks.index"),
    ),
    Subject(
        CLIENTS,
        "Client portal",
        "What can people outside our team see?",
        ("client_portal.settings", "share.settings"),
    ),
    Subject(
        CLIENTS,
        "Reading Microsoft 365",
        "How are clients read, how often, and what is read?",
        ("admin.connections", "data_collection.settings", "extra_data.settings", "domain_lookups.settings"),
    ),
    Subject(
        EMAIL,
        "Branding and reports",
        "What do reports look like, and what do they say?",
        ("branding.settings", "stationery.settings", "views.defaults_page"),
    ),
    Subject(
        EMAIL,
        "Prices and seats",
        "What does a licence cost, and who do we charge for?",
        ("reports.prices", "seats.settings"),
    ),
    Subject(EMAIL, "", "", ("standard_answers.index",)),
    Subject(EMAIL, "", "", ("email.settings",)),
    Subject(EMAIL, "", "", ("alerts.settings",)),
    Subject(EMAIL, "Ticketing", "Which findings become tickets?", ("ticketing.index", *_DESKS)),
    Subject(EMAIL, "", "", ("documentation.settings",)),
    Subject(
        TEAM,
        "Users and sign-in",
        "Who can sign in, how, and to what?",
        ("admin.users", "roles.index", "sso.settings_page"),
    ),
    Subject(
        TEAM,
        "API and AI assistants",
        "Which other tools may read our data?",
        ("api_pages.settings", "assistant_pages.settings"),
    ),
    Subject(TEAM, "", "", ("activity.index",)),
    Subject(SYSTEM, "", "", ("setup_guide.index",)),
    Subject(
        SYSTEM,
        "System status",
        "Is Office Sentry running as it should, and safe to rely on?",
        ("system.status", "real_clients.index", "reach.index"),
    ),
    Subject(SYSTEM, "", "", ("backups.index",)),
    Subject(SYSTEM, "", "", ("retention.settings",)),
    Subject(
        SYSTEM,
        "Updates and support",
        "Is there a newer version, and where do I get help?",
        ("updates.index", "support.index"),
    ),
    Subject(
        SYSTEM,
        "Something's wrong",
        "Has somebody got in who shouldn't have?",
        ("trouble.index", "own_app.index", "key_checklist.index"),
    ),
)


@dataclass(frozen=True)
class Option:
    """Something inside a page, for whoever types what they want done instead of what the page is called."""

    label: str
    endpoint: str
    anchor: str = ""
    words: str = ""
    for_clients: bool = False  # left out for one company's own use

    def opens(self) -> bool:
        if self.for_clients and one_company():
            return False
        page = _PAGES.get(self.endpoint)
        return page.opens() if page else can_open(self.endpoint)


_PAGES = {s.endpoint: s for s in SETTINGS}

OPTIONS: tuple[Option, ...] = (
    # Clients
    Option("Add a client", "tenants.new_tenant", "", "new customer tenant connect"),
    Option("Stop or change a client's emails", "email.overview", "", "one client pause schedule recipients off"),
    Option("Replace the certificate", "admin.connections", "", "renew expired expiring app entra"),
    Option("Permissions the app asks for", "admin.connections", "permissions", "consent graph read approve"),
    Option("Read clients through the day", "data_collection.settings", "", "often daytime live 15 minutes nightly"),
    Option("Switch the audit log on or off", "audit_addon.settings", "switch", "add-on activity feed files"),
    Option("Defender for Endpoint", "defender_app.settings", "", "software weaknesses vulnerabilities mde app"),
    Option("What clients see in the portal", "client_portal.settings", "portal-form", "hide show page report", True),
    # Reports and email
    Option("Company name", "branding.settings", "brand-form", "msp rename"),
    Option("Logo", "branding.settings", "brand-logo", "picture image upload"),
    Option("Accent colour", "branding.settings", "brand-form", "color theme brand"),
    Option("Who clients should contact", "branding.settings", "contact", "phone email help name"),
    Option("Report footer", "branding.settings", "footer", "note bottom page"),
    Option("Time zone and date style", "branding.settings", "dates", "clock format us uk hours"),
    Option("Currency sign and number style", "branding.settings", "numbers", "pound dollar euro money decimal comma"),
    Option("Cover letter and signature", "stationery.settings", "letter", "signed intro"),
    Option("Legal wording", "stationery.settings", "wording", "disclaimer confidential liability terms small print"),
    Option("Company number and registered address", "stationery.settings", "company", "vat tax office registered"),
    Option("Paper size", "stationery.settings", "", "a4 us letter pdf"),
    Option("Your margin on licences", "reports.prices", "", "markup percent profit discount"),
    Option("Laptop price and age", "reports.prices", "laptops", "replace old computer hardware refresh"),
    Option("Send a test email", "email.settings", "test", "try check delivery"),
    Option("Mail server", "email.settings", "", "smtp send from address microsoft graph"),
    Option("How emails are signed", "email.settings", "signed", "signature sign off company name"),
    Option("Teams or Slack webhook", "alerts.settings", "webhook", "channel post url notification"),
    Option(
        "What gets an alert",
        "alerts.settings",
        "what",
        "findings changes severity noisy too many fewer turn off stop emails",
    ),
    Option("Signs of a break-in", "alerts.settings", "security", "hacked brute force security administrators"),
    Option("Large downloads", "alerts.settings", "downloads", "limit password again export stop hour"),
    Option("Send a test alert", "alerts.settings", "test", "try check webhook"),
    Option("Match clients to Hudu or IT Glue", "documentation.settings", "clients", "companies organisations", True),
    # Team
    Option("Add somebody to your team", "admin.users", "add", "colleague user new person staff invite account"),
    Option("Who has a sign-in", "admin.users", "", "users team staff people access"),
    Option(
        "Remove or reset somebody's sign-in",
        "admin.users",
        "",
        "leaver left password forgot disable delete user mfa lost new phone two-step",
    ),
    Option("Two-step sign-in", "admin.users", "two-step", "mfa authenticator code everyone require"),
    Option("Let clients' people sign in with Microsoft", "sso.settings_page", "clients", "sso entra", True),
    # System
    Option("Keep history longer or shorter", "retention.settings", "k-state_months", "how long days months delete"),
    Option("How long snapshots are kept", "retention.settings", "k-keep_daily", "daily keep history delete"),
    Option("How long activity is kept", "retention.settings", "activity-log", "log keep history delete"),
    Option("When backups are made", "backups.index", "schedule", "time nightly often copies keep"),
    Option("Keep backups in cloud storage", "backups.cloud", "", "offsite azure blob s3 copy"),
    Option("Recovery key", "backups.index", "", "restore encryption lost password backup"),
    Option("Monitoring address", "system.status", "monitoring", "uptime token probe health check"),
    Option("Which releases to follow", "updates.index", "follow", "beta early stable upgrade"),
    Option("Make a support package", "support.index", "package", "zip logs diagnostics send"),
    Option("Lock everything down", "trouble.index", "lockdown", "emergency stop hacked breach close"),
    Option("Recovery sheet", "trouble.index", "sheet", "print emergency paper"),
    # You
    Option("Change your password", "auth.account", "password", "sign-in"),
    Option("Where your own security alerts go", "auth.account", "security-alerts", "email address new sign-in"),
)


def _picks_home() -> bool:
    return len(open_to(g.user)) > 1 and not g.get("public_demo")  # the demo's My account has only Appearance


# A person's own choices are on My account. The directory names them too, because people look here first.
MINE: tuple[Setting, ...] = (
    Setting(
        YOU,
        "auth.account",
        "My account",
        "How do I sign in, and where am I signed in?",
        "you",
        keywords="password two-step mfa sessions recovery codes microsoft",
    ),
    Setting(
        YOU,
        "auth.account",
        "Appearance",
        "Light or dark, which colour, which layout?",
        "you",
        keywords="theme dark light compact modern colour color",
        anchor="appearance",
    ),
    Setting(
        YOU,
        "auth.account",
        "Home page",
        "What opens when I sign in?",
        "you",
        keywords=" ".join(label.lower() for label, _ in home.HOMES.values()),
        anchor="home-page",
        shown=_picks_home,
    ),
)

# Not settings, but what people type a settings word for: found by the directory's box, not listed until then.
ELSEWHERE: tuple[Setting, ...] = (
    Setting(
        EMAIL,
        "email.overview",
        "To send",
        "Which reports were sent, and who gets the next ones?",
        "one",
        keywords="email reports planning history sent schedules digests recipients",
    ),
)


@dataclass(frozen=True)
class Area:
    """One group of subjects, with those this person may open something in."""

    name: str
    subjects: list[Subject]


def _part(s: Setting) -> Setting:
    return replace(s, title=s.ours[0], question=s.ours[1]) if s.ours and one_company() else s


def _parts(subject: Subject) -> tuple[Setting, ...]:
    """The pages of a subject this person may open. Ticketing has the systems that are connected (or open), then the
    page to choose another."""
    parts = [_part(_PAGES[e]) for e in subject.endpoints if _PAGES[e].opens()]
    if subject.endpoints[0] != "ticketing.index":
        return tuple(parts)
    shown = [
        p
        for p in parts[1:]
        if request.endpoint == p.endpoint or (d := _DESKS[p.endpoint]).credentials_saved(d.settings(g.db))
    ]
    return (*shown, replace(parts[0], title="Other systems", query="?other=1")) if shown else tuple(parts[:1])


def areas() -> list[Area]:
    """The subjects the signed-in person may open, in their groups. Empty for a client's people, and for staff who
    could open only the client list, which has its own place in the menu."""
    if "settings_areas" not in g:
        g.settings_areas = []
        a = current() if g.get("user") is not None else None
        found: dict[str, list[Subject]] = {}
        opened: set[str] = set()
        for subject in SUBJECTS if a is not None and a.is_staff else ():
            parts = _parts(subject)
            if not parts:
                continue
            opened.update(p.endpoint for p in parts)
            name = "Your Microsoft 365" if subject.area == CLIENTS and one_company() else subject.area
            # With one page to open, it's called what that page is.
            alone = len(parts) == 1
            title, question = (parts[0].title, parts[0].question) if alone else (subject.title, subject.question)
            found.setdefault(name, []).append(replace(subject, area=name, title=title, question=question, parts=parts))
        if len(opened - {"onboarding.index"}) > 1:
            g.settings_areas = [Area(name, subjects) for name, subjects in found.items()]
    return g.settings_areas


def subject_here() -> Subject | None:
    """The subject whose page is open."""
    return next((s for area in areas() for s in area.subjects if s.has(request.endpoint)), None)


def here() -> Setting | None:
    """The settings page that's open, or the one the open page belongs to."""
    subject = subject_here()
    return next((p for p in subject.parts if request.endpoint in (p.endpoint, *p.also)), None) if subject else None


# Small words, and the ones for changing something, say nothing about which setting is meant.
_NO_HELP = frozenset(
    "a an and at by can change choose do edit find for from get has have how i in is it make me my of on one our set "
    "setting settings show somebody someone the to turn up we what where who with you your".split()
)


def _asked(q: str) -> list[str]:
    """What's looked for: static/settings.js does the same. An "s" on the end is left off, so either finds either."""
    q = re.sub(r"\bsign(ing)? in\b", "sign-in", q.lower().replace("'s", "").replace("’s", ""))
    typed = re.findall(r"[\w-]+", q)
    words = [w for w in typed if w not in _NO_HELP] or typed
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words]


@dataclass(frozen=True)
class Found:
    """A line the box can find: ``name`` is what it's called, ``words`` everything it's found by."""

    name: str
    href: str
    where: str
    words: str
    now: settings_now.Now | None = None

    def rank(self, asked: list[str]) -> int | None:
        """0: every word is in its name. 1: in its other words. None: it isn't what was asked for."""
        if all(w in self.name.lower() for w in asked):
            return 0
        return 1 if all(w in self.words for w in asked) else None

    def some(self, asked: list[str]) -> int | None:
        """For when nothing holds every word: how few of them this misses, or None if it has none."""
        held = sum(w in self.words for w in asked)
        return 1 + len(asked) - held if held else None


def _everything() -> list[Found]:
    """Every option and page this person may open. An option comes first: it's nearer to what was asked for."""
    lines = []
    for o in OPTIONS:
        if o.opens():
            page = next((_part(s) for s in SETTINGS if o.endpoint in (s.endpoint, *s.also)), None)
            where = page.title if page else "Planning, To send" if o.endpoint == "email.overview" else ""
            lines.append(Found(o.label, url_for(o.endpoint, _anchor=o.anchor or None), where, o.words))
    # A ticketing system's own page is found by name here even before it's connected.
    pages = [(_part(s), s.endpoint) for s in (*SETTINGS, *MINE, *ELSEWHERE) if s.opens()]
    lines += [Found(p.title, p.href, p.question, p.keywords) for p, _ in pages]
    return [replace(x, words=f"{x.name} {x.where} {x.words}".lower()) for x in lines]


def _search(q: str) -> list[tuple[Found, bool]]:
    """Every line with whether ``q`` finds it, the best first."""
    asked = _asked(q)
    lines = _everything()
    ranked = [(x.rank(asked) if asked else None, x) for x in lines]
    if all(rank is None for rank, _ in ranked):
        ranked = [(x.some(asked), x) for x in lines]
    ranked.sort(key=lambda r: 99 if r[0] is None else r[0])
    return [(x, rank is not None) for rank, x in ranked]


@bp.get("/admin/settings")
@needs(kind="staff")
def index():
    """What needs somebody, then every subject with how it's set. The box finds a page or something in one as it's
    typed (static/settings.js); without scripts it does the same through ``q``."""
    q = request.args.get("q", "").strip()[:80]
    listed = areas() or _only_clients()
    attention = [(p, p.now) for area in listed for s in area.subjects for p in s.parts if p.now.needs]
    found = _search(q)
    return render_template(
        "settings.html",
        areas=listed,
        mine=[s for s in MINE if s.opens()],
        attention=attention,
        found=found,
        any_found=any(shown for _, shown in found),
        q=q,
    )


def _only_clients() -> list[Area]:
    """For staff who have no other settings, the page still names the client list."""
    pages = [_part(s) for s in SETTINGS if s.opens()]
    return [Area(CLIENTS, [Subject(CLIENTS, p.title, p.question, (p.endpoint,), (p,)) for p in pages])] if pages else []
