"""What's kept of the email settings read since 2.29, and what never is: Exchange and Graph are simulated at the HTTP
level and every collector runs through the worker."""

import contextlib
import copy
import json
import zlib
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import store
from officesentry.collectors import mail_flow, mail_policies
from officesentry.collectors.distribution_lists import CONTACTS_KEPT
from officesentry.exchange import READ_ONLY_CMDLETS
from officesentry.usage import COLLECTOR as USAGE
from tests import exchangedata as xd
from tests import graphdata as gd
from tests import mailpoliciesdata as mp
from tests import seed
from tests.test_exchange_reports import _collect

GONE = "S-1-5-21-1111111111-2222222222-3333333333-1234"
REFUSED = (403, {"error": {"code": "UnauthorizedAccess", "message": "Not allowed"}})
FAILED = (400, {"error": {"code": "BadRequest", "message": "Something else"}})


@pytest.fixture
def alpha(two_tenants, monkeypatch):
    monkeypatch.setattr(seed, "PAGE", 1000)  # as Exchange does: some lists here are thousands long
    return two_tenants[0]


def answers(**changed) -> dict:
    """Exchange's usual answers, with some changed: ``Get_Mailbox=[...]`` for Get-Mailbox."""
    return copy.copy(gd.EXCHANGE) | {k.replace("_", "-", 1).replace("__", " -"): v for k, v in changed.items()}


def boxes(**extra) -> list[dict]:
    ann, info = copy.deepcopy(gd.EXCHANGE["Get-Mailbox"])
    return [ann | {"RetainDeletedItemsFor": "14.00:00:00"} | extra, info]


def rows(db, tenant, key, kind, exchange=None, **kwargs) -> dict[str, dict]:
    run, status = _collect(db, tenant, key, exchange=exchange, **kwargs)
    assert status in ("succeeded", "partial"), error_of(db, run)
    return {r["_id"]: r for r in store.run_objects(db, run, kind)}


def error_of(db, run: int) -> str:
    return db.execute("SELECT error FROM runs WHERE id = ?", (run,)).fetchone()["error"]


def everything_stored(db) -> str:
    """Every value in the database as text, unpacked where it's packed."""
    out = []
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        for row in db.execute(f'SELECT * FROM "{table}"'):  # noqa: S608 (names from the schema itself)
            for value in row:
                if isinstance(value, bytes):
                    for skip in (0, 1):  # a pack starts with a byte naming its format
                        with contextlib.suppress(zlib.error):
                            value = zlib.decompress(value[skip:])
                            break
                    value = value.decode("utf-8", "replace")
                out.append(str(value))
    return "\n".join(out)


def test_what_a_custom_field_says_and_why_tidying_was_paused_are_never_stored(db, alpha):
    found = rows(
        db,
        alpha,
        "mailboxes",
        "mailbox",
        answers(
            Get_Mailbox=boxes(
                CustomAttribute3=mp.BIRTHDAY,
                CustomAttribute15="x",
                CustomAttribute4="",
                RetentionHoldEnabled=True,
                RetentionComment=mp.COMMENT,
                MailTip="<html><body>Orders are answered <b>within a day</b></body></html>",
            )
        ),
    )
    ann = found["u1"]
    assert ann["CustomFieldsUsed"] == [3, 15] and ann["RetentionCommentGiven"] is True
    assert ann["RetentionHoldEnabled"] is True and ann["MailTip"] == "Orders are answered within a day"
    stored = everything_stored(db)
    assert "Orders are answered" in stored  # the search does see inside what's stored
    assert mp.BIRTHDAY not in stored and mp.COMMENT not in stored


