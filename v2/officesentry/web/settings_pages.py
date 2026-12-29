"""Settings: the list of every settings page, and the directory that opens from Settings in the menu.

``SETTINGS`` is the one list. The directory draws it whole with a plain question beside each page and who a change
there affects; base.html draws it down the side of every settings page; the jump box (``jump.py``) finds the same
pages by the same words. A page is only named to someone who may open it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from flask import Blueprint, g, render_template, request, url_for

from .. import autotask, connectwise, home, standards, tenant_groups, ticketing
from .access import can, can_open, current, manages_groups, needs
from .home import open_to
from .one_company import one_company
from .standard_answers import manages_answers

bp = Blueprint("settings", __name__)

YOU, CLIENTS, EMAIL, TEAM, SYSTEM = "You", "Clients", "Reports and email", "Team", "System"

# Who a change affects: (as the directory says it, as a page says it above its form, its icon).
WHO = {
    "you": ("Only you", "Applies to you only.", "person"),
    "default": ("Team default", "Team default for every client.", "tenants"),
    "clients": ("All clients", "Applies to every client.", "tenants"),
    "chosen": ("Clients you choose", "Applies to the clients you choose.", "tenants"),
    "one": ("One client at a time", "Each row is one client.", "tenants"),
    "team": ("Whole team", "Applies to everyone on your team.", "users"),
    "server": ("This server", "Applies to this Office Sentry server.", "settings"),
}


# The same where the only tenant is their own company.
ONE = {k: ("Your company", "Applies to your company.") for k in ("default", "clients", "chosen", "one")}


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
    under: str = ""  # listed in the directory, but not beside the pages: the endpoint of the page it's under
    anchor: str = ""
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

    def found_by(self, q: str) -> bool:
        """Whether every word typed is in its name, its question or its keywords."""
        return all(word in self.words for word in q.lower().split())

    @property
    def words(self) -> str:
        return " ".join((self.title, self.question, self.who_label, self.keywords)).lower()

    @property
    def href(self) -> str:
        return url_for(self.endpoint, _anchor=self.anchor or None)

    @property
    def scope(self) -> tuple[str, str, str]:
        """What the page says above its form: who, what that means here, and an icon."""
        if self.who in ONE and one_company():
            return ONE[self.who][1], "", WHO[self.who][2]
        return WHO[self.who][1], self.effect, WHO[self.who][2]

    @property
    def who_label(self) -> str:
        return (ONE if self.who in ONE and one_company() else WHO)[self.who][0]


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
        under="tenant_admin.clients",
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
        under="client_portal.settings",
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
        under="admin.users",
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
        under="system.status",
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
        under="trouble.index",
    ),
    Setting(
        SYSTEM,
        "key_checklist.index",
        "Replace every key",
        "When were our keys and passwords last replaced?",
        "server",
        keywords="rotate keys certificates secrets checklist leaked",
        under="trouble.index",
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
        "Email reports",
        "Which reports were sent, and who gets the next ones?",
        "one",
        keywords="history sent schedules digests recipients",
    ),
)


@dataclass(frozen=True)
class Area:
    """One group of settings, with the pages of it this person may open."""

    name: str
    pages: list[Setting]

    def found_by(self, q: str) -> bool:
        return any(s.found_by(q) for s in self.pages)


def _areas(settings: tuple[Setting, ...]) -> list[Area]:
    found: dict[str, list[Setting]] = {}
    for s in settings:
        if s.opens():
            if s.ours and one_company():
                s = replace(s, title=s.ours[0], question=s.ours[1])
            area = "Your Microsoft 365" if s.area == CLIENTS and one_company() else s.area
            found.setdefault(area, []).append(replace(s, area=area))
    return [Area(name, pages) for name, pages in found.items()]


def areas() -> list[Area]:
    """The settings pages the signed-in person may open, in their groups. Empty for a client's people, and for staff
    who could open only the client list, which has its own place in the menu."""
    if "settings_areas" not in g:
        a = current() if g.get("user") is not None else None
        found = _areas(SETTINGS) if a is not None and a.is_staff else []
        g.settings_areas = found if sum(len([s for s in f.pages if not s.under]) for f in found) > 1 else []
    return g.settings_areas


def here() -> Setting | None:
    """The settings page that's open, or the one the open page is under."""
    for area in areas():
        for s in area.pages:
            if request.endpoint == s.endpoint or request.endpoint in s.also:
                return s
    return None


@bp.get("/admin/settings")
@needs(kind="staff")
def index():
    """Every settings page in its group. The box narrows the list as someone types (static/settings.js); without
    scripts it does the same through ``q``."""
    q = request.args.get("q", "").strip()[:80]
    listed = _areas(MINE) + _areas(SETTINGS)
    elsewhere = Area("Not a setting, but close", [s for s in ELSEWHERE if s.opens()])
    any_found = any(a.found_by(q) for a in listed) or elsewhere.found_by(q)
    return render_template("settings.html", areas=listed, elsewhere=elsewhere, q=q, any_found=any_found)
