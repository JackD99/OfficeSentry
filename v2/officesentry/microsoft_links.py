"""Links from Office Sentry to the same thing in Microsoft's admin centres, in the right client: "Open in Microsoft".

A link and nothing more: it opens in the engineer's own browser, with their own sign-in and whatever access they have
to that client. Office Sentry sends Microsoft nothing. The address carries the client's tenant ID or Microsoft domain
and the thing's own ID, never a name or an email address: where there's something to search for, the page says so.

``ADDRESSES`` is every address, each with where it comes from. ``documented`` is True where Microsoft's own
documentation gives it, and False where it's only known to work: Microsoft can change those without saying so. Where
nobody gives an address for one thing, the link goes to the nearest page that has one, with what to search for. Beside
every link Microsoft doesn't document in full is another way there that it does (``Client.instead``). The
hosts are ``clouds.py``'s, one per Microsoft cloud, and ``HOSTS`` says where each comes from.

**An address always names the client.** Without it Microsoft opens whichever client the engineer used last, so where
one can't be named there's no link to that page.

On a page only staff get one (``web/microsoft.py``). The Detailed PDF has them too when staff make it
(``reports/paper_links.py``), so whoever does the work can open what each row names: such a PDF holds the client's
tenant ID or domain and the things' own IDs, which give nobody access by themselves. No spreadsheet, email or ticket's
text has one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote

from . import clouds, devices, store
from .coverage import POLICY_REPORTS  # noqa: F401  (web/microsoft.py)
from .domain_names import MICROSOFTS
from .onboarding import DOMAIN_RE, GUID_RE
from .usage_sites import usage_sites

LEARN = "https://learn.microsoft.com/"

# Which field of ``clouds.Cloud`` has a place's host, and what the link calls it.
ENTRA, INTUNE, EXCHANGE, SHAREPOINT, DEFENDER, AZURE = "entra", "intune", "exchange", "sharepoint", "defender", "azure"
NAMES = {
    ENTRA: "Microsoft Entra",
    INTUNE: "Microsoft Intune",
    EXCHANGE: "Exchange admin centre",
    SHAREPOINT: "SharePoint admin centre",
    DEFENDER: "Microsoft Defender",
    AZURE: "Azure",
}


@dataclass(frozen=True)
class Source:
    """Where an address comes from: Microsoft's documentation, or somebody else who uses it."""

    url: str
    documented: bool = True


# How each place is told which client to open.
_TENANT = Source(LEARN + "entra/id-governance/tenant-governance/how-to-delegated-administration")
_NATIONAL = Source(LEARN + "entra/identity-platform/authentication-national-cloud")
NAMING = {
    ENTRA: _TENANT,  # <host>/<tenant ID or domain>
    INTUNE: _TENANT,
    AZURE: Source(_TENANT.url, documented=False),
    EXCHANGE: Source("https://github.com/KelvinTegelaar/CIPP/pull/1059", documented=False),  # ?delegatedOrg=<domain>
    SHAREPOINT: Source(LEARN + "powershell/sharepoint/sharepoint-online/connect-sharepoint-online"),  # the host is it
    DEFENDER: Source(LEARN + "defender-endpoint/access-mssp-portal"),  # ?tid=<tenant ID>
}
# (place, cloud) -> where the host comes from. No entry, no host: Microsoft names none for that cloud.
_ENTRA_GOV = Source(LEARN + "azure/planetary-computer/us-government-cloud-support")
_INTUNE_GOV = Source(LEARN + "intune/fundamentals/endpoints-us-government")
_DEFENDER_GOV = Source(LEARN + "defender-endpoint/gov")
HOSTS = {
    (ENTRA, "commercial"): _TENANT,
    (ENTRA, "gcc_high"): _ENTRA_GOV,
    (ENTRA, "dod"): _ENTRA_GOV,
    (ENTRA, "china"): _NATIONAL,
    (AZURE, "commercial"): _NATIONAL,
    (AZURE, "gcc_high"): _NATIONAL,
    (AZURE, "dod"): _NATIONAL,
    (AZURE, "china"): _NATIONAL,
    (INTUNE, "commercial"): Source(LEARN + "intune/device-management/actions/"),
    (INTUNE, "gcc_high"): _INTUNE_GOV,
    (INTUNE, "dod"): _INTUNE_GOV,
    (INTUNE, "china"): Source(LEARN + "intune/fundamentals/endpoints-china"),
    (EXCHANGE, "commercial"): Source(LEARN + "exchange/sharing/sharing-policies/apply-a-sharing-policy"),
    (EXCHANGE, "gcc_high"): Source(LEARN + "exchange/whats-new"),
    (EXCHANGE, "dod"): Source("https://msportals.io/usgovt.html", documented=False),
    (SHAREPOINT, "commercial"): NAMING[SHAREPOINT],
    (DEFENDER, "commercial"): NAMING[DEFENDER],
    (DEFENDER, "gcc_high"): _DEFENDER_GOV,
    (DEFENDER, "dod"): _DEFENDER_GOV,
}


