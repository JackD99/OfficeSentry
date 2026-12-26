"""What the audit log add-on stores of each record: the fields and settings its reports use, and only the names of
the rest (``operations.stored``)."""

import json
import logging
import sqlite3
import zlib
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import events
from officesentry.auditlog import ledger, operations
from officesentry.reports.file_activity import KEY
from tests.auditdata import _ex, _params, _sp, addon_on, collect, iso
from tests.conftest import login, make_user

MARK = "zq-marked-7731"
NOW = datetime.now(UTC).replace(second=0, microsecond=0)
AT = (NOW - timedelta(hours=1)).replace(tzinfo=None)


def _marked(record: dict) -> dict:
    """The record with the mark everywhere a report has no use for: other settings, their old and new values, other
    fields, and other fields inside the ones that are kept."""
    pairs = [
        {"Name": "MailTip", "Value": MARK},
        {"Name": "SomethingNew", "NewValue": MARK, "OldValue": MARK},
        {"Name": f"{MARK}!", "Value": "x"},
        {"Name": "Identity", "Value": {"Inner": MARK}},
        MARK,
    ]
    odd = {"Id": "f1", "Path": "\\Inbox", "Subject": MARK, "Attachments": MARK, "SomethingNew": {"Inner": MARK}}
    return {
        **record,
        "Parameters": [*record.get("Parameters", []), *pairs],
        "ModifiedProperties": pairs,
        "OperationProperties": [*record.get("OperationProperties", []), *pairs],
        "EventData": f"<Note>{MARK}</Note>",
        "SomethingNew": {"Inner": [MARK]},
        "Subject": MARK,
        "ContactEmail1DisplayName": MARK,
        "Scope": {"Inner": MARK},  # a plain field that came back as something else
        "Item": {**odd, "ParentFolder": odd},
        "AffectedItems": [odd, MARK],
        "Folders": [{**odd, "FolderItems": [{**odd, "InternetMessageId": "<1@contoso.com>"}]}],
        "AppAccessContext": {"ClientAppName": "Outlook", "SomethingNew": MARK},
    }


def _one_of_each() -> dict[str, list[dict]]:
    found: dict[str, list[dict]] = {"Audit.SharePoint": [], "Audit.Exchange": []}
    for n, op in enumerate(o for o in operations.OPERATIONS.values() if not o.counted):
        if op.group in ("files", "sharing"):
            record = _sp(n, AT, op.name, "jo@contoso.com")
            found["Audit.SharePoint"].append(_marked(record))
            continue
        settings = {"Set-Mailbox": {"ForwardingSmtpAddress": "smtp:out@mailbox.example"}}
        settings["Set-OrganizationConfig"] = {"AuditDisabled": "True"}
        record = _ex(
            n,
            AT,
            op.name,
            "admin@contoso.com",
            LogonType=1,
            MailboxOwnerUPN="ceo@contoso.com",
            Parameters=_params(**settings.get(op.name, {})),
        )
        if op.name == "UpdateInboxRules":
            actions = [{"ActionType": "Forward", "Recipients": ["out@mailbox.example"], "Reply": MARK}]
            record["OperationProperties"] = _params(RuleActions=json.dumps(actions), RuleCondition=MARK)
        found["Audit.Exchange"].append(_marked(record))
    return found


def _everything_in(folder) -> str:
    """Every value in every database under a folder, unpacked."""
    out = []
    for path in folder.rglob("*"):
        if not path.is_file() or path.read_bytes()[:15] != b"SQLite format 3":
            continue
        db = sqlite3.connect(path)
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            for row in db.execute(f'SELECT * FROM "{table}"'):
                for value in row:
                    if isinstance(value, bytes):
                        try:
                            value = zlib.decompress(value)
                        except zlib.error:
                            pass
                        value = value.decode("utf-8", "replace")
                    out.append(str(value))
        db.close()
    return "\n".join(out)


