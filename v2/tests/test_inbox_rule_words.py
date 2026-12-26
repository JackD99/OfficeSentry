"""What an inbox rule says it looks for: every condition Microsoft documents, and never "All messages" for a rule
that only acts on some."""

from __future__ import annotations

import pytest

from officesentry import store
from officesentry.reports import about
from officesentry.reports.data_reports import DESCRIBED, build
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant

BIN = {"moveToFolder": "f1"}

# From Microsoft's page for each (messageRulePredicates and messageRuleActions in Graph 1.0): what it sends, and what
# somebody should read.
CONDITIONS = [
    ({"sentToMe": True}, "sent to this mailbox"),
    ({"sentOnlyToMe": True}, "sent only to this mailbox"),
    ({"sentCcMe": True}, "copied to this mailbox"),
    ({"sentToOrCcMe": True}, "sent or copied to this mailbox"),
    ({"notSentToMe": True}, "not sent to this mailbox"),
    ({"hasAttachments": True}, "has an attachment"),
    ({"importance": "high"}, "high importance"),
    ({"sensitivity": "confidential"}, "marked confidential"),
    ({"messageActionFlag": "followUp"}, "flagged for follow up"),
    ({"messageActionFlag": "any"}, "flagged for anything"),
    ({"categories": ["Red", "VIP"]}, "category is Red, VIP"),
    ({"headerContains": ["X-Spam"]}, "header has X-Spam"),
    ({"recipientContains": ["sales@"]}, "recipient has sales@"),
    ({"withinSizeRange": {"minimumSize": 100, "maximumSize": 2000}}, "between 100 and 2,000 KB"),
    ({"withinSizeRange": {"minimumSize": 5000, "maximumSize": None}}, "over 5,000 KB"),
    ({"withinSizeRange": {"minimumSize": 0, "maximumSize": 50}}, "under 50 KB"),
    ({"isApprovalRequest": True}, "is an approval request"),
    ({"isAutomaticForward": True}, "was forwarded automatically"),
    ({"isAutomaticReply": True}, "is an automatic reply"),
    ({"isEncrypted": True}, "is encrypted"),
    ({"isMeetingRequest": True}, "is a meeting request"),
    ({"isMeetingResponse": True}, "is a reply to a meeting request"),
    ({"isNonDeliveryReport": True}, "is a failed delivery notice"),
    ({"isPermissionControlled": True}, "has restricted permissions"),
    ({"isReadReceipt": True}, "is a read receipt"),
    ({"isSigned": True}, "is digitally signed"),
    ({"isVoicemail": True}, "is a voicemail"),
    ({"subjectContains": ["invoice"], "sentToMe": True}, "subject has invoice; sent to this mailbox"),
    ({"fromAddresses": [{"emailAddress": {"name": "Old Boss"}}]}, "from Old Boss"),
    ({"fromAddresses": [{"emailAddress": {}}]}, "from somebody we can't name"),
    ({"somethingNew": True}, "Other conditions we can't describe"),
    ({"sentToMe": True, "somethingNew": ["x"]}, "sent to this mailbox; other conditions we can't describe"),
    ({"sentToMe": False, "importance": None, "bodyContains": []}, "All messages"),
    ({}, "All messages"),
]
ACTIONS = [
    ({"copyToFolder": "f1"}, "copy to a folder"),
    ({"assignCategories": ["Red"]}, "give category Red"),
    ({"markImportance": "low"}, "set importance to low"),
    ({"delete": True}, "delete"),
    ({"permanentDelete": True}, "delete for good"),
    ({"markAsRead": True, "stopProcessingRules": True}, "mark as read; stop processing rules"),
    ({"forwardTo": [{"emailAddress": {"name": "Home"}}]}, "forward to Home"),
    ({"somethingNew": True}, "Other actions we can't describe"),
    ({"delete": True, "somethingNew": True}, "delete; other actions we can't describe"),
    ({}, "Nothing"),
]


def _rules(db, tenant_id, *rules):
    """The tables of the report after Microsoft answers with these rules in Ann's mailbox."""
    given = [
        {"id": f"r{n}", "displayName": f"Rule {n}", "isEnabled": True, "sequence": n, "actions": BIN} | r
        for n, r in enumerate(rules)
    ]
    seed_tenant(db, tenant_id, inbox_rules={"u1": given})
    report = build(db, store.get_tenant(db, tenant_id), "inbox-rules")
    return report, {s.title: s for s in report.sections}


def test_a_rule_says_what_it_looks_for(db, two_tenants):
    _, tables = _rules(db, two_tenants[0], *({"conditions": c} for c, _ in CONDITIONS))
    assert [r[3] for r in tables["All inbox rules"].rows] == [words for _, words in CONDITIONS]


def test_a_rule_says_what_it_does(db, two_tenants):
    _, tables = _rules(db, two_tenants[0], *({"actions": a} for a, _ in ACTIONS))
    assert [r[4] for r in tables["All inbox rules"].rows] == [words for _, words in ACTIONS]


@pytest.mark.parametrize(
    ("given", "words"),
    [
        ({"exceptions": {"sentToMe": True}}, "All messages, except if sent to this mailbox"),
        (
            {"conditions": {"subjectContains": ["news"]}, "exceptions": {"hasAttachments": True, "importance": "high"}},
            "subject has news, except if has an attachment or high importance",
        ),
        ({"exceptions": {"somethingNew": True}}, "All messages, except if other conditions we can't describe"),
        ({"exceptions": {}}, "All messages"),
        ({"exceptions": None}, "All messages"),
    ],
)
def test_a_rule_says_what_it_leaves_alone(db, two_tenants, given, words):
    _, tables = _rules(db, two_tenants[0], given)
    assert [r[3] for r in tables["All inbox rules"].rows] == [words]


def test_a_report_says_when_exceptions_were_not_read(db, two_tenants):
    alpha = two_tenants[0]
    report, _ = _rules(db, alpha, {"exceptions": {"sentToMe": True}}, {})
    assert not report.notes
    tenant = store.get_tenant(db, alpha)
    snap = TenantSnapshot(db, tenant)
    del snap.objects("inbox_rules", "inbox_rule")[1]["exceptions"]  # kept as an earlier version read it
    assert "the mail they leave alone isn't known" in build(db, tenant, "inbox-rules", snap=snap).notes[0]


def test_two_clients_rules_are_only_the_same_when_all_of_each_is_known(db, two_tenants):
    """Your other clients: a rule that catches everything isn't the one that only catches mail to its owner."""
    delete = {"displayName": ".", "actions": {"delete": True, "markAsRead": True}}
    found = {}
    for name, conditions in (("all", {}), ("mine", {"sentToMe": True}), ("unknown", {"somethingNew": True})):
        report, tables = _rules(db, two_tenants[0], delete | {"conditions": conditions})
        check = tables["Rules to check"]
        assert check.flags == ["medium"], name  # how risky it is never came from these words
        found[name] = about._marks("inbox-rules", check, check.rows[0], {})
    assert found["all"] and found["mine"] and found["all"] != found["mine"]
    assert not found["unknown"]


def test_every_condition_and_action_microsoft_documents_has_words():
    documented = {k for c, _ in CONDITIONS for k in c} | {k for a, _ in ACTIONS for k in a}
    documented |= {"bodyContains", "bodyOrSubjectContains", "senderContains", "sentToAddresses", "redirectTo"}
    documented |= {"forwardAsAttachmentTo", "moveToFolder"}
    assert documented - {"somethingNew"} == DESCRIBED