@dataclass(frozen=True)
class Address:
    """One page of an admin centre. ``path`` follows the client's own part of the address; ``{id}`` is the thing's."""

    place: str
    path: str
    source: Source

    @property
    def exact(self) -> bool:
        return "{id}" in self.path


_CA = "#view/Microsoft_AAD_ConditionalAccess/"
ADDRESSES = {
    "person": Address(
        ENTRA,
        "#view/Microsoft_AAD_UsersAndTenants/UserProfileMenuBlade/~/overview/userId/{id}",
        Source("https://github.com/maester365/maester", documented=False),
    ),
    "people": Address(
        ENTRA,
        "#view/Microsoft_AAD_UsersAndTenants/UserManagementMenuBlade/~/AllUsers/menuId/",
        Source(LEARN + "defender-office-365/detect-and-remediate-illicit-consent-grants"),
    ),
    "group": Address(
        ENTRA,
        "#view/Microsoft_AAD_IAM/GroupDetailsMenuBlade/~/Overview/groupId/{id}",
        Source("https://github.com/maester365/maester", documented=False),
    ),
    "groups": Address(
        ENTRA,
        "#view/Microsoft_AAD_IAM/GroupsManagementMenuBlade/~/AllGroups/menuId/AllGroups",
        Source(LEARN + "microsoft-365/admin/security-and-compliance/m365bp-devices-groups-categories"),
    ),
    "policy": Address(
        ENTRA,
        _CA + "PolicyBlade/policyId/{id}",
        Source("https://github.com/maester365/maester", documented=False),
    ),
    "policies": Address(
        ENTRA,
        _CA + "ConditionalAccessBlade/~/Policies",
        Source(LEARN + "microsoft-365/security/set-up-multi-factor-authentication"),
    ),
    "app": Address(
        ENTRA,
        "#view/Microsoft_AAD_IAM/ManagedAppMenuBlade/~/Overview/objectId/{id}/appId/{app}",
        Source("https://github.com/maester365/maester", documented=False),
    ),
    "apps": Address(
        ENTRA,
        "#view/Microsoft_AAD_IAM/StartboardApplicationsMenuBlade/~/AppAppsPreview",
        Source(LEARN + "microsoftteams/manage-consent-app-permissions"),
    ),
    "app_registrations": Address(
        ENTRA,
        "#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
        Source(LEARN + "exchange/permissions-exo/application-access-policies"),
    ),
    "entra": Address(ENTRA, "", _TENANT),
    "device": Address(
        INTUNE,
        "#view/Microsoft_Intune_Devices/DeviceSettingsMenuBlade/~/overview/mdmDeviceId/{id}",
        Source(LEARN + "answers/questions/1922149/", documented=False),  # an answer on Microsoft's forum
    ),
    "devices": Address(
        INTUNE,
        "#view/Microsoft_Intune_DeviceSettings/DevicesMenu/~/allDevices",
        Source(LEARN + "intune/device-management/actions/"),
    ),
    "intune": Address(INTUNE, "", _TENANT),
    "mailboxes": Address(
        EXCHANGE, "#/mailboxes", Source(LEARN + "exchange/sharing/sharing-policies/apply-a-sharing-policy")
    ),
    "mail_groups": Address(EXCHANGE, "#/groups", Source(LEARN + "entra/fundamentals/concept-learn-about-groups")),
    "exchange": Address(EXCHANGE, "", Source(LEARN + "exchange/exchange-admin-center")),
    "sharepoint": Address(SHAREPOINT, "", Source(LEARN + "sharepoint/manage-sites-in-new-admin-center")),
    "defender": Address(DEFENDER, "", NAMING[DEFENDER]),
    "azure": Address(AZURE, "", _NATIONAL),
}