def test_only_what_is_set_is_kept_of_a_mailbox(db, alpha):
    ordinary = {
        "ModerationEnabled": False,
        "ModeratedBy": [],
        "LitigationHoldDuration": "Unlimited",
        "SingleItemRecoveryEnabled": True,
        "RetentionPolicy": "",
        "EmailAddresses": ["SMTP:ann@x.com", "X500:/o=First", "SPO:SPO_1@SPO_2", "smtp:Ann@x.mail.onmicrosoft.com"],
        "DefaultAuditSet": ["Admin", "Delegate", "Owner"],
        "AuditOwner": ["Send"],
    }
    new = {"RetainDeletedItemsFor", "SingleItemRecoveryEnabled"}
    found = rows(db, alpha, "mailboxes", "mailbox", answers(Get_Mailbox=boxes(**ordinary)))["u1"]
    before = rows(db, alpha, "mailboxes", "mailbox", answers(Get_Mailbox=boxes()))["u1"]
    assert found.keys() - before.keys() == {"SingleItemRecoveryEnabled"} and new <= found.keys()

    changed = {
        "SingleItemRecoveryEnabled": False,
        "LitigationHoldDuration": "365.00:00:00",
        "EmailAddresses": ["SMTP:ann@x.com", "smtp:Sales@x.com", "smtp:a.old@x.com"],
        "DefaultAuditSet": ["Admin", "Delegate"],
        "AuditOwner": ["UpdateInboxRules", "HardDelete"],
    }
    found = rows(db, alpha, "mailboxes", "mailbox", answers(Get_Mailbox=boxes(**changed)))["u1"]
    assert found["SingleItemRecoveryEnabled"] is False and found["LitigationHoldDuration"] == "365.00:00:00"
    assert found["OtherAddresses"] == ["a.old@x.com", "sales@x.com"]
    assert found["AuditChosen"] == {"Owner": ["HardDelete", "UpdateInboxRules"]}


def test_access_left_with_deleted_accounts_is_kept_apart(db, alpha):
    held = {"User": GONE, "AccessRights": ["FullAccess"], "IsInherited": False}
    exchange = answers(
        Get_MailboxPermission=gd.EXCHANGE["Get-MailboxPermission"]
        | {"g-u7": [*gd.EXCHANGE["Get-MailboxPermission"]["g-u7"], held, held | {"IsInherited": True}]},
        Get_RecipientPermission=[
            *gd.EXCHANGE["Get-RecipientPermission"],
            {"Identity": "Info", "Trustee": GONE, "AccessRights": ["SendAs"]},
        ],
    )
    run, _ = _collect(db, alpha, "mailboxes", exchange=exchange)
    left = {r["_id"]: r for r in store.run_objects(db, run, "mailbox_permission_deleted")}
    assert sorted((r["mailbox"], r["account"], r["rights"][0]) for r in left.values()) == [
        ("Info", GONE, "SendAs"),
        ("info@x.com", GONE, "FullAccess"),
    ]
    # Nobody's count of who has access moves.
    assert GONE not in json.dumps(
        [store.run_objects(db, run, "mailbox_permission"), store.run_objects(db, run, "send_as")]
    )

    # A mailbox that couldn't be read this time keeps what was found before.
    refused = {"g-u7": FAILED, "g-u1": []}
    exchange["Get-MailboxPermission"] = lambda p: refused[p["Identity"]]
    again = rows(db, alpha, "mailboxes", "mailbox_permission_deleted", exchange)
    assert set(again) == set(left)


def test_deleted_and_inactive_mailboxes(db, alpha):
    def gone(guid, name, **more):
        return {
            "ExchangeGuid": guid,
            "DisplayName": name,
            "PrimarySmtpAddress": f"{name.lower()}@x.com",
            "RecipientTypeDetails": "UserMailbox",
            "WhenSoftDeleted": "2026-10-01T09:00:00Z",
            "Notes": "private",
            **more,
        }

    exchange = answers(
        Get_Mailbox__SoftDeletedMailbox=[gone("g1", "Bea"), gone("g2", "Cy"), gone("g3", "Di", IsInactiveMailbox=True)],
        Get_Mailbox__InactiveMailboxOnly=[gone("g2", "Cy", LitigationHoldEnabled=True)],
    )
    run, _ = _collect(db, alpha, "mailboxes", exchange=exchange)
    deleted, inactive = (store.run_objects(db, run, k) for k in ("deleted_mailbox", "inactive_mailbox"))
    # One a hold keeps doesn't run out in 30 days, so it's never among those about to go.
    assert [m["DisplayName"] for m in deleted] == ["Bea"] and [m["DisplayName"] for m in inactive] == ["Cy"]
    assert "Notes" not in deleted[0]
    assert len(store.run_objects(db, run, "mailbox")) == 2

    run, status = _collect(db, alpha, "mailboxes", exchange=exchange | {"Get-Mailbox -SoftDeletedMailbox": REFUSED})
    (state,) = store.run_objects(db, run, "gone_mailbox_status")
    assert state["read"] == {"inactive_mailbox": True, "deleted_mailbox": False} and status == "succeeded"


