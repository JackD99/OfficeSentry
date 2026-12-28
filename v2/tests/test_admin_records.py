"""The admin changes in the audit log add-on's feed (adminlogs/addon_records.py): kept only from when the client was
told, with no value that could be a password or a message, and with the add-on's own report none the wiser."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import events, extra_data, extra_data_delete, store
from officesentry.adminlogs import addon_records as ar
from officesentry.adminlogs import entries
from officesentry.auditlog import operations, reading
from officesentry.reports import data_reports, file_activity
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from tests import auditdata
from tests.auditdata import _ex, _params, _sp
from tests.test_admin_logs import everything_on_disk, report

NOW = datetime.now(UTC).replace(microsecond=0)
AT = (NOW - timedelta(hours=1)).replace(tzinfo=None)
MINE = {"site-admin-log", "exchange-admin-log"}
SECRET = "Pl4nted-S3cret"
ADMIN, ANN = "admin@alpha.example", "ann@alpha.example"
SYSTEM = "NT AUTHORITY\\SYSTEM (Microsoft.Exchange.Management.PSHosting)"
OLD, NEW = "11111111-2222-3333-4444-555555555555", "99999999-2222-3333-4444-555555555555"


def tell(db, tenant_id, days=5):
    extra_data.told(db, tenant_id, [i.key for i in extra_data.offered(db, tenant_id)], "priya")
    told = f"{NOW - timedelta(days=days):%Y-%m-%dT%H:%M:%SZ}"
    db.execute("UPDATE extra_data_told SET told_at = ? WHERE tenant_id = ?", (told, tenant_id))


@pytest.fixture
def client(db, vault, two_tenants):
    auditdata.addon_on(db, vault, two_tenants, started_at=auditdata.iso(NOW - timedelta(days=6)))
    return two_tenants[0]


def collect(db, tenant_id, sharepoint=(), exchange=(), now=NOW):
    made = (now - timedelta(minutes=30)).replace(tzinfo=None)
    batches = {"Audit.SharePoint": [(made, list(sharepoint))], "Audit.Exchange": [(made, list(exchange))]}
    status, _ = auditdata.collect(db, tenant_id, batches, now)
    assert status == "succeeded"


def held(db, tenant_id) -> list[entries.Entry]:
    return list(entries.between(db, tenant_id, ar.STORE, NOW - timedelta(days=30), NOW + timedelta(days=1)))


def ex(n, command, target, by=ADMIN, at=AT, **settings):
    return _ex(n, at, command, by, ObjectId=target, Parameters=_params(**settings))


# -- What's kept -----------------------------------------------------------------------------------------------


def test_a_secret_in_any_value_is_never_stored(db, cfg, client):
    tell(db, client)
    files, mail = [], []
    settings = ["Password", "MailTip", "InternalMessage", "NewThing", "Entries", *ar.VALUES.values()]
    parts = [settings[n : n + entries.CHANGES_MOST] for n in range(0, len(settings), entries.CHANGES_MOST)]
    pairs = [{"Name": "Policy", "OldValue": SECRET, "NewValue": SECRET}]
    planted = {"ModifiedProperties": pairs, "ClientIP": SECRET, "Extra": {"Inner": SECRET}}
    labels = {"SensitivityLabelId": SECRET, "OldSensitivityLabelId": SECRET}
    in_files = {"EventData": f"<Note>{SECRET}</Note>", "Justification": SECRET, "SensitivityLabelEventData": labels}
    for command, op in ar.OPERATIONS.items():
        if op.part in ar.SHAREPOINT:
            where = f"https://x.sharepoint.com/f?key={SECRET}"
            files.append(_sp(len(files), AT, command, ADMIN, ObjectId=where) | planted | in_files)
        else:
            for some in parts:
                mail.append(ex(len(mail), command, "Something", **dict.fromkeys(some, SECRET)) | planted)
    collect(db, client, files, mail)
    found = held(db, client)
    assert len(found) == len(files) + len(mail)
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    kept = everything_on_disk(cfg, but="activity")  # what the add-on keeps itself: test_audit_stored_fields.py
    assert "InternalMessage" in kept and SECRET not in kept
    exchange = [e for e in found if e.area == "Exchange"]
    assert all(e.changes for e in exchange) and not any(c.kept for e in exchange for c in e.changes)


@pytest.mark.parametrize(
    ("value", "kept"),
    [("True", "True"), ("$false", "false"), ("Quarantine", "Quarantine"), ("35 MB (36,700,160 bytes)", None)]
    + [("30.00:00:00", None), ("7", None), ("two words", ""), ("abc123", ""), ("a@b.com", ""), ("", "")],
)
def test_which_values_are_kept_of_a_setting_on_the_list(value, kept):
    (change,) = ar.entry(ex(1, "Set-HostedContentFilterPolicy", "Default", SpamAction=value)).changes
    assert change.new == (value if kept is None else kept) and change.kept is (kept != "")


def test_no_part_of_a_link_is_kept():
    link = "https://bad.example/r/abcdef?k=1"
    blocked = ar.entry(ex(1, "New-TenantAllowBlockListItems", link, ListType="Url", Entries=link))
    assert blocked.targets == () and [c.name for c in blocked.changes] == ["ListType", "Entries"]
    shared = "https://x.sharepoint.com/:w:/s/site/Eabcdef"
    labelled = _sp(1, AT, "FileSensitivityLabelApplied", ADMIN, ObjectId=shared)
    assert ar.entry(labelled).target == labelled["SiteUrl"]


def test_only_what_comes_after_the_client_was_told(db, two_tenants, client):
    tell(db, client, days=2)
    before, after = AT - timedelta(days=3), AT - timedelta(days=1)
    rows = [ex(1, "Set-CASMailbox", ANN, at=before, PopEnabled="True"), ex(2, "Set-CASMailbox", ANN, at=after)]
    collect(db, client, exchange=rows)
    collect(db, two_tenants[1], exchange=rows)
    assert [e.id for e in held(db, client)] == [rows[1]["Id"]]
    assert not held(db, two_tenants[1])


def test_a_longer_list_ticked_since_does_not_start_it_again(db, client):
    tell(db, client, days=4)
    first = extra_data.row_for(db, client)
    later = f"{NOW - timedelta(days=1):%Y-%m-%dT%H:%M:%SZ}"
    db.execute("UPDATE extra_data_told SET stopped_at = ? WHERE tenant_id = ?", (later, client))
    db.execute(
        "INSERT INTO extra_data_told (tenant_id, items, told_at, told_by) VALUES (?, ?, ?, 'sam')",
        (client, first["items"], later),
    )
    assert extra_data.since(db, client, ar.ITEM) == first["told_at"]
    db.execute("UPDATE extra_data_told SET forget_at = ? WHERE id = ?", (later, first["id"]))
    assert extra_data.since(db, client, ar.ITEM) == later  # what was kept before was to be deleted
    db.execute("UPDATE extra_data_told SET stopped_at = ? WHERE id = ?", (first["told_at"], first["id"]))
    assert extra_data.since(db, client, ar.ITEM) == later  # it was off in between


def test_the_add_ons_own_report_is_the_same_with_it_or_without(db, two_tenants, client):
    tell(db, client)
    day = auditdata.sample(NOW)
    more = [
        ex(900, "Set-CASMailbox", ANN, PopEnabled="True"),
        ex(901, "Set-Mailbox", ANN, LitigationHoldEnabled="False"),
    ]
    batches = {k: [(made, [*rows, *more]) for made, rows in some] for k, some in day.items()}
    for tenant_id in two_tenants:
        assert auditdata.collect(db, tenant_id, batches, NOW)[0] == "succeeded"

    def of(tenant_id):
        key = events.tenant_key(db, tenant_id)
        run = store.latest_run(db, tenant_id, "audit_activity")["id"]
        said = [dict(r) for r in db.execute("SELECT key, value FROM metrics WHERE run_id = ? ORDER BY key", (run,))]
        alerts = db.execute("SELECT COUNT(*) FROM audit_alerts WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
        shown = [s.rows for s in report(db, tenant_id, file_activity.KEY).sections]
        with events._open(next((events.root(db) / "activity").glob("*.db")), "activity") as month:
            rows = month.execute("SELECT COUNT(*) FROM activity WHERE tenant = ?", (key,)).fetchone()[0]
        return said, alerts, shown, rows

    told, not_told = (of(t) for t in two_tenants)
    assert told == not_told and told[3]
    assert {e.id for e in held(db, client)} >= {r["Id"] for r in more} and not held(db, two_tenants[1])


def test_what_the_add_on_keeps_is_not_said_twice():
    forward = ex(1, "Set-Mailbox", ANN, ForwardingSmtpAddress="smtp:out@x.example", DeliverToMailboxAndForward="True")
    assert ar.entry(forward) is None and operations.operation(forward)
    both = ex(2, "Set-Mailbox", ANN, ForwardingSmtpAddress="smtp:out@x.example", AuditEnabled="False")
    assert [c.name for c in ar.entry(both).changes] == ["AuditEnabled"]
    assert ar.entry(ex(3, "Set-OrganizationConfig", "x", AuditDisabled="True")) is None
    assert not {o.lower() for o in ar.OPERATIONS} & operations.OPERATIONS.keys() - {
        "set-mailbox",
        "set-organizationconfig",
    }


def test_microsofts_own_are_a_sample_of_twenty_a_day_and_the_same_one_each_time(db, client):
    tell(db, client)
    rows = [ex(n, "Set-Mailbox", f"box{n}", by=SYSTEM, MaxSendSize="35 MB") | {"UserType": 4} for n in range(300)]
    collect(db, client, exchange=rows)
    first = {e.id for e in held(db, client)}
    assert len(first) <= ar.BUCKETS * 2  # an hour ago may have been yesterday
    collect(db, client, exchange=reversed(rows), now=NOW + timedelta(minutes=30))
    assert {e.id for e in held(db, client)} == first


@pytest.mark.parametrize(
    ("who", "kind", "wanted"),
    [(ADMIN, 2, "Person"), (SYSTEM, 2, "Microsoft"), ("app@sharepoint", 0, "Microsoft"), ("ab-12", 6, "App")]
    + [("contoso.onmicrosoft.com/somebody", 2, "Not known"), ("svc@ms.example", 3, "Microsoft")],
)
def test_who_did_it(who, kind, wanted):
    assert ar.entry(ex(1, "Set-CASMailbox", ANN, by=who, PopEnabled="True") | {"UserType": kind}).by == wanted


# -- Switching off ---------------------------------------------------------------------------------------------


def test_switched_off_half_way_nothing_of_it_stays(db, client, monkeypatch):
    tell(db, client)
    real = entries.add

    def add(*args):
        extra_data.stop(db, client, "priya", delete=True)
        return real(*args)

    monkeypatch.setattr(reading.entries, "add", add)
    collect(db, client, exchange=[ex(1, "Set-CASMailbox", ANN, PopEnabled="True")])
    assert not held(db, client)


def test_deleting_it_leaves_the_add_ons_own_records(db, client):
    tell(db, client)
    rows = [ex(1, "Set-CASMailbox", ANN), ex(2, "New-InboxRule", ANN, by=ANN, Name="x")]
    collect(db, client, exchange=rows)
    assert len(held(db, client)) == 1
    extra_data.stop(db, client, "priya", delete=True)
    assert report(db, client, "exchange-admin-log").unavailable == extra_data.OFF
    extra_data_delete.forget(db, client)
    assert not held(db, client) and events.counts(db, client)["activity"] == 1
    assert events.coverage(db, client, "activity:Audit.Exchange").read_to


def test_deleting_what_the_add_on_read_takes_these_too(db, client):
    tell(db, client)
    collect(db, client, exchange=[ex(1, "Set-CASMailbox", ANN)])
    events.delete_activity(db, client)
    assert not held(db, client)


# -- The reports -----------------------------------------------------------------------------------------------

_URL = "https://alpha.sharepoint.com/sites/"


def site(n, operation, where, **more):
    return _sp(n, AT, operation, more.pop("by", ADMIN), SiteUrl=_URL + where, ObjectId=_URL + where, **more)


SITE_ROWS = [
    site(1, "SiteDeleted", "gone"),
    site(2, "AddedToGroup", "group", TargetUserOrGroupName=ANN, EventData="<Group>Owners</Group>"),
    site(3, "AccessRequestCreated", "asked"),
    site(4, "SharingInvitationBlocked", "invite"),
    site(5, "WebMembersCanShareModified", "share"),
    site(6, "DeviceAccessPolicyChanged", "device"),
    site(7, "UnmanagedSyncClientBlocked", "sync"),
    site(8, "HubSiteJoined", "hub"),
    site(9, "ListDeleted", "list"),
    site(10, "List Item Deleted", "item"),
    site(11, "FileVersionsAllRecycled", "versions"),
    site(12, "MigrationJobCompleted", "moved"),
    site(13, "FileSensitivityLabelChanged", "file", SensitivityLabelEventData={
        "SensitivityLabelId": NEW, "OldSensitivityLabelId": OLD}),
    site(14, "SiteSensitivityLabelRemoved", "label"),
    site(15, "UnlockRecord", "record"),
]  # fmt: skip
EXCHANGE_ROWS = [
    ex(20, "New-Mailbox", "new box"),
    ex(21, "Set-Mailbox", "shared box", Type="Shared"),
    ex(22, "Set-Mailbox", "hidden box", HiddenFromAddressListsEnabled="True"),
    ex(23, "Set-Mailbox", "hold box", LitigationHoldEnabled="False"),
    ex(24, "Enable-Mailbox", "archive box", Archive="True"),
    ex(25, "Set-CASMailbox", "pop box", PopEnabled="True"),
    ex(26, "Set-Mailbox", "audit box", AuditEnabled="False"),
    ex(27, "UpdateCalendarDelegation", "diary box"),
    ex(28, "Disable-InboxRule", "rule box"),
    ex(29, "Clear-MobileDevice", "phone box"),
    ex(30, "Set-CalendarProcessing", "room box", AutomateProcessing="AutoAccept"),
    ex(31, "Set-MailboxAutoReplyConfiguration", ANN, AutoReplyState="Enabled"),
    ex(32, "Set-MailboxAutoReplyConfiguration", ANN, by=ANN, AutoReplyState="Enabled"),
    ex(33, "Add-DistributionGroupMember", "all staff", Member=ANN),
    ex(34, "Set-MailContact", "courier"),
    ex(35, "Add-RoleGroupMember", "Organization Management", Member=ANN),
    ex(36, "Set-HostedContentFilterPolicy", "spam", BulkThreshold="9"),
    ex(37, "New-TenantAllowBlockListItems", "sender list", ListType="Sender", Entries="a@b.example"),
    ex(38, "New-OutboundConnector", "relay"),
    ex(39, "Set-RemoteDomain", "remote", AutoForwardEnabled="True"),
    ex(40, "Set-TransportConfig", "transport"),
    ex(41, "New-JournalRule", "journal", Recipient="copy@x.example"),
    ex(42, "Set-SafeLinksPolicy", "refused", TrackClicks="False") | {"ResultStatus": "False"},
    ex(43, "Set-Mailbox", "microsoft box", by=SYSTEM, MaxSendSize="35 MB") | {"UserType": 4},
]
_NAMED = {r["ObjectId"] for r in EXCHANGE_ROWS} - {"refused", "microsoft box", ANN}
CASES = {
    "site-admin": {_URL + r["SiteUrl"].rsplit("/")[-1] for r in SITE_ROWS[:12]},
    "site-admin-sites": {_URL + "gone"},
    "site-admin-groups": {_URL + "group"},
    "site-admin-requests": {_URL + "asked"},
    "site-admin-invitations": {_URL + "invite"},
    "site-admin-sharing": {_URL + "share"},
    "site-admin-access-rules": {_URL + "device"},
    "site-admin-sync": {_URL + "sync"},
    "site-admin-hubs": {_URL + "hub"},
    "site-admin-lists": {_URL + "list"},
    "site-admin-items": {_URL + "item"},
    "site-admin-versions": {_URL + "versions"},
    "site-admin-migrations": {_URL + "moved"},
    "label-changes-files": {_URL + "file"},
    "label-changes-sites": {_URL + "label"},
    "label-changes-records": {_URL + "record"},
    "mailbox-admin-added": {"new box", "shared box"},
    "mailbox-admin-settings": {"hidden box"},
    "mailbox-admin-holds": {"hold box", "archive box"},
    "mailbox-admin-ways-in": {"pop box"},
    "mailbox-admin-auditing": {"audit box"},
    "mailbox-admin-delegates": {"diary box"},
    "mailbox-admin-rules": {"rule box"},
    "mailbox-admin-phones": {"phone box"},
    "mailbox-admin-rooms": {"room box"},
    "mailbox-admin-replies": {ANN},
    "list-admin-lists": {"all staff"},
    "list-admin-contacts": {"courier"},
    "mail-admin": _NAMED,
    "mail-admin-admins": {"Organization Management"},
    "mail-admin-filters": {"spam"},
    "mail-admin-allowed": {"sender list"},
    "mail-admin-connectors": {"relay"},
    "mail-admin-domains": {"remote"},
    "mail-admin-everybody": {"transport"},
    "mail-admin-keeping": {"journal"},
    "mail-admin-failed": {"refused"},
    "mail-admin-microsoft": {"microsoft box"},
}


@pytest.fixture
def read_all(db, client):
    tell(db, client)
    run = store.enqueue_run(db, client, "data_protection")
    store.add_objects(db, run, "sensitivity_label", [(OLD, {"name": "Secret"}), (NEW, {"name": "Public"})])
    store.finish_run(db, run, "succeeded")
    collect(db, client, SITE_ROWS, EXCHANGE_ROWS)
    return client


def test_every_report_here_has_a_case_and_every_part_a_report():
    ours = [e for e in ENTRIES.values() if e.report in MINE]
    assert set(CASES) == {e.key for e in ours} and all(e.staff_only for e in ours)
    asked = {v.rpartition(":")[2] for e in ours for v in e.query.replace("+", " ").split("&") if "part" in v}
    assert len(asked) >= len({op.part for op in ar.OPERATIONS.values()} - {ar.REPLIES})


def test_each_report_finds_its_own(db, read_all):
    wrong = {}
    for key, wanted in CASES.items():
        found = judge(report(db, read_all, ENTRIES[key].report), ENTRIES[key])
        assert not found.problem, (key, found.problem)
        at = next(
            i for i, c in enumerate(found.section.columns) if c in ("On", "Mailbox", "Site or item", "File or site")
        )
        got = {str(found.section.rows[r][at]) for r in found.rows}
        if got != wanted:
            wrong[key] = (got, wanted)
    assert not wrong


def test_the_details_worth_reading_are_there(db, read_all):
    sites, labels = report(db, read_all, "site-admin-log").sections
    assert next(str(r[4]) for r in sites.rows if r[2] == ar.SITE_GROUPS) == f"{ANN}, Owners"
    assert next(r[4:6] for r in labels.rows if r[2] == ar.FILE_LABELS) == ["Secret", "Public"]
    changes = {r[3]: r for r in report(db, read_all, "exchange-admin-log").sections[0].rows}
    assert changes["shared box"][1] == "Mailbox: made shared"
    assert str(changes["spam"][6]) == "BulkThreshold: 9"
    assert str(changes["sender list"][4]) == "a@b.example"
    assert (str(changes["journal"][5]), str(changes["journal"][6])) == ("Recipient", "")


def test_without_a_reading_since_they_were_told_it_says_so(db, two_tenants, client):
    collect(db, client)
    assert report(db, client, "site-admin-log").unavailable == extra_data.OFF
    extra_data.told(db, client, [i.key for i in extra_data.offered(db, client)], "priya")
    db.execute("UPDATE extra_data_told SET told_at = ?", (f"{NOW + timedelta(minutes=1):%Y-%m-%dT%H:%M:%SZ}",))
    assert "next reading" in report(db, client, "site-admin-log").unavailable
    db.execute("DELETE FROM audit_feeds WHERE tenant_id = ?", (two_tenants[1],))
    assert "isn't on" in report(db, two_tenants[1], "site-admin-log").unavailable
    assert data_reports.source_of("site-admin-log").shown(db, store.get_tenant(db, client))


def test_told_before_the_add_on_was_first_read_isnt_a_gap(db, client):
    tell(db, client, days=8)  # two days before the feed started
    collect(db, client, exchange=[ex(1, "Set-CASMailbox", ANN, PopEnabled="True")])
    built = report(db, client, "exchange-admin-log")
    assert "as far back as the add-on was read" in str(built.sections[0])
    assert not [n for n in built.notes if "gaps" in n] and "history" not in built.parts