def documented(address: str, cloud: str) -> bool:
    """Whether Microsoft documents the whole of an address: the page, the host and how the client is named. It says how
    to name one in the commercial cloud alone, and never together with a page inside Entra or Intune."""
    a = ADDRESSES[address]
    apart = a.place in (ENTRA, INTUNE) and bool(a.path)
    parts = (a.source, NAMING[a.place], HOSTS[a.place, cloud])
    return cloud == clouds.DEFAULT and not apart and all(s.documented for s in parts)


@dataclass(frozen=True)
class Near:
    """The page where a check's findings are put right, for one that isn't about something with a page of its own.
    ``search`` is whether what the finding names can be searched for there."""

    address: str
    search: bool = False


# Every check, by its key: where Microsoft has what it's about. None where no admin centre does.
CHECKS: dict[str, Near | None] = {
    "mfa_enforced": Near("policies"),
    "legacy_auth_blocked": Near("policies"),
    "device_code_blocked": Near("policies"),
    "ca_device_required": Near("policies"),
    "admins_ca_mfa": Near("policies"),
    "users_mfa_registered": Near("people", search=True),
    "phone_only_mfa": Near("people", search=True),
    "risky_sign_ins": Near("people", search=True),
    "risky_users": Near("people", search=True),
    "admin_mfa": Near("people", search=True),
    "admin_phishing_resistant": Near("people", search=True),
    "global_admin_count": Near("people"),
    "guest_admins": Near("people", search=True),
    "cloud_only_admins": Near("people", search=True),
    "stale_users": Near("people", search=True),
    "blocked_manager": Near("people", search=True),
    "licensed_disabled": Near("people", search=True),
    "pending_guests": Near("people", search=True),
    "domain_federation_changed": Near("entra", search=True),
    "admin_access_reviews": Near("entra"),
    "guest_access_reviews": Near("entra"),
    "service_principal_admins": Near("entra", search=True),
    "admin_routes": Near("entra", search=True),
    "risky_app_permissions": Near("entra", search=True),
    "app_credentials": Near("entra", search=True),
    "user_consent": Near("entra"),
    "tenant_creation": Near("entra"),
    "app_registration": Near("entra"),
    "guest_access_level": Near("entra"),
    "admin_consent_workflow": Near("entra"),
    "guest_invites": Near("entra"),
    "group_expiration": Near("entra"),
    "directory_sync_running": Near("entra"),
    "password_hash_sync": Near("entra"),
    "licence_assignment_errors": Near("entra", search=True),
    "ownerless_groups": Near("groups", search=True),
    "guest_owners": Near("groups", search=True),
    "device_compliance": Near("devices", search=True),
    "device_encryption": Near("devices", search=True),
    "supported_windows": Near("devices", search=True),
    "intune_enrolled": Near("devices"),
    "device_checkin": Near("devices", search=True),
    "antivirus_on": Near("devices", search=True),
    "bitlocker_keys": Near("devices", search=True),
    "laps_backups": Near("devices", search=True),
    "stale_devices": Near("entra", search=True),
    "intune_compliance_coverage": Near("intune"),
    "personal_enrolment": Near("intune"),
    "cloud_pcs_unused": Near("intune"),
    "external_forwarding": Near("mailboxes", search=True),
    "suspicious_inbox_rules": Near("mailboxes", search=True),
    "shared_mailbox_signin": Near("people", search=True),
    "mailbox_quota": Near("mailboxes", search=True),
    "smtp_auth": Near("exchange"),
    "mail_rule_spam_bypass": Near("exchange", search=True),
    "mail_rule_external_copy": Near("exchange", search=True),
    "auto_forward_policy": Near("defender"),
    "spam_allowed_domains": Near("defender"),
    "spoof_protection": Near("defender"),
    "malware_file_filter": Near("defender"),
    "dkim_enabled": Near("defender"),
    "phishing_training": Near("defender"),
    "defender_alerts": Near("defender"),
    "software_attacks": Near("defender", search=True),
    "software_supported": Near("defender", search=True),
    "sharepoint_sharing": Near("sharepoint"),
    "sharepoint_storage_space": Near("sharepoint"),
    "anyone_links": Near("sharepoint"),
    "outside_edit_access": Near("sharepoint"),
    "site_owners": Near("sharepoint", search=True),
    "site_guest_full_control": Near("sharepoint"),
    "onedrive_quota": Near("sharepoint"),
    "azure_server_backup": Near("azure", search=True),
    "azure_open_to_internet": Near("azure", search=True),
    # Set in PowerShell or in Purview, which has no address that names the client.
    "audit_log": None,
    "mailbox_auditing": None,
    "email_verified_join": None,
    "group_creation": None,
    "dlp_test_mode": None,
    # The Microsoft 365 admin centre: no address that names the client either.
    "unassigned_licences": None,
    "subscriptions_lapsing": None,
    # Kept with whoever hosts the domain's DNS, not with Microsoft.
    "mta_sts": None,
    "tls_rpt": None,
    "spf_record": None,
    "dmarc_policy": None,
}
# What a finding about the whole client is called, which nothing can be searched for by.
WHOLE_CLIENT = frozenset({"tenant", "organisation", "whole organisation"})
# Reports whose rows are something with no page of its own here: where Microsoft keeps what they list, and the column
# that names it, "" when nothing there can be searched for by it.
ROWS: dict[str, tuple[Near, str]] = {
    "apps": (Near("apps", search=True), "App"),
    "unused-apps": (Near("apps", search=True), "App"),
    "app-people": (Near("apps", search=True), "App"),
    "trusted-access": (Near("entra"), ""),
    "admin-units": (Near("entra", search=True), "Unit"),
    "routes-to-admin": (Near("entra"), ""),
    "groups": (Near("groups", search=True), "Name"),
    "distribution-lists": (Near("mail_groups", search=True), "List"),
    "mail-protection": (Near("exchange"), ""),
    "mail-flow": (Near("exchange"), ""),
    "email-threats": (Near("defender"), ""),
    "quarantine": (Near("defender"), ""),
    "security-alerts": (Near("defender"), ""),
    "software-weaknesses": (Near("defender"), ""),
    "phishing-training": (Near("defender"), ""),
    "secure-score": (Near("defender"), ""),
    "sharepoint-storage": (Near("sharepoint"), ""),
    "intune-policies": (Near("intune"), ""),
    "intune-admins": (Near("intune"), ""),
    "installed-apps": (Near("intune"), ""),
    "autopilot": (Near("intune"), ""),
}
# "LAPTOP-7 (ann@contoso.com)": how a device's finding says whose it is. Microsoft finds it by its own name.
WHOSE = re.compile(r" \([^()\s]+@[^()\s]+\)$")


