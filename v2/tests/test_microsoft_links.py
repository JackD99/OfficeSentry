"""The "Open in Microsoft" links (microsoft_links.py, web/microsoft.py): every address in every cloud, always in the
right client, and for staff alone."""

import re
from html import unescape
from urllib.parse import urlsplit

import pytest

from officesentry import clouds, microsoft_links, store
from officesentry.checks import RULES
from officesentry.microsoft_links import ADDRESSES, CHECKS, HOSTS, NAMES, NAMING, Client
from officesentry.reports import finding_sheet
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user

TID = "0a1b2c3d-1111-4222-8333-444455556666"
OTHER = "ffffffff-1111-4222-8333-444455556666"
ANN, SHARED, GROUP, LIST, POLICY, MANAGED, JOINED, LOOSE = (f"{n}0000000-0000-4000-8000-000000000000" for n in range(8))
ORG = {
    "verifiedDomains": [
        {"name": "contoso.com", "isDefault": True},
        {"name": "contoso.mail.onmicrosoft.com"},
        {"name": "contosonew.onmicrosoft.com"},
        {"name": "contoso.onmicrosoft.com", "isInitial": True},
    ]
}
SITE = "https://contoso.sharepoint.com/sites/marketing"


def _put(db, tenant_id, collector, **kinds):
    run = store.enqueue_run(db, tenant_id, collector, "manual")
    for kind, items in kinds.items():
        store.add_objects(db, run, kind, list(items.items()))
    store.finish_run(db, run, "succeeded")


@pytest.fixture
def contoso(db, two_tenants):
    """A client with one of everything, under IDs of the kind Microsoft gives."""
    alpha, _bravo = two_tenants
    db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (TID, alpha))
    _put(db, alpha, "tenant_profile", organization={TID: ORG})
    _put(
        db,
        alpha,
        "users",
        user={ANN: {"displayName": "Ann Patel", "userPrincipalName": "ann@contoso.com", "accountEnabled": True}},
    )
    _put(
        db,
        alpha,
        "groups",
        group={
            GROUP: {"displayName": "Project Phoenix", "kind": "microsoft365", "mail": "phoenix@contoso.com"},
            LIST: {"displayName": "All staff", "kind": "distribution", "mail": "all@contoso.com"},
        },
    )
    _put(
        db,
        alpha,
        "devices",
        intune_status={"status": {"available": True}},
        managed_device={MANAGED: {"deviceName": "LAPTOP-1", "azureADDeviceId": "d1", "operatingSystem": "Windows"}},
        entra_device={
            JOINED: {"displayName": "LAPTOP-1", "deviceId": "d1"},
            LOOSE: {"displayName": "OLD-PC", "deviceId": "d2"},
        },
    )
    _put(db, alpha, "conditional_access", ca_policy={POLICY: {"displayName": "Require MFA", "state": "enabled"}})
    _put(db, alpha, "sharepoint_usage", usage_status={"s": {"available": True}}, site={"s1": {"url": SITE}})
    db.commit()
    return alpha


def _client(db, tenant_id) -> Client:
    return Client(TenantSnapshot(db, store.get_tenant(db, tenant_id)))


def _finding(db, tenant_id, rule, subject, object_id):
    now = "2026-01-01T00:00:00Z"
    return db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, ?, ?, 'high', ?, 'What was found', ?, ?)",
        (tenant_id, rule, object_id, subject, now, now),
    ).lastrowid


def _links(page) -> dict[str, str]:
    """The links to Microsoft's admin centres on a page, by what they say."""
    link = r'<a class="[^"]*" href="(https://[^"]+)" target="_blank"[^>]*own Microsoft sign-in">(.*?)</a>'
    found = re.findall(link, page.get_data(as_text=True), re.S)
    words = [re.sub(r"<svg.*?</svg>|<span.*?</span>", "", text, flags=re.S).strip() for _, text in found]
    return dict(zip(words, (unescape(href) for href, _ in found), strict=True))


# -- the list ----------------------------------------------------------------------------------------------------


def test_every_address_says_where_it_comes_from():
    for key, a in ADDRESSES.items():
        assert a.place in NAMES and a.place in NAMING, key
        assert a.source.url.startswith("https://"), key
        assert a.path == "" or a.path.startswith("#"), key
    for source in [a.source for a in ADDRESSES.values()] + [*NAMING.values(), *HOSTS.values()]:
        if source.documented:
            assert source.url.startswith(microsoft_links.LEARN), source
    # What Microsoft doesn't document is said to be so.
    assert not any(microsoft_links.documented(key, "commercial") for key in ("person", "group", "policy", "device"))
    assert microsoft_links.documented("entra", "commercial") and microsoft_links.documented("sharepoint", "commercial")


