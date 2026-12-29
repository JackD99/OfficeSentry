"""The Azure reports and what they read (collectors/azure_estate.py, collectors/azure_security.py, reports/azure_*.py):
the right answer for each server, address and person, and "Not known" wherever Azure didn't say."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import azure, deadlines, roles, store
from officesentry import azure_facts as facts
from officesentry.reports import data_reports, designs, library, registry
from officesentry.snapshot import TenantSnapshot
from tests import azuredata as az
from tests.conftest import login, make_user

NOW = datetime.now(UTC)
PEOPLE = [
    ("u1", {"userPrincipalName": "ann@x.com", "displayName": "Ann", "accountEnabled": True, "userType": "Member"}),
    ("u2", {"userPrincipalName": "bob@x.com", "displayName": "Bob", "accountEnabled": False, "userType": "Member"}),
    (
        "u3",
        {
            "userPrincipalName": "gil_y.com#EXT#@x.com",
            "mail": "gil@y.com",
            "displayName": "Gil",
            "accountEnabled": True,
            "userType": "Guest",
        },
    ),
    ("u4", {"userPrincipalName": "dee@x.com", "displayName": "Dee", "accountEnabled": True, "userType": "Member"}),
]
GROUP = {"displayName": "Azure team", "examined": True, "userIds": ["u4"], "groupIds": []}


@pytest.fixture
def alpha(db, two_tenants):
    tenant_id = two_tenants[0]
    az.switched_on(db, tenant_id)
    az.stored(db, tenant_id, "users", "user", PEOPLE)
    az.stored(db, tenant_id, "group_nesting", "group", [("sg-azure", GROUP)])
    return tenant_id


def _report(db, tenant_id, key, answers=None, now=None):
    if answers is not None:
        az.collect(db, tenant_id, answers)
    return data_reports.build(db, store.get_tenant(db, tenant_id), key, now or datetime.now(UTC))


def _table(report, title):
    return next(s for s in report.sections if s.title == title)


def _rows(report, title, *columns):
    """``{first column: (columns…)}`` for one table."""
    table = _table(report, title)
    at = [table.columns.index(c) for c in columns]
    return {str(r[0]): tuple(str(r[i]) for i in at) for r in table.rows}


def _tile(report, label):
    return next(t for t in report.tiles if t.label == label)


def _answer(report, question):
    return next(str(r[1]) for r in _table(report, "In short").rows if r[0] == question)


# -- Azure on a page ----------------------------------------------------------------------------------------


def test_azure_on_a_page(db, alpha):
    report = _report(db, alpha, "azure-overview", az.estate())
    assert report.unavailable is None
    assert str(_tile(report, "Spent this month").value) == "£1,180.50"  # one group's budget isn't the subscription's
    assert _tile(report, "Spent this month").tone == "bad"
    # Paying ahead is a different promise, and a dismissed suggestion is dealt with: neither is in the headline.
    assert str(_tile(report, "Could stop paying a year").value) == "£960.00"
    assert _rows(report, "Budgets", "State", "Used") == {
        "everything": ("Over", "118%"),
        "one thing": ("Within", "5%"),
        "web only": ("Within", "25%"),
    }
    assert _rows(report, "Subscriptions", "Resources", "Spent this month", "Budget") == {
        "Live": ("7", "£1,180.50", "£1,000.00"),
        "Test and dev": ("0", "Not known", "None set"),
    }
    assert [r[0] for r in _table(report, "What Microsoft is retiring").rows] == ["Basic Load Balancer"]
    kinds = {r[1] for r in _table(report, "Every resource").rows}
    assert kinds == {"Server", "Storage account", "SQL database"}
    assert "Test and dev has no budget" in _answer(report, "What has it cost this month?")


@pytest.mark.parametrize(
    ("spent", "forecast", "state"),
    [(500, None, "Within"), (800, None, "Nearly used"), (500, 1200, "On course to go over"), (1000.01, 1, "Over")],
)
def test_how_a_budget_stands(db, alpha, spent, forecast, state):
    more = {"forecast": forecast} if forecast else {}
    answers = az.Azure(az.subscription(az.LIVE, "Live")).put(budgets=[az.budget("b", 1000, spent, **more)])
    assert _rows(_report(db, alpha, "azure-overview", answers), "Budgets", "State") == {"b": (state,)}


@pytest.mark.parametrize(
    "spending", [None, {}, {"amount": 0}, {"amount": 0, "unit": ""}, {"amount": 0.0, "unit": None}]
)
def test_a_budget_azure_hasnt_worked_out_yet_is_still_a_budget(db, alpha, spending):
    new = az.budget("New", 1250, 0)
    new["properties"]["currentSpend"] = spending
    if spending is None:
        del new["properties"]["currentSpend"]
    page = _report(db, alpha, "azure-overview", az.Azure(az.subscription(az.LIVE, "Live")).put(budgets=[new]))
    amount = "1,250.00 (currency not known yet)"
    assert _rows(page, "Budgets", "State", "Spent so far", "Budget amount", "Used") == {
        "New": ("Not worked out yet", "Not known", amount, "Not known")
    }
    assert _rows(page, "Subscriptions", "Spent this month", "Budget") == {"Live": ("Not known", amount)}
    assert _table(page, "Subscriptions").flags == [None]
    tile = _tile(page, "Spent this month")
    assert (str(tile.value), tile.foot, tile.tone) == ("Not known", "Azure hasn't worked it out yet", None)
    row = next(r for r in _table(page, "In short").rows if r[0] == "What has it cost this month?")
    assert "Live has a budget, but Azure hasn't worked out" in row[1]
    assert not row[2]  # there is one, so nobody is told to set one


def test_a_new_budget_beside_others(db, alpha):
    new = az.budget("New", 10, 0, sub=az.TEST)
    new["properties"]["currentSpend"] = {"amount": 0}
    answers = az.Azure(az.subscription(az.LIVE, "Live"), az.subscription(az.TEST, "Test and dev"))
    page = _report(
        db, alpha, "azure-overview", answers.put(budgets=[az.budget("b", 1000, 0)]).put(az.TEST, budgets=[new])
    )
    assert _rows(page, "Budgets", "State")["b"] == ("Within",)  # nothing spent, and Azure says so
    assert str(_tile(page, "Spent this month").value) == "£0.00"
    assert _tile(page, "Spent this month").foot == "In 1 of 2 subscriptions"
    assert "Test and dev has a budget, but Azure hasn't" in _answer(page, "What has it cost this month?")


def test_a_yearly_budget_is_a_budget(db, alpha):
    answers = az.Azure(az.subscription(az.LIVE, "Live")).put(budgets=[az.budget("Year", 9000, 100, grain="Annually")])
    page = _report(db, alpha, "azure-overview", answers)
    assert _rows(page, "Subscriptions", "Spent this month", "Budget") == {"Live": ("Not known", "£9,000.00 a year")}
    assert _tile(page, "Spent this month").foot == "No monthly budget covers a whole subscription"
    row = next(r for r in _table(page, "In short").rows if r[0] == "What has it cost this month?")
    assert "not by calendar month" in row[1] and row[2] == "Set a monthly budget on Live."


def test_nothing_unread_is_shown_as_nothing(db, alpha):
    lists = dict.fromkeys(("resources", "budgets", "advice", "servers", "vaults", "newer_vaults"), az.refused())
    answers = az.Azure(az.subscription(az.LIVE, "Live")).put(**lists)
    page = _report(db, alpha, "azure-overview", answers)
    assert {str(t.value) for t in page.tiles} == {"Not known"}
    assert not [t for t in page.tiles if t.tone == "ok"]
    assert all("couldn't be read" in s.empty for s in page.sections if not s.rows)
    assert any("Budgets: not known in Live. Office Sentry's role doesn't allow it." in n for n in page.notes)
    backup = _report(db, alpha, "azure-backup")
    assert [(t.label, t.value) for t in backup.tiles] == [("Servers", "Not known")]
    assert "couldn't be read" in _answer(backup, "Is every server backed up?")


def test_an_empty_subscription_is_a_real_nothing(db, alpha):
    answers = az.Azure(az.subscription(az.LIVE, "Live")).put(
        vaults=az.never_used(), newer_vaults=az.never_used(), assessments=az.NO_SECURITY, scores=az.NO_SECURITY
    )
    page = _report(db, alpha, "azure-overview", answers)
    assert (_tile(page, "Resources").value, _tile(page, "Services being retired").value) == (0, 0)
    assert _tile(page, "Could stop paying a year").tone == "ok"
    assert "no budget covers" in _answer(page, "What has it cost this month?")
    assert _answer(_report(db, alpha, "azure-backup"), "Is every server backed up?") == "There are no servers in Azure."
    security = _report(db, alpha, "azure-security")
    assert _tile(security, "Dangerous ports open to anyone").value == 0
    assert _answer(security, "Can strangers reach anything?") == "Nothing has a public address of its own."


# -- Backup and updates -------------------------------------------------------------------------------------


def test_a_backup_isnt_old_because_nothing_was_collected(db, alpha):
    fresh = _report(db, alpha, "azure-backup", az.estate())
    later = _report(db, alpha, "azure-backup", now=datetime.now(UTC) + timedelta(days=60))
    for table in ("Every server", "Everything backed up"):
        assert _table(later, table).rows == _table(fresh, table).rows


def test_backup_and_updates(db, alpha):
    report = _report(db, alpha, "azure-backup", az.estate())
    assert _rows(report, "Every server", "Backup", "Updates") == {
        "web-1": ("Backed up", "Security updates waiting"),
        "sql-1": ("Last backup failed", "Up to date"),
        "old-1": ("Backups stopped", "Not checked lately"),
        "lone-1": ("No Azure Backup", "Never checked"),
        "node_0": ("In a scale set", "Up to date"),
        "try-1": ("No Azure Backup", "Other updates waiting"),
    }
    assert (_tile(report, "Servers without a good backup").value, _tile(report, "Servers").value) == (4, 6)
    assert _tile(report, "Vaults that keep nothing deleted").value == 1
    assert _rows(report, "Where backups are kept", "Deleted backups are kept", "Locked against changes") == {
        "vault-spare": ("No", "No"),
        "vault-main": ("14 days", "Yes, but it can be undone"),
        "vault-new": ("Yes, for good", "No"),
    }
    assert "lone-1 and try-1 have no Azure Backup" in _answer(report, "Is every server backed up?")


def test_a_server_isnt_called_unprotected_when_backups_werent_read(db, alpha):
    answers = az.estate()
    answers.backed_up(az.vault("vault-main"), az.refused())
    report = _report(db, alpha, "azure-backup", answers)
    found = _rows(report, "Every server", "Backup")
    assert found["web-1"] == found["lone-1"] == ("Not known",)  # it may be in the vault that wasn't read
    assert found["try-1"] == ("No Azure Backup",)  # its own subscription was
    assert found["old-1"] == ("Backups stopped",)
    assert ", 3 not known" in _tile(report, "Servers without a good backup").foot


@pytest.mark.parametrize(
    ("item", "state"),
    [
        ({"at": 9}, "No recent backup"),
        ({"at": 6}, "Backed up"),
        ({"state": "IRPending", "last": "", "at": None}, "First backup due"),
        ({"state": "BackupsSuspended"}, "Backups stopped"),
        ({"state": "ProtectionError"}, "Last backup failed"),
    ],
)
def test_how_one_backup_stands(db, alpha, item, state):
    server, vault = az.server("one"), az.vault("v")
    answers = az.Azure(az.subscription(az.LIVE, "Live")).put(servers=[server], vaults=[vault])
    answers.look(server, az.view()).backed_up(vault, [az.item(vault["id"], "one", **item)])
    assert _rows(_report(db, alpha, "azure-backup", answers), "Every server", "Backup") == {"one": (state,)}


def test_the_best_of_two_backups_counts(db, alpha):
    server, old, new = az.server("one"), az.vault("old"), az.vault("new")
    answers = az.Azure(az.subscription(az.LIVE, "Live")).put(servers=[server], vaults=[old, new])
    answers.look(server, az.view())
    answers.backed_up(old, [az.item(old["id"], "one", state="ProtectionStopped", at=300)])
    answers.backed_up(new, [az.item(new["id"], "one")])
    report = _report(db, alpha, "azure-backup", answers)
    assert _rows(report, "Every server", "Backup", "Kept in") == {"one": ("Backed up", "new")}


@pytest.mark.parametrize(
    ("view", "state"),
    [
        ({"security": 2, "checked": 60}, "Security updates waiting"),  # they don't go away with time
        ({"restart": True}, "Restart needed"),
        ({"checked": 20}, "Not checked lately"),
        ({"status": "Failed"}, "Never checked"),
        (None, "Not known"),
    ],
)
def test_how_updates_stand(db, alpha, view, state):
    server = az.server("one")
    answers = az.Azure(az.subscription(az.LIVE, "Live")).put(servers=[server])
    answers.look(server, az.refused() if view is None else az.view(**view))
    report = _report(db, alpha, "azure-backup", answers)
    assert _rows(report, "Every server", "Updates") == {"one": (state,)}
    assert _tile(report, "Missing security updates").tone != "ok"


# -- Security and access ------------------------------------------------------------------------------------


def test_who_can_change_things(db, alpha):
    report = _report(db, alpha, "azure-security", az.estate())
    assert _rows(report, "People who can change things", "Allowed to", "Where", "How", "Account") == {
        "ann@x.com": ("Do anything, and decide who else can", "Live", "In their own name", "Person"),
        "bob@x.com": ("Change anything", "Live", "In their own name", "Blocked"),
        "gil@y.com": ("Change anything", "rg-main in Live", "In their own name", "Guest"),
        "dee@x.com": ("Change anything", "Live", "Through Azure team", "Person"),
    }
    assert (_tile(report, "People who control Azure").value, _tile(report, "Access left behind").value) == (1, 2)
    said = _answer(report, "Does anyone have access who shouldn't?")
    for part in ("ann@x.com switched on control", "gil@y.com can change", "bob@x.com is blocked", "1 deleted account"):
        assert part in said
    assert not [n for n in report.notes if "Not everyone in" in n]


def test_a_missing_person_is_only_deleted_when_everyone_was_read(db, two_tenants):
    alpha, _ = two_tenants
    az.switched_on(db, alpha)
    report = _report(db, alpha, "azure-security", az.estate())
    kinds = set(_rows(report, "Every role given out", "What they are").values())
    assert ("Deleted account",) not in kinds and ("Not in the directory",) in kinds
    assert any("may have no name here" in n for n in report.notes)


def test_what_the_internet_can_reach(db, alpha):
    report = _report(db, alpha, "azure-security", az.estate())
    assert _rows(report, "What the internet can reach", "Used by", "Anyone can reach") == {
        "20.1.1.1": ("web-1", "Remote control"),
        "20.1.1.2": ("sql-1", "Web only"),  # its database is only let through to one office
        "20.1.1.3": ("old-1", "Every port"),  # a Basic address with no rules is open
        "20.1.1.4": ("lone-1", "Nothing"),  # a Standard one is shut
        "20.1.1.5": ("lb", "Depends what's behind it"),
        "None at the moment": ("", "Not in use"),
    }
    assert _tile(report, "Dangerous ports open to anyone").value == 2


def test_an_address_isnt_called_shut_when_its_rules_werent_read(db, alpha):
    report = _report(db, alpha, "azure-security", az.estate().put(rules=az.refused()))
    found = _rows(report, "What the internet can reach", "Anyone can reach")
    assert {found[f"20.1.1.{n}"] for n in (1, 2, 3, 4)} == {("Not known",)}
    tile = _tile(report, "Dangerous ports open to anyone")
    assert (tile.value, tile.tone) == ("Not known", None)
    assert "Not known for all of them" in _answer(report, "Can strangers reach anything?")


def test_defender_for_cloud(db, alpha):
    report = _report(db, alpha, "azure-security", az.estate())
    assert _tile(report, "Defender for Cloud score").value == "50%"
    assert _rows(report, "Defender for Cloud", "Score", "Paid protection on") == {
        "Live": ("50%", "Servers"),
        "Test and dev": ("Not used", "None"),
    }
    assert _rows(report, "What Defender for Cloud recommends", "Severity", "Resources affected", "Which") == {
        "Management ports should be closed": ("High", "2", "sql-1, web-1"),
        "Disks should be encrypted": ("Low", "1", "old-1"),
    }


# -- What Azure's answers mean ------------------------------------------------------------------------------


def _let_in(*rules, ip="10.0.0.4", groups=()):
    found = facts.let_in([*rules, *az.DEFAULT_RULES], ip, groups)
    return {protocol: ports for protocol, ports in found.items() if ports}


def test_the_first_rule_that_matches_decides():
    deny, allow = az.rule(100, "3389", access="Deny"), az.rule(200, "3000-4000")
    assert _let_in(deny, allow) == {"TCP": [(3000, 3388), (3390, 4000)]}
    assert _let_in(az.rule(100, "*", access="Deny"), allow) == {}
    assert _let_in(az.rule(100, "22", source="51.1.1.0/24")) == {}
    assert _let_in(az.rule(100, "22", access="Deny", source="51.1.1.0/24"), az.rule(200, "22")) == {"TCP": [(22, 22)]}
    assert _let_in(az.rule(100, "22", to="10.0.0.9")) == {}
    assert _let_in(az.rule(100, "22", to="10.0.0.0/24", protocol="*")) == {"TCP": [(22, 22)], "UDP": [(22, 22)]}
    assert _let_in() == {}


@pytest.mark.parametrize("source", ["*", "Internet", "0.0.0.0/0", "::/0", "any"])
def test_every_way_of_saying_anyone(source):
    assert facts.anyone(source)


@pytest.mark.parametrize("source", ["VirtualNetwork", "AzureLoadBalancer", "10.0.0.0/8", "51.1.1.1", "", "nonsense"])
def test_a_named_few_isnt_anyone(source):
    assert not facts.anyone(source)


@pytest.mark.parametrize(
    ("actions", "barred", "data", "level"),
    [
        (["*"], [], [], facts.FULL),
        (["*"], ["Microsoft.Authorization/*/Write"], [], facts.CHANGE),
        (["Microsoft.Authorization/*"], [], [], facts.ACCESS),
        (["Microsoft.Compute/*"], [], [], facts.SOME),
        (["*/read"], [], ["Microsoft.Storage/*/write"], facts.DATA),
        (["*/read", "Microsoft.Support/*"], [], [], facts.READS),
    ],
)
def test_how_much_a_role_allows(actions, barred, data, level):
    assert facts.level([{"actions": actions, "notActions": barred, "dataActions": data}]) == level
    assert facts.level(None) == facts.UNKNOWN


# -- Where else Azure shows ---------------------------------------------------------------------------------


def test_leavers_with_a_role_in_azure(db, alpha):
    report = _report(db, alpha, "leavers", az.estate())
    items = {str(r[1]): (str(r[2]), str(r[3])) for r in _table(report, "What's left on each account").rows}
    assert items["Azure role"][0] == "Contributor on Live"
    az.collect(db, alpha, az.estate().put(assignments=az.refused()), only=("azure_security",))
    report = _report(db, alpha, "leavers")
    assert any("Azure roles" in n for n in report.notes)
    db.execute("DELETE FROM azure_access")
    report = _report(db, alpha, "leavers")
    assert not any("Azure" in n for n in report.notes)


def test_microsoft_deadlines_has_what_azure_is_retiring(db, alpha):
    az.collect(db, alpha)
    tenant = store.get_tenant(db, alpha)
    found = [r for r in deadlines.check(TenantSnapshot(db, tenant), NOW) if r.deadline.key.startswith("azure:")]
    assert [(r.deadline.title, r.state, r.match.rows[0].name) for r in found] == [
        ("Basic Load Balancer in Azure", deadlines.AFFECTED, "lb")
    ]
    report = _report(db, alpha, "microsoft-deadlines")
    assert "Basic Load Balancer in Azure" in {r[0] for r in _table(report, "Changes that affect this client").rows}
    assert report.parts["azure"] == "read" and "Azure Advisor" in report.footnote
    db.execute("DELETE FROM azure_access")
    report = _report(db, alpha, "microsoft-deadlines")
    assert "azure" not in report.parts and "Azure Advisor" not in report.footnote


def test_a_client_without_azure_sees_nothing_of_it(db, two_tenants, alpha):
    _, bravo = two_tenants
    az.collect(db, alpha)
    for key in ("azure-overview", "azure-backup", "azure-security"):
        report = _report(db, bravo, key)
        assert "isn't switched on" in report.unavailable and not report.sections
        assert key in registry.hidden(db, store.get_tenant(db, bravo))
        assert key not in registry.hidden(db, store.get_tenant(db, alpha))


def test_licence_features_only_counts_reports_that_are_there(db, two_tenants, alpha):
    _, bravo = two_tenants
    for tenant_id in (alpha, bravo):
        az.stored(db, tenant_id, "tenant_profile", "subscribed_sku", [("s1", {"skuId": "s1", "servicePlans": []})])
        report = _report(db, tenant_id, "licence-features")
        tile = next(h for h in report.highlights if h.label == "Reports they allow")
        there = {key for key, d in registry.DECLARED.items() if not d.part_of}  # one on another's page counts with it
        there -= registry.hidden(db, store.get_tenant(db, tenant_id))
        assert str(tile.value).endswith(f" of {len(there)}") and ("azure-overview" in there) == (tenant_id == alpha)


def test_the_reports_page_only_counts_and_offers_reports_that_are_there(client, db, two_tenants, monkeypatch):
    make_user(db, "admin")
    login(client, "admin")
    monkeypatch.setattr(library, "__version__", "2.11.0")
    page = client.get("/reports").get_data(as_text=True)
    assert "New in 2.11" not in page and f">{library.count()}<" not in page  # the add-on's is missing too
    az.everywhere(db)
    page = client.get("/reports").get_data(as_text=True)
    assert "New in 2.11" in page
    assert "Azure on a page" in client.get("/reports?use=new").get_data(as_text=True)


def test_the_reports_are_named_only_for_staff_who_open_a_client_with_azure(client, db, two_tenants):
    """Bravo has Azure on. Someone who only opens Alpha finds none of its reports by name anywhere."""
    alpha, bravo = two_tenants
    az.switched_on(db, bravo)
    design = designs.create(db, "Ours", "admin")
    for name, tenants in (("ann", [alpha]), ("bob", [alpha, bravo])):
        make_user(db, name, role="analyst", tenants=tenants)
        person = db.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()
        roles.set_overrides(db, "admin", person, [roles.Override("designs.manage", None, True)])
    make_user(db, "admin")
    names = [d.title for d in registry.DECLARED.values() if d.shown is azure.shown]
    assert len(names) == 3
    pages = ("/", "/reports", f"/reporting/designs/{design}", "/jump?q=azure")
    named = {}
    for name in ("ann", "bob", "admin"):
        login(client, name)
        named[name] = {p: [n for n in names if n in client.get(p).get_data(as_text=True)] for p in pages}
        assert client.get("/across/azure-overview").status_code == (404 if name == "ann" else 200)
        client.post("/logout")
    assert not any(named["ann"].values())
    for page in pages[1:]:
        assert named["bob"][page] == named["admin"][page] == names, page


def test_the_jump_box_offers_no_report_that_no_client_has(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    found = client.get("/jump?q=azure").get_json()["rows"]
    assert not [r["href"] for r in found if r["href"].startswith("/across/azure")]