def test_settings_for_the_whole_organisation_say_what_exchange_said(db, alpha):
    exchange = answers(
        Get_OrganizationConfig=[{"AuditDisabled": False, "RejectDirectSend": True, "MessageRecallEnabled": None}],
        Get_HostedOutboundSpamFilterPolicy=[{"Name": "Default", "RecipientLimitPerDay": 0, "BccSuspicious": ["a@b.c"]}],
        Get_RemoteDomain=[{"Name": "Partner", "DomainName": "p.example", "AllowedOOFType": "None"}],
    )
    run, _ = _collect(db, alpha, "mailboxes", exchange=exchange)
    (org,) = store.run_objects(db, run, "mail_settings")
    assert org["RejectDirectSend"] is True and org["MessageRecallEnabled"] is None
    assert "CustomerLockboxEnabled" not in org  # not said, which isn't off
    (policy,), (domain,) = (store.run_objects(db, run, k) for k in ("outbound_spam_policy", "remote_domain"))
    assert policy["RecipientLimitPerDay"] == 0 and "NotifyOutboundSpam" not in policy
    assert domain["AllowedOOFType"] == "None" and "TNEFEnabled" not in domain


def test_archive_sizes_and_locked_mailboxes(db, alpha):
    asked = []

    def sizes(params):
        asked.append(params)
        return [{"TotalItemSize": "1 GB (1,073,741,824 bytes)", "ItemCount": 10, "IsQuarantined": True}]

    exchange = answers(Get_Mailbox=boxes(ArchiveStatus="Active"), Get_MailboxStatistics=sizes)
    exchange["Get-MailboxStatistics -Archive"] = lambda p: (
        asked.append(p) or [{"TotalItemSize": "5 GB (5,368,709,120 bytes)", "ItemCount": 7}]
    )
    _collect(db, alpha, "mailboxes", exchange=exchange)
    run, _ = _collect(db, alpha, "mailbox_usage", exchange=exchange)
    (archive,) = store.run_objects(db, run, "archive_size")
    assert (archive["_id"], archive["totalBytes"], archive["itemCount"]) == ("u1", 5 * 1024**3, 7)
    assert sum(p.get("Archive") is True for p in asked) == 1  # only the mailbox that has one
    assert all(m["locked"] is True for m in store.run_objects(db, run, "mailbox_size"))

    exchange["Get-MailboxStatistics -Archive"] = REFUSED
    run, status = _collect(db, alpha, "mailbox_usage", exchange=exchange)
    assert status == "partial" and "archive size of 1 mailbox" in error_of(db, run)
    assert store.run_objects(db, run, "archive_size")[0]["itemCount"] == 7  # what was read before


def test_time_zone_and_language_without_working_hours(db, alpha):
    _collect(db, alpha, "mailboxes")
    found = rows(db, alpha, "auto_replies", "mailbox_region")
    assert found["u1"]["timeZone"] == "GMT Standard Time" and found["u1"]["locale"] == "en-GB"
    assert len(found) == 2
    assert xd.WORKING_FROM not in everything_stored(db)
    # A mailbox that didn't answer this time keeps the last.
    again = rows(db, alpha, "auto_replies", "mailbox_region", auto_replies={"u7": xd.auto_reply()})
    assert again.keys() == found.keys()


