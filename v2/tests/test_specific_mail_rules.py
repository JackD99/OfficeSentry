"""The library's entries on protection policies, senders, mail flow rules and domains (``mail_rules_tables.py``): each
finds what it should in made-up data and leaves out what it shouldn't, and says so when it can't tell."""

from __future__ import annotations

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant
from tests.test_specific_mail import BOX, LIST, NOW, USER, ago
from tests.test_specific_mail_joined import GROUPS, ROLE, admin, own, user

PARTS = ("rules", "connectors", "anti_spam", "anti_phish", "anti_malware", "safe_links", "safe_attachments", "presets")
STATUS, POLICY = ("mail_protection", "mail_protection_status"), ("mail_protection", "protection_policy")
PRESET, RULE = ("mail_protection", "preset_policy"), ("mail_protection", "transport_rule")
CONNECTOR, HEALTH = ("mail_protection", "connector"), ("domain_health", "domain")
LISTED, LISTED_READ = ("email_threats", "filter_allow"), ("email_threats", "email_threats_status")
DOMAIN, FLOW = ("mailboxes", "accepted_domain"), ("mail_flow", "mail_flow")
FLOW_READ = ("mail_flow", "mail_flow_status")
STANDARD = "Standard Preset Security Policy"
M365 = "x-com.mail.protection.outlook.com"


def read(**parts):
    return {"_id": "status", "available": True, "parts": dict.fromkeys(PARTS, "read") | parts}


BASE = {
    STATUS: [read()], POLICY: [], PRESET: [], RULE: [], CONNECTOR: [], LISTED: [], LISTED_READ: [{"parts": {}}],
    USER: [user("ann"), user("bob")], BOX: [own("ann"), own("bob")], ROLE: [], GROUPS: [], LIST: [],
    DOMAIN: [{"DomainName": "x.com", "DomainType": "Authoritative", "Default": True}],
}  # fmt: skip


def policy(kind, name, state="Enabled", **more):
    """A policy with a rule, or the default one when ``state`` is None."""
    scope = {k: more.pop(k) for k in list(more) if k.startswith(("SentTo", "ExceptIf", "RecipientDomain", "Priority"))}
    row = {"_id": f"{kind}:{name}", "kind": kind, "Name": name, "WhenChanged": ago(50)}
    return row | ({"IsDefault": True} if state is None else {"rule": {"State": state, **scope}}) | more


def preset(level, source="eop", state="Enabled", **more):
    name = f"{level} Preset Security Policy"
    return {"_id": f"{source}:{name}", "Name": name, "source": source, "State": state, **more}


def flow(name, **more):
    return {"_id": name, "Name": name, "State": "Enabled", "Mode": "Enforce", "WhenChanged": ago(50)} | more


def health(domain, **more):
    good = {
        "domain": domain, "mx": [M365], "spf": "v=spf1 include:spf.protection.outlook.com -all", "spf_records": 1,
        "spf_all": "-all", "spf_lookups": 1, "dmarc": "v=DMARC1; p=reject; rua=mailto:d@x.com", "dmarc_records": 1,
        "dmarc_policy": "reject", "dmarc_reports": True, "dkim": {"selector1": True, "selector2": True},
        "transport_checked": True,
    }  # fmt: skip
    return {"_id": domain} | good | more


PARKED = {"mx": [], "spf": None, "spf_records": 0, "spf_all": None, "dmarc": None, "dmarc_records": 0,
          "dmarc_policy": None, "dmarc_reports": False, "dkim": {}}  # fmt: skip
WATCHES = {"dmarc": "v=DMARC1; p=none; rua=mailto:d@x.com", "dmarc_policy": "none"}
GATEWAY = {"mx": ["eu-smtp-1.mimecast.com"]}
LOCKED = {"_id": "in:Filter", "Name": "Filter", "direction": "in", "Enabled": True, "SenderDomains": ["smtp:*;1"],
          "RestrictDomainsToIPAddresses": True, "SenderIPAddresses": ["198.51.100.1"]}  # fmt: skip


def report_of(db, tenant_id, key, data, without=()):
    seed_tenant(db, tenant_id)
    tenant = store.get_tenant(db, tenant_id)
    for collector in without:
        db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector = ?", (tenant_id, collector))
    db.commit()
    snap = TenantSnapshot(db, tenant)
    for (collector, kind), rows in (BASE | data).items():
        if collector not in without:
            snap._objects[(collector, kind)] = [dict(r) for r in rows]
    return data_reports.build(db, tenant, ENTRIES[key].report, NOW, snap=snap, opens=data_reports.everything)