def test_every_check_has_a_place_or_says_it_has_none():
    assert set(CHECKS) == {r.key for r in RULES}
    assert {n.address for n in CHECKS.values() if n} <= {k for k, a in ADDRESSES.items() if not a.exact}


ENTRA = {
    "commercial": "https://entra.microsoft.com",
    "gcc_high": "https://entra.microsoft.us",
    "dod": "https://entra.microsoft.us",
    "china": "https://portal.azure.cn",
}
INTUNE = {
    "commercial": "https://intune.microsoft.com",
    "gcc_high": "https://intune.microsoft.us",
    "dod": "https://intune.microsoft.us",
    "china": "https://intune.microsoftonline.cn",
}
AZURE = {
    "commercial": "https://portal.azure.com",
    "gcc_high": "https://portal.azure.us",
    "dod": "https://portal.azure.us",
    "china": "https://portal.azure.cn",
}
EXCHANGE = {
    "commercial": "https://admin.exchange.microsoft.com",
    "gcc_high": "https://admin.exchange.office365.us",
    "dod": "https://admin.exchange.apps.mil",
}
DEFENDER = {
    "commercial": "https://security.microsoft.com",
    "gcc_high": "https://security.microsoft.us",
    "dod": "https://security.apps.mil",
}


@pytest.mark.parametrize("cloud", list(clouds.CLOUDS))
def test_every_address_in_every_cloud(db, contoso, cloud):
    db.execute("UPDATE tenants SET cloud = ? WHERE id = ?", (cloud, contoso))
    client = _client(db, contoso)
    ca = "#view/Microsoft_AAD_ConditionalAccess/"
    entra = {
        "person": f"#view/Microsoft_AAD_UsersAndTenants/UserProfileMenuBlade/~/overview/userId/{ANN}",
        "people": "#view/Microsoft_AAD_UsersAndTenants/UserManagementMenuBlade/~/AllUsers/menuId/",
        "group": f"#view/Microsoft_AAD_IAM/GroupDetailsMenuBlade/~/Overview/groupId/{ANN}",
        "groups": "#view/Microsoft_AAD_IAM/GroupsManagementMenuBlade/~/AllGroups/menuId/AllGroups",
        "policy": f"{ca}PolicyBlade/policyId/{ANN}",
        "policies": f"{ca}ConditionalAccessBlade/~/Policies",
        "app": f"#view/Microsoft_AAD_IAM/ManagedAppMenuBlade/~/Overview/objectId/{ANN}/appId/{MANAGED}",
        "apps": "#view/Microsoft_AAD_IAM/StartboardApplicationsMenuBlade/~/AppAppsPreview",
        "app_registrations": "#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
        "entra": "",
    }
    intune = {
        "device": f"#view/Microsoft_Intune_Devices/DeviceSettingsMenuBlade/~/overview/mdmDeviceId/{ANN}",
        "devices": "#view/Microsoft_Intune_DeviceSettings/DevicesMenu/~/allDevices",
        "intune": "",
    }
    org = "/?delegatedOrg=contoso.onmicrosoft.com"
    exchange = {"mailboxes": f"{org}#/mailboxes", "mail_groups": f"{org}#/groups", "exchange": org}
    expected = {k: f"{ENTRA[cloud]}/{TID}/{path}" for k, path in entra.items()}
    expected |= {k: f"{INTUNE[cloud]}/{TID}/{path}" for k, path in intune.items()}
    expected |= {k: EXCHANGE[cloud] + path if cloud in EXCHANGE else None for k, path in exchange.items()}
    expected["azure"] = f"{AZURE[cloud]}/{TID}/"
    expected["defender"] = f"{DEFENDER[cloud]}/?tid={TID}" if cloud in DEFENDER else None
    expected["sharepoint"] = "https://contoso-admin.sharepoint.com/" if cloud == "commercial" else None
    assert set(expected) == set(ADDRESSES)
    for key, href in expected.items():
        link = client.link(key, ANN, app=MANAGED)
        assert (link.href if link else None) == href, key
        assert bool(link) == ((ADDRESSES[key].place, cloud) in HOSTS), key
        microsoft_links.documented(key, cloud) if link else None