# Where to go from an admin centre's own first page, for the pages Microsoft doesn't document a client's address of.
FROM_HOME = {
    "person": "Users",
    "people": "Users",
    "group": "Groups",
    "groups": "Groups",
    "policy": "Conditional Access",
    "policies": "Conditional Access",
    "app": "Enterprise apps",
    "apps": "Enterprise apps",
    "app_registrations": "App registrations",
    "device": "Devices",
    "devices": "Devices",
}
# Partner Center opens each client's admin centres from its Service management page.
PARTNER_CENTER = Source(LEARN + "partner-center/customers/add-admin-on-behalf-of-links")
PARTNER_LIST = Source(LEARN + "partner-center/customers/customers-overview")


@dataclass(frozen=True)
class Instead:
    """Another way to the same thing, for when a link opens the wrong page: a documented page, and what to do there."""

    text: str
    then: str
    href: str = ""  # "" where Microsoft gives that page no address in this cloud


@dataclass(frozen=True)
class Link:
    href: str
    label: str  # "Open in Microsoft Entra"
    hint: str = ""  # what to do on the page it opens, where that isn't the thing itself
    place: str = ""
    instead: Instead | None = None


def _guid(value) -> str:
    return value.lower() if isinstance(value, str) and GUID_RE.fullmatch(value) else ""