def cells(db, tenant_id, key, data, *columns):
    section = judge(report_of(db, tenant_id, key, data), ENTRIES[key]).section
    return [[str(row[section.columns.index(c)]) for c in columns] for row in section.rows]


ALL_ON = {"EnableSafeLinksForTeams": True, "AllowClickThrough": False, "EnableForInternalSenders": True}
TELLS = {"EnableFirstContactSafetyTips": True, "HonorDmarcPolicy": True, "EnableTargetedUserProtection": True}

# An entry, data with rows it should find and rows it shouldn't, and the first cell of each it should.
CASES = [
    ("mail-policies-do-nothing",
     {POLICY: [policy("anti_spam", "Off", "Disabled"), policy("anti_spam", "On", SentTo=["ann@x.com"]),
               {"_id": "n", "kind": "anti_phish", "Name": "Nobody"}, policy("anti_malware", "Default", None)]},
     ["Nobody", "Off"]),
    ("mail-presets-off", {PRESET: [preset("Standard"), preset("Standard", "defender", "Disabled")]},
     ["Standard", "Strict", "Strict"]),
    ("mail-protection-people-left-out",
     {POLICY: [policy("anti_spam", "On", ExceptIfSentTo=["ann@x.com"], ExceptIfRecipientDomainIs=["y.com"]),
               policy("anti_spam", "Off", "Disabled", ExceptIfSentTo=["bob@x.com"])]},
     ["ann@x.com"]),
    ("spam-policies-phishing-delivered",
     {POLICY: [policy("anti_spam", "Junk", PhishSpamAction="MoveToJmf"),
               policy("anti_spam", "Held", PhishSpamAction="Quarantine"),
               policy("anti_spam", "Off", "Disabled", PhishSpamAction="MoveToJmf")]}, ["Junk"]),
    ("spam-policies-short-hold",
     {POLICY: [policy("anti_spam", "Short", QuarantineRetentionPeriod=15),
               policy("anti_spam", "Long", QuarantineRetentionPeriod=30)]}, ["Short"]),
    ("spam-policies-high-bulk",
     {POLICY: [policy("anti_spam", "High", BulkThreshold=7), policy("anti_spam", "Fine", BulkThreshold=6)]}, ["High"]),
    ("spam-policies-no-clean-up",
     {POLICY: [policy("anti_spam", "Leaves", PhishZapEnabled=False),
               policy("anti_spam", "Cleans", PhishZapEnabled=True)]}, ["Leaves"]),
    ("phishing-policies-no-impersonation",
     {POLICY: [policy("anti_phish", "Not", EnableTargetedUserProtection=False), policy("anti_phish", "Yes", **TELLS)]},
     ["Not"]),
    ("phishing-policies-no-warning",
     {POLICY: [policy("anti_phish", "Not", EnableFirstContactSafetyTips=False), policy("anti_phish", "Yes", **TELLS)]},
     ["Not"]),
    ("phishing-policies-ignore-dmarc",
     {POLICY: [policy("anti_phish", "Not", HonorDmarcPolicy=False), policy("anti_phish", "Yes", **TELLS)]}, ["Not"]),
    ("malware-policies-no-file-filter",
     {POLICY: [policy("anti_malware", "Not", EnableFileFilter=False),
               policy("anti_malware", "Yes", EnableFileFilter=True, FileTypes=["exe"])]}, ["Not"]),
    ("mail-file-types-blocked",
     {POLICY: [policy("anti_malware", "Default", None, EnableFileFilter=True, FileTypes=["exe", "zip"])]},
     [".exe", ".zip"]),
    ("safe-links-go-anyway",
     {POLICY: [policy("safe_links", "Lax", **ALL_ON | {"AllowClickThrough": True}),
               policy("safe_links", "Good", **ALL_ON)]}, ["Lax"]),
    ("safe-links-not-teams",
     {POLICY: [policy("safe_links", "Lax", **ALL_ON | {"EnableSafeLinksForTeams": False}),
               policy("safe_links", "Good", **ALL_ON)]}, ["Lax"]),
    ("safe-links-not-colleagues",
     {POLICY: [policy("safe_links", "Lax", **ALL_ON | {"EnableForInternalSenders": False}),
               policy("safe_links", "Good", **ALL_ON)]}, ["Lax"]),
    ("safe-attachments-not-blocked",
     {POLICY: [policy("safe_attachments", "Off", Enable=False), policy("safe_attachments", "Lets", Action="Allow"),
               policy("safe_attachments", "Good", Enable=True, Action="Block")]}, ["Lets", "Off"]),
    ("mail-protection-different",
     {BOX: [own("ann"), own("bob"), own("cat")], POLICY: [policy("anti_spam", "Lighter", SentTo=["ann@x.com"])]},
     ["ann@x.com"]),
    ("mail-protection-admins-not-strict",
     {ROLE: [admin("ann"), admin("bob")], PRESET: [preset("Strict", SentTo=["ann@x.com"])]}, ["bob@x.com"]),
    ("mail-senders-allowed",
     {POLICY: [policy("anti_spam", "On", AllowedSenders=["a@b.com"], BlockedSenders=["c@d.com"]),
               policy("anti_spam", "Off", "Disabled", AllowedSenders=["e@f.com"])],
      LISTED: [{"kind": "sender", "value": "g.com"}, {"kind": "url", "value": "h.com"},
               {"kind": "sender", "value": "old.com", "expires": ago(1)}]}, ["a@b.com", "g.com"]),
    ("mail-senders-allowed-anybody",
     {POLICY: [policy("anti_spam", "On", AllowedSenderDomains=["gmail.com", "x.com", "partner.com"],
                      AllowedSenders=["one@gmail.com"])]}, ["gmail.com", "x.com"]),
    ("mail-senders-blocked",
     {POLICY: [policy("anti_spam", "On", AllowedSenders=["a@b.com"], BlockedSenderDomains=["d.com"])]}, ["d.com"]),
    ("flow-rules-refuse",
     {RULE: [flow("Refuse", RejectMessageReasonText="No"), flow("Delete", DeleteMessage=True),
             flow("Hold", Quarantine=True), flow("Tag", PrependSubject="[X]")]}, ["Delete", "Hold", "Refuse"]),
    ("flow-rules-change",
     {RULE: [flow("Footer", ApplyHtmlDisclaimerText="<p>Hi</p>"), flow("Tag", PrependSubject="[X]"),
             flow("Head", SetHeaderName="X-A", SetHeaderValue="1"), flow("Delete", DeleteMessage=True)]},
     ["Footer", "Head", "Tag"]),
    ("flow-rules-stop-later",
     {RULE: [flow("Stops", PrependSubject="[X]", StopRuleProcessing=True), flow("Not", PrependSubject="[Y]")]},
     ["Stops"]),
    ("flow-rules-domains-left-out",
     {RULE: [flow("R", ExceptIfSenderDomainIs=["y.com"], ExceptIfFrom=["ann@x.com"])]}, ["R"]),
    ("flow-rules-leavers",
     {USER: [user("ann", accountEnabled=False), user("bob")],
      RULE: [flow("R", From=["ann@x.com"], SentTo=["bob@x.com"], CopyTo=["z@other.com"])]}, ["ann@x.com"]),
    ("flow-rules-approvers",
     {RULE: [flow("R", From=["ann@x.com"], ModerateMessageByUser=["bob@x.com"])]}, ["bob@x.com"]),
    ("mail-domains-elsewhere",
     {HEALTH: [health("a.com"), health("b.com", **GATEWAY), health("c.com", mx=["mx.c.com"]), health("d.com", mx=[])]},
     ["b.com", "c.com"]),
    ("mail-domains-spf-broken",
     {HEALTH: [health("a.com"), health("b.com", spf_records=2), health("c.com", spf_lookups=12),
               health("none.com", spf=None, spf_records=0, spf_all=None)]}, ["b.com", "c.com"]),
    ("mail-domains-spf-open",
     {HEALTH: [health("a.com"), health("b.com", spf_all="+all"), health("c.com", spf_all=None),
               health("d.com", spf_all="~all")]}, ["b.com", "c.com"]),
    ("mail-domains-dmarc-ready",
     {HEALTH: [health("a.com"), health("b.com", **WATCHES), health("c.com", **WATCHES, dkim={}),
               health("d.com", **WATCHES, spf_records=2)]}, ["b.com"]),
    ("mail-domains-dmarc-gaps",
     {HEALTH: [health("a.com"), health("b.com", dmarc_pct=50), health("c.com", dmarc_subdomain_policy="none"),
               health("d.com", dmarc_records=2)]}, ["b.com", "c.com", "d.com"]),
    ("mail-domains-dmarc-no-reports",
     {HEALTH: [health("a.com"), health("b.com", dmarc_reports=False), health("c.com", **PARKED)]}, ["b.com"]),
    ("mail-domains-senders-unknown",
     {HEALTH: [health("a.com", spf="v=spf1 include:spf.protection.outlook.com include:odd.example ip4:1.2.3.4 -all")]},
     ["a.com"]),
    ("mail-records-dmarc", {HEALTH: [health("a.com"), health("b.com", **PARKED)]}, ["b.com"]),
    ("mail-domains-filter-open",
     {HEALTH: [health("a.com", **GATEWAY), health("b.com")], CONNECTOR: [LOCKED | {"Enabled": False}]}, ["a.com"]),
    ("mail-domains-quiet",
     {DOMAIN: [{"DomainName": d, "DomainType": "Authoritative"} for d in ("a.com", "b.com", "c.com")],
      HEALTH: [health("a.com")], FLOW_READ: [{"watchedFrom": ago(60)}],
      FLOW: [{"_id": "a.com", "days": {ago(3)[:10]: {"in": {"delivered": 1}}}},
             {"_id": "b.com", "days": {ago(45)[:10]: {"in": {"delivered": 1}}}}, {"_id": "c.com", "days": {}}]},
     ["b.com", "c.com"]),
    ("mail-domains-passed-on",
     {HEALTH: [health("a.com")],
      DOMAIN: [{"DomainName": f"{t}.com", "DomainType": t}
               for t in ("Authoritative", "InternalRelay", "ExternalRelay")]},
     ["ExternalRelay.com", "InternalRelay.com"]),
]  # fmt: skip
ALONE = {"mail-records-dmarc", "mail-domains-filter-open"}  # what they leave out is in no row at all
# The whole of a table, which has to have a row.
WHOLE = [
    ("mail-protection-left-out", {PRESET: [preset("Standard", ExceptIfSentToMemberOf=["Board"])]}, "Board"),
    ("flow-rules-files", {RULE: [flow("Block", AttachmentExtensionMatchesWords=["exe"], DeleteMessage=True)]}, "Block"),
    ("flow-rules-left-out", {RULE: [flow("R", ExceptIfFrom=["ann@x.com"], DeleteMessage=True)]}, "R"),
    ("mail-domains-filter", {HEALTH: [health("a.com", **GATEWAY)], CONNECTOR: [LOCKED]}, "a.com"),
]  # fmt: skip