def test_the_address_book(db, alpha):
    def outside(name, kind="MailContact"):
        return {
            "Guid": name,
            "DisplayName": name,
            "ExternalEmailAddress": f"SMTP:{name}@Other.example",
            "RecipientTypeDetails": kind,
            "Phone": "+44 7700 900123",
        }

    room_list = {"Guid": "rl", "DisplayName": "Leeds", "RecipientTypeDetails": "RoomList"}
    exchange = answers(
        Get_DistributionGroup=[*xd.EXCHANGE["Get-DistributionGroup"], room_list],
        Get_DistributionGroupMember=xd.EXCHANGE["Get-DistributionGroupMember"]
        | {"rl": [{"DisplayName": "Room 1", "PrimarySmtpAddress": "room1@x.com"}]},
        Get_DynamicDistributionGroup=[
            {
                "Guid": "dy",
                "DisplayName": "Everyone in Sales",
                "RecipientFilter": "(Department -eq 'Sales')" + " " * 2000,
            }
        ],
        Get_MailContact=[outside("Cat")],
        Get_MailUser=[outside("Dan", "MailUser"), outside("Eve", "GuestMailUser")],
    )
    run, _ = _collect(db, alpha, "distribution_lists", exchange=exchange)
    (rooms,) = [r for r in store.run_objects(db, run, "room_list") if r["_id"] == "rl"]
    assert rooms["name"] == "Leeds" and rooms["rooms"] == [{"name": "Room 1", "address": "room1@x.com"}]
    assert "Leeds" not in {g["DisplayName"] for g in store.run_objects(db, run, "distribution_list")}
    (dynamic,) = store.run_objects(db, run, "dynamic_list")
    assert dynamic["RecipientFilter"].startswith("(Department") and len(dynamic["RecipientFilter"]) == 1000
    contacts = store.run_objects(db, run, "mail_contact")
    assert sorted(c["ExternalEmailAddress"] for c in contacts) == ["cat@other.example", "dan@other.example"]
    assert not any("Phone" in c for c in contacts)

    many = [outside(f"c{n}") for n in range(CONTACTS_KEPT + 1)]
    exchange |= {"Get-MailContact": many, "Get-DynamicDistributionGroup": REFUSED}
    run, _ = _collect(db, alpha, "distribution_lists", exchange=exchange)
    (state,) = store.run_objects(db, run, "address_book_status")
    assert state["cut"] == {"mail_contact": CONTACTS_KEPT + 2} and state["read"]["dynamic_list"] is False
    assert len(store.run_objects(db, run, "mail_contact")) == CONTACTS_KEPT


def test_microsofts_daily_counts(db, alpha):
    now = datetime.now(UTC)
    asked = []

    def flow(params):
        asked.append(params)
        return mp.flow_status(mp.FLOW_DAY)(params)

    hit = {"Date": (now - timedelta(days=3)).strftime("%Y-%m-%dT00:00:00"), "TransportRule": "Add a warning"}
    exchange = answers(
        Get_MailFlowStatusReport=flow,
        Get_MailTrafficPolicyReport=[
            hit | {"Direction": "Inbound", "MessageCount": 4, "Domain": "x.com"},
            hit | {"Direction": "Outbound", "MessageCount": 2, "Domain": "x.com"},
            hit | {"TransportRule": None, "DlpPolicy": "Cards", "MessageCount": 9},
        ],
    )
    run, _ = _collect(db, alpha, "mail_flow", exchange=exchange)
    (day,) = store.run_objects(db, run, "mail_flow_day")
    assert day["counts"] == [["Inbound", "EdgeBlockSpam", 40], ["Inbound", "GoodMail", 120]]
    assert len(asked) == 4 and all(a["EndDate"] < b["StartDate"] for a, b in zip(asked, asked[1:], strict=False))
    (rule,) = store.run_objects(db, run, "mail_rule_hit_day")
    assert (rule["rule"], rule["messages"]) == ("Add a warning", 6)

    run, _ = _collect(db, alpha, "mail_flow", exchange=exchange | {"Get-MailTrafficPolicyReport": REFUSED})
    (state,) = store.run_objects(db, run, "mail_history_status")
    assert state["read"] == {"mail_flow_day": True, "mail_rule_hit_day": False}
    assert store.run_objects(db, run, "mail_rule_hit_day") == []


def test_when_shared_mailboxes_were_last_used(db, alpha):
    _collect(db, alpha, "mailboxes")
    found = rows(db, alpha, USAGE, "shared_mailbox_usage")
    assert set(found) == {"u7"} and found["u7"]["lastActivity"] is None  # Ann's own is in the other reports


def test_each_policy_command_is_allowed_and_keeps_only_its_fields(db, alpha):
    assert {p.cmdlet for p in mail_policies.PARTS} <= READ_ONLY_CMDLETS
    assert all(c.startswith("Get-") for c in READ_ONLY_CMDLETS)
    run, status = _collect(db, alpha, "mail_policies")
    assert status == "succeeded"
    (state,) = store.run_objects(db, run, mail_policies.STATUS)
    assert set(state["parts"]) == set(mail_policies.KINDS) and set(state["parts"].values()) == {"read"}
    (key,) = store.run_objects(db, run, "dkim_key")
    assert key["_id"] == "x.com" and key["Selector1KeySize"] == 1024
    assert mp.PUBLIC_KEY not in everything_stored(db)