class Client:
    """One client's admin centres. ``snap`` is its ``TenantSnapshot``: nothing is read from it until it's needed."""

    def __init__(self, snap):
        self.snap = snap
        self.tenant = snap.tenant
        self.cloud = clouds.of(snap.tenant)

    def _organisation(self) -> dict:
        found = self.snap.objects("tenant_profile", "organization") or []
        return next((o for o in found if isinstance(o, dict)), {})

    @property
    def ref(self) -> str:
        """The client's tenant ID, or the domain it was added with."""
        ref = str(self.tenant["tenant_ref"] or "").strip().lower()
        return ref if GUID_RE.fullmatch(ref) or DOMAIN_RE.fullmatch(ref) else ""

    @property
    def tenant_id(self) -> str:
        return _guid(self.ref) or _guid(self._organisation().get("_id"))

    @property
    def microsoft_domain(self) -> str:
        """The client's first Microsoft domain ("contoso.onmicrosoft.com"), the only one Exchange takes."""
        listed = self._organisation().get("verifiedDomains")
        domains = [d for d in listed if isinstance(d, dict)] if isinstance(listed, list) else []
        ours = {
            name.lower(): bool(d.get("isInitial"))
            for d in domains
            if isinstance(name := d.get("name"), str)
            and name.lower().endswith(MICROSOFTS)
            and name.count(".") == 2  # contoso.mail.onmicrosoft.com is for moving mailboxes
            and DOMAIN_RE.fullmatch(name)
        }
        first = [name for name, initial in ours.items() if initial] or list(ours)
        if len(first) == 1:
            return first[0]
        return self.ref if not first and self.ref.endswith(MICROSOFTS) else ""

    def _sharepoint(self, url: str = "") -> str:
        """The client's SharePoint admin host, from the address of one of its sites."""
        if not self.cloud.sharepoint_admin:
            return ""
        known = [url] if url else [s.get("url") for s in usage_sites(self.snap) or [] if isinstance(s, dict)]
        for address in known:
            host = re.match(r"https://[^/?#]+", address.lower()) if isinstance(address, str) else None
            if host and self.cloud.is_sharepoint(host[0]):
                name = host[0].removeprefix("https://").split(".")[0].removesuffix("-my")
                return f"https://{name}-admin.{self.cloud.sharepoint_suffix}"
        return ""

    def _root(self, place: str, site: str) -> str:
        """The start of an address in this client, or "" where the cloud has none or the client can't be named."""
        cloud = self.cloud
        if place == SHAREPOINT:
            return f"{host}/" if (host := self._sharepoint(site)) else ""
        if place == EXCHANGE:
            domain = self.microsoft_domain if cloud.exchange_portal else ""
            return f"{cloud.exchange_portal}/?delegatedOrg={quote(domain, safe='')}" if domain else ""
        if place == DEFENDER:
            tid = self.tenant_id if cloud.defender_portal else ""
            return f"{cloud.defender_portal}/?tid={tid}" if tid else ""
        host = {ENTRA: cloud.admin_centre, INTUNE: cloud.intune_portal, AZURE: cloud.azure_portal}[place]
        return f"{host}/{quote(self.ref, safe='')}/" if host and self.ref else ""

    def link(self, address: str, thing: str = "", hint: str = "", site: str = "", app: str = "") -> Link | None:
        a = ADDRESSES[address]
        if "{app}" in a.path and not (app := _guid(app)):
            return None
        if a.exact and not (thing := _guid(thing)):
            return None
        root = self._root(a.place, site)
        if not root:
            return None
        href = root + a.path.replace("{id}", thing).replace("{app}", app)
        return Link(href, f"Open in {NAMES[a.place]}", hint, a.place, self.instead(address, root))

    def instead(self, address: str, root: str) -> Instead | None:
        """What to do when an address Microsoft doesn't document in full stops working. In Entra and Intune the client's
        first page is one step up; the others are opened from Partner Center, which names the client itself."""
        place = ADDRESSES[address].place
        if address in FROM_HOME:
            return Instead(f"Start at the client's {NAMES[place]} home page", f"then go to {FROM_HOME[address]}", root)
        if NAMING[place].documented:
            return None
        then = f"choose this client, then Service management, then {place.capitalize()}"
        return Instead("Open your customers in Partner Center", then, self.cloud.partner_center)

    def near(self, address: str, name: str = "", site: str = "") -> Link | None:
        """The page nearest to something, saying what to search for, or the client's Entra page saying which admin
        centre to go on to."""
        name = " ".join(str(name or "").split())
        search = f"search for “{name}”" if name else ""
        if address == "sharepoint" and search:
            search = f"choose Active sites and {search}"
        if found := self.link(address, hint=f"Then {search}" if search else "", site=site):
            return found
        place = ADDRESSES[address].place
        if place == ENTRA:
            return None
        said = f"Then go to {'the ' if 'centre' in NAMES[place] else ''}{NAMES[place]}"
        return self.link("entra", hint=said + (f" and {search}" if search else ""))

    # -- each kind of thing ------------------------------------------------------------------------------------

    def person(self, user_id: str, name: str = "") -> Link | None:
        return self.link("person", user_id) or self.near("people", name)

    def policy(self, policy_id: str, name: str = "") -> Link | None:
        return self.link("policy", policy_id) or self.near("policies", name)

    def mailbox(self, address: str) -> Link | None:
        return self.near("mailboxes", address)

    def site(self, name: str, url: str = "") -> Link | None:
        return self.near("sharepoint", name or url, site=url)

    def _one(self, collector: str, kind: str, object_id: str) -> dict:
        """One stored object, without reading the rest of its kind."""
        run = self.snap.runs.get(collector)
        if run is None:
            return {}
        if collector in self.snap.pictures:  # a read by day found it changed since the night
            found = next((o for o in self.snap.objects(collector, kind) or [] if o.get("_id") == object_id), None)
        else:
            found = store.find_object(self.snap.conn, run["id"], kind, object_id)
        return found if isinstance(found, dict) else {}

    def group(self, group_id: str, name: str = "") -> Link | None:
        """Distribution lists and mail-enabled security groups are Exchange's: Entra only shows them."""
        g = self._one("groups", "group", group_id)
        if g.get("kind") in ("distribution", "mail_security"):
            return self.near("mail_groups", g.get("mail") or g.get("displayName") or name)
        return self.link("group", group_id) or self.near("groups", name)

    def device(self, device_id: str) -> Link | None:
        """In Intune when it's enrolled there, or else in Entra ID, for which nobody gives a device's own address."""
        page = devices.pages(self.snap).by_id.get(str(device_id or "").lower())
        if page is None:
            return None
        managed, entra = (
            next((d for d in devices.objects(self.snap, kind) or [] if d.get("_id") == page), None)
            for kind in ("managed_device", "entra_device")
        )
        if managed:
            return self.link("device", page) or self.near("devices", managed.get("deviceName"))
        name = (entra or {}).get("displayName")
        return self.link(
            "entra", hint="Then go to Devices, All devices" + (f" and search for “{name}”" if name else "")
        )

    def app(self, app_id: str) -> Link | None:
        """An enterprise app by its application ID, which the reports show. Its page wants the client's own ID too."""
        found = [
            a["_id"]
            for a in self.snap.objects("app_consents", "service_principal") or []
            if isinstance(a, dict) and _guid(a.get("appId")) and _guid(a.get("appId")) == _guid(app_id)
        ]
        return self.link("app", found[0], app=app_id) if len(found) == 1 else None

    def policy_named(self, name: str) -> Link | None:
        """The Conditional Access policy with this name, when only one has it."""
        found = [
            p["_id"]
            for p in self.snap.objects("conditional_access", "ca_policy") or []
            if isinstance(p, dict) and p.get("displayName") == name
        ]
        return self.policy(found[0], name) if name and len(found) == 1 else None

    def finding(self, finding, category: str, person: str = "") -> list[Link]:
        """Where to go about a finding: whatever it's about, and for a person's mailbox, files or training the page
        that has those too. ``person`` is the ID of the account it's about (``finding_sheet.build``)."""
        near, subject, thing = CHECKS.get(finding["rule_key"]), finding["subject"], finding["object_id"]
        if category == "Devices":
            subject = WHOSE.sub("", subject)
        named = subject if near and near.search and subject.lower() not in WHOLE_CLIENT else ""
        beside = self.near(near.address, named) if near else None
        if person:
            first = self.person(person, subject)
            return _links([first, beside if beside and first and beside.place != first.place else None])
        if category == "Devices" and (device := self.device(thing)):
            return [device]
        if self._one("groups", "group", str(thing)):
            return _links([self.group(thing, subject)])
        return _links([beside])


def _links(found: Iterable[Link | None]) -> list[Link]:
    return [link for link in found if link]