@pytest.mark.parametrize(("key", "data", "expected"), CASES, ids=[c[0] for c in CASES])
def test_an_entry_finds_its_rows_and_no_others(db, two_tenants, key, data, expected):
    found = judge(report_of(db, two_tenants[0], key, data), ENTRIES[key])
    assert not found.problem
    assert sorted(str(found.section.rows[r][0]) for r in found.rows) == expected
    assert key in ALONE or len(found.section.rows) > len(expected)  # there was something to leave out


@pytest.mark.parametrize(("key", "data", "first"), WHOLE, ids=[c[0] for c in WHOLE])
def test_a_table_has_the_row(db, two_tenants, key, data, first):
    found = judge(report_of(db, two_tenants[0], key, data), ENTRIES[key])
    assert [str(found.section.rows[r][0]) for r in found.rows] == [first]


UNREAD = [
    ("mail-policies-do-nothing", {STATUS: [read(presets="failed")], POLICY: [policy("anti_spam", "P")]}, ()),
    ("spam-policies-high-bulk", {STATUS: [read(anti_spam="failed")]}, ()),
    ("mail-file-types-blocked", {PRESET: [preset("Standard")], POLICY: [policy("anti_malware", "D", None)]}, ()),
    ("mail-presets-off", {STATUS: [read(presets="failed")]}, ()),
    ("mail-protection-admins-not-strict", {}, ("admin_roles",)),
    ("mail-protection-different", {STATUS: [read(anti_phish="failed")]}, ()),
    ("mail-senders-allowed", {}, ("email_threats",)),
    ("flow-rules-refuse", {STATUS: [read(rules="failed")]}, ()),
    ("flow-rules-leavers", {STATUS: [read(rules="failed")]}, ()),
    ("mail-domains-spf-broken", {HEALTH: [health("a.com", failed=["SPF"])]}, ()),
    ("mail-domains-dmarc-gaps", {HEALTH: [health("a.com", failed=["DMARC"])]}, ()),
    ("mail-protection-admins-not-strict", {ROLE: [admin("ann")], STATUS: [read(anti_phish="failed")]}, ()),
    ("mail-domains-filter-open", {HEALTH: [health("a.com", **GATEWAY)], STATUS: [read(connectors="failed")]}, ()),
    ("mail-domains-filter-open", {HEALTH: [health("a.com", mx=[], failed=["MX"])]}, ()),
    ("mail-domains-quiet", {HEALTH: [health("a.com")]}, ("mail_flow",)),
    ("mail-domains-quiet",
     {HEALTH: [health("a.com")], FLOW: [{"_id": "x.com", "days": {}}], FLOW_READ: [{"watchedFrom": ago(5)}]}, ()),
]  # fmt: skip