@pytest.mark.parametrize("cloud", list(clouds.CLOUDS))
def test_an_address_that_isnt_documented_has_another_way_there_that_is(db, contoso, cloud):
    db.execute("UPDATE tenants SET cloud = ? WHERE id = ?", (cloud, contoso))
    client = _client(db, contoso)
    for key, a in ADDRESSES.items():
        if (link := client.link(key, ANN)) is None:
            continue
        way = link.instead
        if cloud == "commercial":
            assert bool(way) != microsoft_links.documented(key, cloud), key
        if way and a.place in ("entra", "intune"):  # the same client's first page there
            assert way.href == client.link(a.place).href and client.link(a.place).instead is None, key
        elif way:
            assert "Service management" in way.then, key
            assert way.href == clouds.get(cloud).partner_center, key  # the MSP's own list: no client to get wrong
    assert microsoft_links.PARTNER_CENTER.documented and microsoft_links.PARTNER_LIST.documented


def test_the_other_way_is_on_the_page(staff, db, contoso):
    fid = _finding(db, contoso, "external_forwarding", "ann@contoso.com", f"mailbox:{ANN}")
    text = staff.get(f"/findings/{fid}/sheet").get_data(as_text=True)
    assert (
        f'Not working? <a href="https://entra.microsoft.com/{TID}/" target="_blank" rel="noopener noreferrer">' in text
    )
    assert "home page</a>, then go to Users." in text
    assert (
        "Open your customers in Partner Center</a>, choose this client, then Service management, then Exchange." in text
    )


@pytest.mark.parametrize("bad", ["", None, "u1", f"{ANN}/../x", f"{ANN}\n", "a@contoso.com", "../" + ANN, 7])
def test_only_an_id_goes_in_an_address(db, contoso, bad):
    client = _client(db, contoso)
    assert all(client.link(k, bad) is None for k, a in ADDRESSES.items() if a.exact)
    # The nearest page instead, with the name beside the link and never in it.
    link = client.person(bad, "ann@contoso.com")
    assert link.href.endswith("/AllUsers/menuId/") and link.hint == "Then search for “ann@contoso.com”"


@pytest.mark.parametrize("ref", ["", "evil.example/x", "a b", "contoso.com#x", "javascript:alert(1)"])
def test_a_client_that_cant_be_named_gets_no_link_to_somebody_elses(db, contoso, ref):
    db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (ref, contoso))
    client = _client(db, contoso)
    assert client.person(ANN) is None and client.device(MANAGED) is None and client.group(GROUP) is None


def test_exchange_opens_with_the_first_microsoft_domain_or_not_at_all(db, contoso):
    def domain(names, ref=TID):
        db.execute("UPDATE tenants SET tenant_ref = ? WHERE id = ?", (ref, contoso))
        _put(db, contoso, "tenant_profile", organization={TID: {"verifiedDomains": names}})
        return _client(db, contoso)

    assert domain([{"name": "contoso.com"}, {"name": "one.onmicrosoft.com"}]).microsoft_domain == "one.onmicrosoft.com"
    assert domain(["odd", {"name": 3}, {}], "x.onmicrosoft.com").microsoft_domain == "x.onmicrosoft.com"
    unsure = domain([{"name": "one.onmicrosoft.com"}, {"name": "two.onmicrosoft.com"}])
    assert unsure.microsoft_domain == ""
    link = unsure.mailbox("ann@contoso.com")
    assert link.href == f"https://entra.microsoft.com/{TID}/"
    assert link.hint == "Then go to the Exchange admin centre and search for “ann@contoso.com”"
    assert domain(None).microsoft_domain == ""


def test_sharepoint_opens_only_the_clients_own_admin_centre(db, contoso):
    client = _client(db, contoso)
    assert client.site("Marketing", SITE).href == "https://contoso-admin.sharepoint.com/"
    assert client.site("Marketing", SITE).hint == "Then choose Active sites and search for “Marketing”"
    ann = client.site("Ann", "https://contoso-my.sharepoint.com/personal/ann")
    assert ann.href == "https://contoso-admin.sharepoint.com/"
    for url in (
        "https://contoso.sharepoint.com.evil.example/",
        "http://contoso.sharepoint.com/",
        "https://evil.example/",
    ):
        assert client.site("Marketing", url).href == f"https://entra.microsoft.com/{TID}/"