def test_only_the_listed_fields_and_settings_are_stored(client, db, vault, cfg, two_tenants, caplog):
    caplog.set_level(logging.DEBUG)
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(NOW - timedelta(hours=3)))
    records = _one_of_each()
    made = NOW - timedelta(minutes=30)
    batches = {kind: [(made, found)] for kind, found in records.items()}
    assert MARK in json.dumps(records)
    assert collect(db, alpha, batches, NOW)[0] == "succeeded"
    db.commit()

    kept = list(events.activity_between(db, alpha, NOW - timedelta(days=1), NOW, records=True))
    assert len(kept) == sum(len(found) for found in records.values())  # one of every operation got in
    stored = _everything_in(cfg.data_dir)
    assert "out@mailbox.example" in stored and "EventData" in stored  # it was unpacked, and the names are there
    assert MARK not in stored
    assert MARK not in caplog.text

    make_user(db, "admin")
    login(client, "admin")
    for page in (f"/tenants/{alpha}/data/{KEY}", f"/tenants/{alpha}/data/{KEY}.csv"):
        resp = client.get(page)
        assert resp.status_code == 200 and MARK not in resp.get_data(as_text=True)


def test_what_a_record_changed_is_kept_by_name():
    record = _ex(
        1, AT, "Set-Mailbox", "a@contoso.com", Parameters=_params(ForwardingAddress="Sam", MailTip="Away"), New="x"
    )
    kept = operations.stored(record)
    assert kept["Parameters"] == [
        {"Name": "ForwardingAddress", "Value": "Sam"},
        {"Name": "MailTip", "NotKept": True},
    ]
    assert kept["NotKept"] == ["New"]
    assert operations.stored(kept) == kept  # storing it again changes nothing


def test_forwarding_to_something_unreadable_still_counts_as_forwarding():
    pairs = [{"Name": "ForwardingAddress", "Value": {"Inner": "Sam"}}]
    record = _ex(1, AT, "Set-Mailbox", "a@contoso.com", Parameters=pairs)
    op = operations.operation(record)
    assert operations.attention(record, op) == operations.FORWARDING_SET
    assert operations.summary(record, op) == "ForwardingAddress (not shown)"
    assert operations.sends_to(record) == [""]  # it could be anywhere, so the alert goes at once


@pytest.mark.parametrize(
    ("name", "settings", "summary"),
    [
        ("Set-AdminAuditLogConfig", {"UnifiedAuditLogIngestionEnabled": "False", "Other": "x"},
         "other changed; unifiedauditlogingestionenabled False"),
        ("Set-OrganizationConfig", {"AuditDisabled": "True", "Identity": "Contoso"}, "auditdisabled True"),
    ],
)  # fmt: skip
def test_audit_settings_show_the_values_that_matter(name, settings, summary):
    record = _ex(1, AT, name, "a@contoso.com", Parameters=_params(**settings))
    assert operations.summary(record, operations.operation(record)) == summary


def test_an_outlook_rule_says_what_it_does():
    def said(actions):
        record = _ex(1, AT, "UpdateInboxRules", "a@contoso.com", OperationProperties=_params(RuleActions=actions))
        return operations.summary(record, operations.operation(record))

    assert said('[{"ActionType": "Forward", "Recipients": ["b@x.example"], "Template": "Hello"}]') == (
        '[{"ActionType":"Forward","Recipients":["b@x.example"]}]'
    )
    assert said("[forward to") == "What it does couldn't be read"


def test_a_rule_is_still_judged_on_its_words(db, vault, two_tenants):
    """The words it looks for decide how soon someone hears of it, though they aren't stored."""
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(NOW - timedelta(hours=3)))
    rules = [
        _ex(n, AT, "New-InboxRule", f"user{n}@contoso.com", ObjectId=f"user{n}\\Tidy",
            Parameters=_params(Name="Tidy", DeleteMessage="True", **words))
        for n, words in ((1, {"SubjectContainsWords": "invoice"}), (2, {}))
    ]  # fmt: skip
    assert collect(db, alpha, {"Audit.Exchange": [(NOW - timedelta(minutes=30), rules)]}, NOW)[0] == "succeeded"
    severity = {r["actor"]: r["severity"] for r in ledger.waiting(db, alpha)}
    assert severity == {"user1@contoso.com": "high", "user2@contoso.com": "medium"}
    kept = events.activity_between(db, alpha, NOW - timedelta(days=1), NOW, records=True)
    assert "invoice" not in json.dumps([a.record for a in kept])