@pytest.mark.parametrize(("key", "data", "without"), UNREAD, ids=[f"{u[0]}-{i}" for i, u in enumerate(UNREAD)])
def test_none_is_never_said_when_it_was_not_read(db, two_tenants, key, data, without):
    found = judge(report_of(db, two_tenants[0], key, data, without), ENTRIES[key])
    assert not found.rows and not found.known


def test_a_preset_that_covers_everyone_puts_the_rest_out_of_use(db, two_tenants):
    data = {POLICY: [policy("anti_spam", "Ours", SentTo=["ann@x.com"]), policy("safe_links", "Links", None)],
            PRESET: [preset("Standard")]}  # fmt: skip
    found = cells(db, two_tenants[0], "mail-policies-in-use", data, "Policy", "In use", "Why not")
    assert found == [["Ours", "No", "The Standard preset covers everyone"], ["Links", "Yes", ""]]


def test_each_person_gets_the_first_policy_that_covers_them(db, two_tenants):
    """Strict before Standard before our own by priority, and the default last. A group nobody read isn't guessed."""
    data = {
        BOX: [own(n) for n in ("ann", "bob", "cat", "dan", "eve")],
        USER: [user(n) for n in ("ann", "bob", "cat", "dan", "eve")],
        GROUPS: [{"_id": "g", "displayName": "Board", "examined": True, "memberIds": ["bob"],
                  "memberIdsComplete": True}],
        PRESET: [preset("Standard", SentTo=["ann@x.com", "cat@x.com"]), preset("Strict", SentTo=["ann@x.com"])],
        POLICY: [policy("anti_spam", "Second", Priority=1, RecipientDomainIs=["x.com"], ExceptIfSentTo=["eve@x.com"]),
                 policy("anti_spam", "First", Priority=0, SentToMemberOf=["Board"]),
                 policy("anti_phish", "Lost", Priority=0, SentToMemberOf=["Unread"])],
    }  # fmt: skip
    columns = ("Mailbox", "Spam", "Phishing", "Malware", "Links")
    assert cells(db, two_tenants[0], "mail-protection-people", data, *columns) == [
        ["ann@x.com", "Strict", "Strict", "Strict", "Built-in"],
        ["bob@x.com", "First", "Not known", "Default", "Built-in"],
        ["cat@x.com", "Standard", "Standard", "Standard", "Built-in"],
        ["dan@x.com", "Second", "Not known", "Default", "Built-in"],
        ["eve@x.com", "Default", "Not known", "Default", "Built-in"],
    ]