def test_devices_open_in_intune_when_enrolled_and_groups_where_they_are_managed(db, contoso):
    client = _client(db, contoso)
    for known_as in (MANAGED, JOINED):  # Entra ID's record of the same computer
        assert client.device(known_as).href.endswith(f"/mdmDeviceId/{MANAGED}")
    loose = client.device(LOOSE)
    assert loose.label == "Open in Microsoft Entra"
    assert loose.hint == "Then go to Devices, All devices and search for “OLD-PC”"
    assert client.group(GROUP).href.endswith(f"/groupId/{GROUP}")
    mail = client.group(LIST)
    assert mail.href.endswith("#/groups") and mail.hint == "Then search for “all@contoso.com”"


def test_a_policy_is_opened_by_name_only_when_one_has_it(db, contoso):
    assert _client(db, contoso).policy_named("Require MFA").href.endswith(f"/policyId/{POLICY}")
    assert _client(db, contoso).policy_named("Gone") is None
    twice = {POLICY: {"displayName": "Same"}, GROUP: {"displayName": "Same"}}
    _put(db, contoso, "conditional_access", ca_policy=twice)
    assert _client(db, contoso).policy_named("Same") is None


# -- the pages ---------------------------------------------------------------------------------------------------


@pytest.fixture
def staff(client, db, contoso):
    make_user(db, "tech", role="analyst", tenants=[contoso])
    login(client, "tech")
    return client


def test_a_finding_about_a_person_opens_that_person_in_the_right_client(staff, db, contoso):
    fid = _finding(db, contoso, "stale_users", "ann@contoso.com", ANN)
    person = f"https://entra.microsoft.com/{TID}/#view/Microsoft_AAD_UsersAndTenants/UserProfileMenuBlade/~/overview/userId/{ANN}"
    for url in (f"/tenants/{contoso}/findings/{fid}", f"/findings/{fid}/sheet", f"/tenants/{contoso}/users/{ANN}"):
        page = staff.get(url)
        assert page.status_code == 200
        assert _links(page) == {"Open in Microsoft Entra": person}, url


def test_findings_open_what_they_are_about(staff, db, contoso):
    def opened(rule, subject, object_id):
        return _links(staff.get(f"/findings/{_finding(db, contoso, rule, subject, object_id)}/sheet"))

    # A person's forwarding is put right in Exchange, so both.
    both = opened("external_forwarding", "ann@contoso.com", f"mailbox:{ANN}")
    assert both["Open in Microsoft Entra"].endswith(ANN)
    assert both["Open in Exchange admin centre"].endswith("#/mailboxes")
    assert opened("device_compliance", "LAPTOP-1 (ann@contoso.com)", MANAGED)["Open in Microsoft Intune"].endswith(
        MANAGED
    )
    # One that's no longer there is searched for by its own name, without whose it was.
    gone = _finding(db, contoso, "device_compliance", "LAPTOP-7 (ann@contoso.com)", "removed")
    assert "Then search for “LAPTOP-7”" in staff.get(f"/findings/{gone}/sheet").get_data(as_text=True)
    assert opened("ownerless_groups", "Project Phoenix", GROUP)["Open in Microsoft Entra"].endswith(GROUP)
    assert opened("mfa_enforced", "Tenant", "Tenant")["Open in Microsoft Entra"].endswith("/~/Policies")
    assert opened("site_owners", "Marketing", "s1") == {
        "Open in SharePoint admin centre": "https://contoso-admin.sharepoint.com/"
    }
    assert opened("spoof_protection", "Default", "x") == {
        "Open in Microsoft Defender": f"https://security.microsoft.com/?tid={TID}"
    }
    assert opened("spf_record", "contoso.com", "contoso.com:SPF") == {}  # the domain's DNS isn't at Microsoft
    assert opened("a_check_since_removed", "Something", "x") == {}


def test_device_group_and_policy_pages_have_the_link(staff, db, contoso):
    assert _links(staff.get(f"/tenants/{contoso}/devices/{MANAGED}"))["Open in Microsoft Intune"].endswith(MANAGED)
    assert _links(staff.get(f"/tenants/{contoso}/groups/{GROUP}"))["Open in Microsoft Entra"].endswith(GROUP)