def test_a_policy_nobody_could_read_is_never_an_empty_one(db, alpha):
    exchange = answers(Get_JournalRule=REFUSED, Get_ArcConfig=FAILED)
    run, status = _collect(db, alpha, "mail_policies", exchange=exchange)
    (state,) = store.run_objects(db, run, mail_policies.STATUS)
    assert (state["parts"]["journal_rule"], state["parts"]["trusted_sealer"]) == ("refused", "failed")
    # A refusal would be there every night, so only the failure is worth a warning.
    assert status == "partial" and error_of(db, run) == "Couldn't read Get-ArcConfig: Something else"

    everything = exchange | {p.cmdlet: REFUSED for p in mail_policies.PARTS}
    run, status = _collect(db, alpha, "mail_policies", exchange=everything)
    assert status == "failed" and "Global Reader" in error_of(db, run)


def test_long_lists_are_cut_and_say_so(db, alpha, monkeypatch):
    monkeypatch.setattr(mail_policies, "ITEMS", 2)
    many = [{"Name": f"r{n}", "Enabled": True} for n in range(mail_policies.LIMIT + 1)]
    ips = [{"Name": "Default", "IPAllowList": ["192.0.2.1", "192.0.2.2", "192.0.2.3"]}]
    run, _ = _collect(
        db,
        alpha,
        "mail_policies",
        exchange=answers(Get_JournalRule=many, Get_HostedConnectionFilterPolicy=ips),
    )
    (state,) = store.run_objects(db, run, mail_policies.STATUS)
    assert state["cut"] == {"journal_rule": mail_policies.LIMIT + 1}
    assert len(store.run_objects(db, run, "journal_rule")) == mail_policies.LIMIT
    (ip,) = store.run_objects(db, run, "connection_filter")
    assert len(ip["IPAllowList"]) == 2 and ip["IPAllowListCount"] == 3


def test_a_refused_release_is_kept_like_any_other_request(db, alpha):
    found = rows(db, alpha, "quarantine", "quarantine_message")
    (refused,) = [m for m in found.values() if m["state"] == "denied"]
    assert refused["recipients"] == ["ann@x.com"] and "Private subject" not in json.dumps(list(found.values()))


def test_the_daily_counts_are_asked_for_in_pieces_microsoft_wont_cut():
    assert mail_flow.REPORT_PIECE * 3 * 6 < 1000  # days, directions and event types: one row each


def _not_found(what: str) -> tuple[int, dict]:
    message = (
        "Ex6F9304|Microsoft.Exchange.Configuration.Tasks.ManagementObjectNotFoundException|The operation couldn't be "
        f"performed because object '{what}' couldn't be found on 'DC1.EURP001.PROD.OUTLOOK.COM'."
    )
    return 404, {"error": {"code": "NotFound", "message": "", "details": [{"message": message}]}}


UNIT = "OU=x.onmicrosoft.com,OU=Microsoft Exchange Hosted Organizations,DC=EURP001,DC=PROD,DC=OUTLOOK,DC=COM"


def test_a_client_without_an_app_access_policy_was_still_read(db, alpha):
    """Exchange answers with an error when there are none, instead of an empty list."""
    run, status = _collect(
        db, alpha, "mail_policies", exchange=answers(Get_ApplicationAccessPolicy=_not_found(UNIT + "\\*"))
    )
    [told] = store.run_objects(db, run, "mail_policies_status")
    assert status == "succeeded" and told["parts"]["app_mailbox_scope"] == "read"
    assert not store.run_objects(db, run, "app_mailbox_scope")


@pytest.mark.parametrize(
    "command, answer",
    [
        ("Get_ApplicationAccessPolicy", _not_found(UNIT + "\\Payroll")),  # one thing missing isn't none at all
        ("Get_ApplicationAccessPolicy", _not_found("CN=Somebody")),
        ("Get_ApplicationAccessPolicy", FAILED),
        ("Get_OwaMailboxPolicy", _not_found(UNIT + "\\*")),  # every client has one of these
    ],
)
def test_any_other_error_is_still_a_failed_read(db, alpha, command, answer):
    _, status = _collect(db, alpha, "mail_policies", exchange=answers(**{command: answer}))
    assert status == "partial"