def test_both_kinds_of_condition_have_to_be_met(db, two_tenants):
    data = {POLICY: [policy("anti_spam", "Both", SentTo=["ann@x.com", "bob@x.com"], RecipientDomainIs=["y.com"])]}
    assert {r[0] for r in cells(db, two_tenants[0], "mail-protection-people", data, "Spam")} == {"Default"}


def test_a_file_type_is_only_blocked_when_every_policy_in_use_blocks_it(db, two_tenants):
    data = {POLICY: [
        policy("anti_malware", "Default", None, EnableFileFilter=True, FileTypes=["exe", "iso"]),
        policy("anti_malware", "Sales", SentTo=["ann@x.com"], EnableFileFilter=True, FileTypes=["exe"]),
        policy("anti_malware", "Off", "Disabled", EnableFileFilter=False),
    ]}  # fmt: skip
    found = dict(cells(db, two_tenants[0], "mail-file-types", data, "File type", "Blocked"))
    assert (found[".exe"], found[".iso"], found[".js"]) == ("Yes", "For some people", "No")


def test_a_list_of_file_types_that_was_cut_short_is_not_taken_as_the_whole(db, two_tenants):
    types = ["exe", *(f"t{i}" for i in range(49))]
    data = {POLICY: [policy("anti_malware", "Default", None, EnableFileFilter=True, FileTypes=types)]}
    found = dict(cells(db, two_tenants[0], "mail-file-types", data, "File type", "Blocked"))
    assert (found[".exe"], found[".js"]) == ("Yes", "Not known")