def test_a_policys_row_opens_the_policy_in_its_own_client(staff, db, contoso, two_tenants):
    from officesentry.reports import rows
    from officesentry.reports.data_reports import DataReport, Section, UserLink
    from officesentry.web import microsoft

    _, bravo = two_tenants
    _put(db, bravo, "conditional_access", ca_policy={OTHER: {"displayName": "Require MFA"}})
    report = DataReport("conditional-access", "", "", {}, None)
    across = Section("Policies", ["Client", "Policy"])

    def opened(tenant_id):
        row = [UserLink("A client", f"/tenants/{tenant_id}/data/conditional-access#t-policies"), "Require MFA"]
        about = rows.Details("Policies", "policies", "Require MFA", facts=[("Policy", "Require MFA")])
        about.report, about.tenant_id = report.key, rows._tenant_id(report, across, row)
        return microsoft.links(None, about)

    with staff.application.test_request_context():
        from flask import g

        g.db, g.user = db, db.execute("SELECT * FROM users WHERE username = 'tech'").fetchone()
        assert [link.href for link in opened(contoso)] == [
            f"https://entra.microsoft.com/{TID}/#view/Microsoft_AAD_ConditionalAccess/PolicyBlade/policyId/{POLICY}"
        ]
        assert opened(bravo) == []  # not a client this person sees


def test_nobody_but_staff_gets_a_link(client, db, contoso, full_client_portal, cfg):
    fid = _finding(db, contoso, "stale_users", "ann@contoso.com", ANN)
    pages = [
        f"/tenants/{contoso}/findings/{fid}",
        f"/findings/{fid}/sheet",
        f"/tenants/{contoso}/users/{ANN}",
        f"/tenants/{contoso}/devices/{MANAGED}",
        f"/tenants/{contoso}/groups/{GROUP}",
        f"/tenants/{contoso}/data/conditional-access",
    ]
    make_user(db, "owner", role="client", tenants=[contoso])
    login(client, "owner")
    seen = [client.get(url) for url in pages]
    assert [p.status_code for p in seen[:3]] == [200, 200, 200]
    for page in seen:
        text = page.get_data(as_text=True)
        assert "own Microsoft sign-in" not in text and "microsoft-hint" not in text
        assert not any(urlsplit(h).netloc == "entra.microsoft.com" for h in re.findall(r'href="([^"]+)"', text))


def test_the_public_demo_has_no_links_to_clients_that_arent_there(db, contoso, app):
    from flask import g

    from officesentry.reports.profile import page as profile
    from officesentry.web import microsoft

    make_user(db, "tech", role="analyst", tenants=[contoso])
    tenant = store.get_tenant(db, contoso)
    with app.test_request_context():
        g.db, g.user = db, db.execute("SELECT * FROM users WHERE username = 'tech'").fetchone()
        about = profile.build(db, tenant, ANN)
        assert microsoft.links(tenant, about)
        g.preview_tenant = tenant  # what the client would see
        assert microsoft.links(tenant, about) == []
        g.preview_tenant = None
        g.public_demo = True
        assert microsoft.links(tenant, about) == []


def test_the_ticket_the_email_and_the_files_have_no_links(staff, db, contoso):
    fid = _finding(db, contoso, "stale_users", "ann@contoso.com", ANN)
    tenant = store.get_tenant(db, contoso)
    sheet = finding_sheet.build(db, tenant, db.execute("SELECT * FROM findings WHERE id = ?", (fid,)).fetchone())
    said = sheet.ticket + sheet.email({"name": "Pat", "email": "pat@contoso.com"})
    assert "https://entra." not in said and TID not in said


def test_only_pages_for_the_screen_ask_for_links():
    """The Detailed PDF has them too (``paper_links``). Spreadsheets, emails, share links and the API are made without
    them: nothing else names the module or the macro."""
    from pathlib import Path

    root = Path(microsoft_links.__file__).parent
    code = [
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if re.search(r"(?m)^\s*(from|import) .*microsoft_links", p.read_text(encoding="utf-8"))
    ]
    assert sorted(code) == ["reports/paper_links.py", "web/microsoft.py"]
    drawn = [
        p.relative_to(root / "web/templates").as_posix()
        for p in (root / "web/templates").rglob("*.html")
        if "open_in_microsoft" in p.read_text(encoding="utf-8")
    ]
    assert sorted(drawn) == [
        "_finding_sheet.html",
        "_open_in_microsoft.html",
        "_row.html",
        "object_page.html",
        "user.html",
    ]


def test_odd_data_leaves_the_link_out_and_the_page_standing(staff, db, contoso, monkeypatch):
    def broken(self, *a):
        raise TypeError("odd")

    monkeypatch.setattr(Client, "person", broken)
    page = staff.get(f"/tenants/{contoso}/users/{ANN}")
    assert page.status_code == 200 and _links(page) == {}