def test_the_records_to_publish_can_be_copied(db, two_tenants):
    data = {HEALTH: [
        health("new.com", spf=None, spf_records=0, spf_all=None, dmarc=None, dmarc_records=0, dmarc_policy=None,
               dmarc_reports=False),
        health("open.com", spf="v=spf1 include:a.com ?all", spf_all="?all"),
        health("parked.com", **PARKED), health("good.com"),
        health("quiet.com", dmarc="v=DMARC1; p=reject;", dmarc_reports=False),
    ]}  # fmt: skip
    found = cells(db, two_tenants[0], "mail-records-to-publish", data, "Type", "Name", "Value")
    assert sorted(found) == [
        ["TXT", "_dmarc.new.com", "v=DMARC1; p=none; rua=mailto:dmarc@new.com"],
        ["TXT", "_dmarc.parked.com", "v=DMARC1; p=reject"],
        ["TXT", "_dmarc.quiet.com", "v=DMARC1; p=reject; rua=mailto:dmarc@quiet.com"],
        ["TXT", "new.com", "v=spf1 include:spf.protection.outlook.com -all"],
        ["TXT", "open.com", "v=spf1 include:a.com -all"],
        ["TXT", "parked.com", "v=spf1 -all"],
    ]


def test_a_filter_is_locked_by_a_connector_or_a_rule(db, two_tenants):
    behind = {HEALTH: [health("a.com", **GATEWAY)]}
    columns = ("Filter", "Can go round it", "What stops it")
    key, tenant = "mail-domains-filter", two_tenants[0]
    assert cells(db, tenant, key, behind, *columns) == [["Mimecast", "Yes", ""]]
    assert cells(db, tenant, key, behind | {CONNECTOR: [LOCKED]}, *columns) == [["Mimecast", "No", "Filter"]]
    unlisted = LOCKED | {"RestrictDomainsToIPAddresses": False}
    assert cells(db, tenant, key, behind | {CONNECTOR: [unlisted]}, *columns) == [["Mimecast", "Yes", ""]]
    refuse = flow("Only the filter", FromScope="NotInOrganization", RejectMessageReasonText="No",
                  ExceptIfSenderIpRanges=["198.51.100.1"])  # fmt: skip
    assert cells(db, tenant, key, behind | {RULE: [refuse]}, *columns) == [
        ["Mimecast", "No", "Mail flow rule: Only the filter"]
    ]


def test_what_a_rule_adds_is_shown_as_plain_text(db, two_tenants):
    data = {RULE: [flow("F", ApplyHtmlDisclaimerText="<style>p{}</style><p>Take <b>care</b></p><script>x()</script>")]}
    assert cells(db, two_tenants[0], "flow-rules-do", data, "What it does", "Detail") == [
        ["Adds text to it", "Take care"]
    ]


def test_services_an_spf_record_names_are_recognised(db, two_tenants):
    spf = "v=spf1 include:spf.protection.outlook.com include:sendgrid.net include:notsendgrid.net mx ip4:1.2.3.4 -all"
    found = cells(db, two_tenants[0], "mail-domains-senders", {HEALTH: [health("a.com", spf=spf)]},
                  "Allowed to send", "Service")  # fmt: skip
    assert found == [["spf.protection.outlook.com", "Microsoft 365"], ["sendgrid.net", "SendGrid"],
                     ["notsendgrid.net", "Not recognised"], ["a.com", ""], ["1.2.3.4", ""]]  # fmt: skip
