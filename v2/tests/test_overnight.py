"""What was noticed overnight (officesentry/overnight.py): a change between two nights is in the reports that ask for it
and in no other, and what Microsoft didn't answer for some night is never called gone, or new the night after."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import data_protection as dp
from officesentry import state_history, state_steps, store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge

OURS = [e for e in ENTRIES.values() if e.report.startswith("night-")]


def iso(days_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def nights(db, two_tenants):
    """Stores what each night read, as the worker does, and gives an entry's rows."""

    class Nights:
        tenant_id = two_tenants[0]

        def read(self, collector, days_ago, status="succeeded", recorded=True, tenant=None, **kinds):
            run = store.enqueue_run(db, tenant or self.tenant_id, collector)
            for kind, objects in kinds.items():
                store.add_objects(db, run, kind, list(objects.items()))
            store.finish_run(db, run, status)
            db.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (iso(days_ago), run))
            if recorded:
                state_history.record_finished(db, run)
            return run

        def report(self, key, tenant=None):
            found = data_reports.build(
                db,
                store.get_tenant(db, tenant or self.tenant_id),
                key,
                datetime.now(UTC),
                opens=data_reports.everything,
            )
            assert not found.failed, key
            return found

        def rows(self, key, tenant=None):
            found = judge(self.report(ENTRIES[key].report, tenant), ENTRIES[key])
            return [] if found.problem else [found.section.rows[r] for r in found.rows]

    return Nights()


# -- Every question -------------------------------------------------------------------------------


def _box(name, kind="UserMailbox", **more):
    return {
        "PrimarySmtpAddress": f"{name}@x.com", "RecipientTypeDetails": kind, "LitigationHoldEnabled": False,
        "InPlaceHolds": [], "ArchiveStatus": "None", "GrantSendOnBehalfTo": [],
    } | more  # fmt: skip


def _boxes(names, **changed):
    return {n: _box(n, **changed.get(n, {})) for n in names}


def _rule(box, name, actions, on=True):
    return {"mailboxId": box, "mailbox": f"{box}@x.com", "displayName": name, "isEnabled": on, "actions": actions}


def _to(address):
    return {"forwardTo": [{"emailAddress": {"address": address}}]}


def _site(name, admins=("ann@x.com",), guests=(), outside=False):
    return {
        "name": name, "url": f"https://x/{name}", "userList": True, "libraryAccess": True, "externalSharing": outside,
        "admins": [{"upn": a} for a in admins], "guests": list(guests), "access": [], "group": None,
    }  # fmt: skip


def _team(name, channels=(), apps=()):
    return {
        "displayName": name,
        "channels": [{"id": c, "name": c} for c in channels],
        "apps": [{"appId": a, "name": a} for a in apps],
    }


def _pc(name, compliance="compliant", encrypted=True):
    return {"deviceName": name, "complianceState": compliance, "isEncrypted": encrypted, "operatingSystem": "Windows"}


def _files(**kinds):
    return {name: {"name": name, "site": "Sales", "exposure": exposure} for name, exposure in kinds.items()}


def _policy(name, settings=None, who="all_devices"):
    return {"name": name, "settings": settings or {}, "assignments": [{"kind": who, "groupId": None}]}


def _mfa(name, methods):
    return {"userPrincipalName": f"{name}@x.com", "userType": "member", "isMfaCapable": bool(methods),
            "methodsRegistered": methods}  # fmt: skip


READ = {"available": True, "complete": True, "state": "read"}
MAIL_PARTS = {"s": {"parts": dict.fromkeys(("anti_spam", "rules", "connectors"), "read")}}
LIST_PARTS = {"s": {"parts": dict.fromkeys(("list_sender", "list_url"), "read")}}
DATA_PARTS = {"s": {"parts": dict.fromkeys(("dlp_policies", "labels", "retention_rules"), "read")}}
APP, PHONE = "microsoftAuthenticatorPush", "mobilePhone"
CHECKED = {"c": {"checkedAt": dict.fromkeys("abcdefg", "2026-01-01T00:00:00Z")}}
SPAM = {"kind": "anti_spam", "Name": "Default", "BulkThreshold": 7, "AllowedSenders": ["old@y.com"]}
DNS = {"mx": ["a.mx"], "spf": "v=spf1 -all", "dmarc": "p=none", "dkim": {"s1": True}, "failed": [], "errors": []}
NAME = {"outcome": "read", "registrar": "One", "nameServers": ["ns1"], "expires": "2027-01-01"}

# What two nights held, by data source.
FIRST = {
    "mailboxes": {
        "accepted_domain": {"x.com": {"DomainName": "x.com"}},
        "mailbox": _boxes(
            ["same", "out", "in", "stop", "gone", "type", "held", "free", "archive", "behalf"],
            stop={"ForwardingSmtpAddress": "smtp:z@x.com"}, free={"LitigationHoldEnabled": True},
        ),
        "cas_mailbox": {n: {"PrimarySmtpAddress": f"{n}@x.com", "PopEnabled": n == "off"} for n in ("on", "off")},
        "mailbox_permission": {"a|old": {"mailboxId": "a", "mailbox": "a@x.com", "User": "old"}},
        "mailbox_permission_coverage": CHECKED,
        "send_as": {},
    },
    "inbox_rules": {
        "inbox_rule_coverage": CHECKED,
        "inbox_rule": {
            "a:1": _rule("a", "Same", _to("b@x.com")), "a:2": _rule("a", "Changed", _to("b@x.com")),
            "a:3": _rule("a", "Gone", _to("b@x.com")),
        },
    },
    "mobile_devices": {"mobile_device": {
        n: {"mailbox": "a@x.com", "DeviceModel": n, "DeviceAccessState": "Allowed"} for n in ("same", "gone", "blocked")
    }},
    "distribution_lists": {"distribution_list": {
        "l1": {"DisplayName": "Staff", "members": [{"address": "old"}], "ManagedBy": ["ann"],
               "RequireSenderAuthenticationEnabled": True},
        "l2": {"DisplayName": "Gone", "members": [], "ManagedBy": []},
    }},
    "mail_protection": {
        "mail_protection_status": MAIL_PARTS, "protection_policy": {"anti_spam:Default": SPAM},
        "transport_rule": {"r": {"Name": "Tag", "PrependSubject": "[A]"}}, "connector": {},
    },
    "email_threats": {"email_threats_status": LIST_PARTS, "filter_allow": {}},
    "domain_health": {"domain": {n: DNS for n in ("same.com", "mx.com", "spf.com", "dmarc.com", "dkim.com")}},
    "shared_files": {
        "scan_status": {"s": READ},
        "shared_item": _files(kept="anyone", anyone="anyone", outside="external", staff=None),
    },
    "site_access": {
        "access_status": {"s": READ},
        "site": {n: _site(n, guests=["old@y.com"], outside=n == "closed") for n in ("same", "gone", "open", "closed")},
    },
    "teams": {"team": {"t1": _team("Same", ["old"], ["oldapp"]), "t2": _team("Gone")}},
    "tenant_policies": {"sharepoint_settings": {"sharepoint": {
        "sharingCapability": "existingExternalUserSharingOnly", "isResharingByExternalUsersEnabled": False,
    }}},
    "devices": {
        "intune_status": {"s": READ},
        "managed_device": {
            "same": _pc("same"), "gone": _pc("gone"), "fails": _pc("fails"), "fixed": _pc("fixed", "noncompliant"),
            "plain": _pc("plain"), "coded": _pc("coded", encrypted=False),
        },
    },
    "device_health": {"antivirus_state": {
        "same": {"enabled": True, "realTime": True}, "plain": {"enabled": True, "realTime": True},
        "coded": {"enabled": True, "realTime": False},
    }},
    "intune_policies": {
        "intune_policy_status": {"s": {"parts": {"compliance": "read"}}},
        "compliance_policy": {
            "same": _policy("same"), "gone": _policy("gone"), "set": _policy("set", {"passwordRequired": True}),
            "who": _policy("who"),
        },
    },
    "intune_roles": {
        "intune_role_status": {"s": READ},
        "intune_role_group": {"g": {"name": "Help desk", "members": [
            {"id": "1", "userPrincipalName": "same"}, {"id": "2", "userPrincipalName": "old"},
        ]}},
    },
    "mfa_registration": {"mfa_registration": {
        "1": _mfa("same", [APP]), "2": _mfa("lost", [APP]), "3": _mfa("new", []), "4": _mfa("moved", [PHONE]),
    }},
    "secure_score": {"secure_score_control": {"same": {"score": 5}, "up": {"score": 1}, "down": {"score": 5}}},
    "data_protection": {
        "data_protection_status": DATA_PARTS,
        "dlp_policy": {"d": {"name": "Cards", "state": dp.ON}},
        "sensitivity_label": {"s": {"name": "Secret", "encrypts": True, "on": True}},
        "retention_rule": {"r": {"name": "Seven years", "days": 2555, "on": True}},
    },
    "phone_numbers": {
        "phone_numbers_status": {"s": READ},
        "phone_number": {
            n: {"number": f"+4420794600{i}", "target": "u1", "use": "userAssigned"}
            for i, n in enumerate(("10", "20", "30"))
        },
    },
    "domain_registration": {"registration": {
        n: NAME for n in ("same.com", "servers.com", "registrar.com", "renewed.com")
    }},
}  # fmt: skip
SECOND = {
    "mailboxes": FIRST["mailboxes"] | {
        "mailbox": _boxes(
            ["same", "out", "in", "stop", "new", "type", "held", "free", "archive", "behalf"],
            out={"ForwardingSmtpAddress": "smtp:z@evil.com"}, type={"RecipientTypeDetails": "SharedMailbox"},
            held={"InPlaceHolds": ["h1"]}, archive={"ArchiveStatus": "Active"},
            behalf={"GrantSendOnBehalfTo": ["ann"]}, **{"in": {"ForwardingSmtpAddress": "smtp:z@x.com"}},
        ),
        "cas_mailbox": {n: {"PrimarySmtpAddress": f"{n}@x.com", "PopEnabled": n == "on"} for n in ("on", "off")},
        "mailbox_permission": {"a|new": {"mailboxId": "a", "mailbox": "a@x.com", "User": "new"}},
        "send_as": {"s|new": {"Identity": "Sales", "Trustee": "sender"}},
    },
    "inbox_rules": {
        "inbox_rule_coverage": CHECKED,
        "inbox_rule": {
            "a:1": _rule("a", "Same", _to("b@x.com")), "a:2": _rule("a", "Changed", _to("c@x.com")),
            "a:4": _rule("a", "Out", _to("z@evil.com")),
            "a:5": _rule("a", "Hide", {"delete": True}) | {"conditions": {"subjectContains": ["invoice"]}},
        },
    },
    "mobile_devices": {"mobile_device": {
        n: {"mailbox": "a@x.com", "DeviceModel": n, "DeviceAccessState": "Blocked" if n == "blocked" else "Allowed"}
        for n in ("same", "new", "blocked")
    }},
    "distribution_lists": {"distribution_list": {
        "l1": {"DisplayName": "Staff", "members": [{"address": "new"}], "ManagedBy": ["bob"],
               "RequireSenderAuthenticationEnabled": False},
    }},
    "mail_protection": {
        "mail_protection_status": MAIL_PARTS,
        "protection_policy": {"anti_spam:Default": SPAM | {"BulkThreshold": 9, "AllowedSenders": ["new@y.com"]}},
        "transport_rule": {"r": {"Name": "Tag", "PrependSubject": "[B]"}},
        "connector": {"in:Relay": {"Name": "Relay", "direction": "in"}},
    },
    "email_threats": {
        "email_threats_status": LIST_PARTS, "filter_allow": {"sender:1": {"kind": "sender", "value": "listed.com"}},
    },
    "domain_health": {"domain": {
        "same.com": DNS, "mx.com": DNS | {"mx": ["b.mx"]}, "spf.com": DNS | {"spf": None},
        "dmarc.com": DNS | {"dmarc": "p=reject"}, "dkim.com": DNS | {"dkim": {"s1": False}},
    }},
    "shared_files": {"scan_status": {"s": READ}, "shared_item": _files(kept="anyone")},
    "site_access": {
        "access_status": {"s": READ},
        "site": {
            "same": _site("same", ["ann@x.com", "bob@x.com"]), "new": _site("new"),
            "open": _site("open", guests=["old@y.com"], outside=True), "closed": _site("closed", guests=["old@y.com"]),
        },
    },
    "teams": {"team": {"t1": _team("Same", ["new"], ["newapp"]), "t3": _team("New")}},
    "tenant_policies": {"sharepoint_settings": {"sharepoint": {
        "sharingCapability": "externalUserAndGuestSharing", "isResharingByExternalUsersEnabled": True,
    }}},
    "devices": {
        "intune_status": {"s": READ},
        "managed_device": {
            "same": _pc("same"), "new": _pc("new"), "fails": _pc("fails", "noncompliant"), "fixed": _pc("fixed"),
            "plain": _pc("plain", encrypted=False), "coded": _pc("coded"),
        },
    },
    "device_health": {"antivirus_state": {
        "same": {"enabled": True, "realTime": True}, "plain": {"enabled": False, "realTime": True},
        "coded": {"enabled": True, "realTime": True},
    }},
    "intune_policies": {
        "intune_policy_status": {"s": {"parts": {"compliance": "read"}}},
        "compliance_policy": {
            "same": _policy("same"), "new": _policy("new"), "set": _policy("set", {"passwordRequired": False}),
            "who": _policy("who", who="all_users"),
        },
    },
    "intune_roles": {
        "intune_role_status": {"s": READ},
        "intune_role_group": {"g": {"name": "Help desk", "members": [
            {"id": "1", "userPrincipalName": "same"}, {"id": "3", "userPrincipalName": "new"},
        ]}},
    },
    "mfa_registration": {"mfa_registration": {
        "1": _mfa("same", [APP]), "2": _mfa("lost", []), "3": _mfa("new", [APP]), "4": _mfa("moved", [APP]),
    }},
    "secure_score": {"secure_score_control": {"same": {"score": 5}, "up": {"score": 4}, "down": {"score": 0}}},
    "data_protection": {
        "data_protection_status": DATA_PARTS,
        "dlp_policy": {"d": {"name": "Cards", "state": dp.OFF}},
        "sensitivity_label": {"s": {"name": "Secret", "encrypts": False, "on": True}},
        "retention_rule": {"r": {"name": "Seven years", "days": 365, "on": True}},
    },
    "phone_numbers": {
        "phone_numbers_status": {"s": READ},
        "phone_number": {
            "10": {"number": "+44207946000", "target": "u1", "use": "userAssigned"},
            "20": {"number": "+44207946001", "target": None, "use": "unassigned"},
        },
    },
    "domain_registration": {"registration": {
        "same.com": NAME, "servers.com": NAME | {"nameServers": ["ns9"]}, "registrar.com": NAME | {"registrar": "Two"},
        "renewed.com": NAME | {"expires": "2028-01-01"},
    }},
}  # fmt: skip

# Each entry that keeps only some rows: the column that says which, and what's in it.
FINDS = {
    "noticed-forwarding": ("Mailbox", ["in@x.com", "out@x.com"]),
    "noticed-forwarding-outside": ("Mailbox", ["out@x.com"]),
    "noticed-forwarding-stopped": ("Mailbox", ["stop@x.com"]),
    "noticed-mailboxes-added": ("Mailbox", ["new@x.com"]),
    "noticed-mailboxes-gone": ("Mailbox", ["gone@x.com"]),
    "noticed-mailboxes-type": ("Mailbox", ["type@x.com"]),
    "noticed-holds-off": ("Mailbox", ["free@x.com"]),
    "noticed-holds-on": ("Mailbox", ["held@x.com"]),
    "noticed-archives": ("Mailbox", ["archive@x.com"]),
    "noticed-ways-in-on": ("Mailbox", ["on@x.com"]),
    "noticed-ways-in-off": ("Mailbox", ["off@x.com"]),
    "noticed-mailbox-access-given": ("Person", ["ann", "new", "sender"]),
    "noticed-mailbox-access-taken": ("Person", ["old"]),
    "noticed-mailbox-opens": ("Person", ["new", "old"]),
    "noticed-mailbox-sends": ("Person", ["ann", "sender"]),
    "noticed-rules-added": ("Rule", ["Hide", "Out"]),
    "noticed-rules-outside": ("Rule", ["Out"]),
    "noticed-rules-hiding": ("Rule", ["Hide"]),
    "noticed-rules-changed": ("Rule", ["Changed"]),
    "noticed-rules-gone": ("Rule", ["Gone"]),
    "noticed-mail-phones-added": ("Phone", ["new"]),
    "noticed-mail-phones-gone": ("Phone", ["gone"]),
    "noticed-mail-phones-state": ("Phone", ["blocked"]),
    "noticed-lists-joined": ("Who", ["new"]),
    "noticed-lists-left": ("Who", ["old"]),
    "noticed-lists-owners": ("Who", ["ann", "bob"]),
    "noticed-lists-added": ("List", ["Gone"]),
    "noticed-lists-opened": ("List", ["Staff"]),
    "noticed-protection-policies": ("After", ["Bulk threshold: 9"]),
    "noticed-mail-rules": ("After", ["Prepend subject: [B]"]),
    "noticed-connectors": ("Name", ["Relay"]),
    "noticed-allowed": ("Who or what", ["listed.com", "new@y.com"]),
    "noticed-allowed-ended": ("Who or what", ["old@y.com"]),
    "noticed-records-mx": ("Domain", ["mx.com"]),
    "noticed-records-spf": ("Domain", ["spf.com"]),
    "noticed-records-dmarc": ("Domain", ["dmarc.com"]),
    "noticed-records-dkim": ("Domain", ["dkim.com"]),
    "noticed-sharing-ended-anyone": ("File or folder", ["anyone"]),
    "noticed-sharing-ended-outside": ("File or folder", ["outside"]),
    "noticed-sites-gone": ("Site", ["gone"]),
    "noticed-sites-opened": ("Site", ["open"]),
    "noticed-sites-closed": ("Site", ["closed"]),
    "noticed-site-access-gained": ("Who", ["bob@x.com"]),
    "noticed-site-access-lost": ("Who", ["old@y.com"]),
    "noticed-site-admins": ("Who", ["bob@x.com"]),
    "noticed-site-guests": ("Who", ["old@y.com"]),
    "noticed-teams-gone": ("Team", ["Gone"]),
    "noticed-teams-added": ("Team", ["New"]),
    "noticed-channels-gone": ("Channel or app", ["old"]),
    "noticed-channels-added": ("Channel or app", ["new"]),
    "noticed-team-apps": ("Channel or app", ["newapp"]),
    "noticed-team-apps-gone": ("Channel or app", ["oldapp"]),
    "noticed-sharing-rules-looser": ("After", ["Anyone, including anonymous links"]),
    "noticed-computers-joined": ("Device", ["new"]),
    "noticed-computers-left": ("Device", ["gone"]),
    "noticed-computers-failing": ("Device", ["fails"]),
    "noticed-computers-meeting": ("Device", ["fixed"]),
    "noticed-encryption-off": ("Device", ["plain"]),
    "noticed-encryption-on": ("Device", ["coded"]),
    "noticed-antivirus-off": ("Device", ["plain"]),
    "noticed-antivirus-on": ("Device", ["coded"]),
    "noticed-device-policies-added": ("Name", ["new"]),
    "noticed-device-policies-gone": ("Name", ["gone"]),
    "noticed-device-policies-changed": ("Name", ["set"]),
    "noticed-device-policies-people": ("Name", ["who"]),
    "noticed-intune-admins-added": ("Person", ["new"]),
    "noticed-intune-admins-gone": ("Person", ["old"]),
    "noticed-mfa-lost": ("Person", ["lost@x.com"]),
    "noticed-mfa-set-up": ("Person", ["new@x.com"]),
    "noticed-mfa-methods": ("Person", ["moved@x.com"]),
    "noticed-score-lost": ("Step", ["down"]),
    "noticed-score-gained": ("Step", ["up"]),
    "noticed-data-rules-off": ("Name", ["Cards"]),
    "noticed-data-loss": ("Name", ["Cards"]),
    "noticed-retention": ("Name", ["Seven years"]),
    "noticed-labels": ("Name", ["Secret"]),
    "noticed-numbers-moved": ("After", ["Nobody"]),
    "noticed-domains-servers": ("Domain", ["servers.com"]),
    "noticed-domains-registrar": ("Domain", ["registrar.com"]),
    "noticed-domains-renewed": ("Domain", ["renewed.com"]),
}
BACK = {"noticed-sharing-rules-tighter": ("After", ["Existing guests only"])}  # found going the other way


def _found(nights, asked):
    wrong = {}
    for key, (column, expected) in asked.items():
        e = ENTRIES[key]
        section = judge(nights.report(e.report), e).section
        got = sorted(str(r[section.columns.index(column)]) for r in nights.rows(key))
        if got != expected:
            wrong[key] = got
    return wrong


def test_every_question_finds_what_changed_and_nothing_else(nights):
    for days_ago, held in ((2, FIRST), (1, SECOND)):
        for collector, kinds in held.items():
            nights.read(collector, days_ago, **kinds)
    asked = {e.key for e in OURS if e.view.fewer_rows}
    assert asked == FINDS.keys() | BACK.keys()
    assert _found(nights, FINDS) == {}
    assert len(nights.rows("noticed-numbers")) == 2  # one went, and one is nobody's now


def test_the_other_way_round_is_the_other_change(nights):
    for days_ago, held in ((2, SECOND), (1, FIRST)):
        nights.read("tenant_policies", days_ago, **held["tenant_policies"])
    assert _found(nights, BACK) == {}


# -- What nobody answered for ----------------------------------------------------------------------


def test_the_first_read_and_a_night_the_same_as_the_last_are_no_change(nights):
    nights.read("teams", 3, **FIRST["teams"])
    assert "read on two nights" in nights.report("night-teams").unavailable
    nights.read("teams", 2, **FIRST["teams"])
    found = nights.report("night-teams")
    assert found.sections[0].rows == []
    assert any("weren't read" in n for n in found.notes)  # so "none" is "none so far"


def test_a_part_that_failed_isnt_gone_and_isnt_new_the_night_after(nights):
    """The change is found when it's read again, between the two nights that had an answer."""
    first, second = FIRST["mail_protection"], SECOND["mail_protection"]
    failed = {"s": {"parts": MAIL_PARTS["s"]["parts"] | {"rules": "failed"}}}
    nights.read("mail_protection", 9, **first)
    nights.read("mail_protection", 5, mail_protection_status=failed, protection_policy=first["protection_policy"])
    assert nights.rows("noticed-mail-rules") == []
    nights.read("mail_protection", 1, **second)
    (row,) = nights.rows("noticed-mail-rules")
    assert (row[0][:10], row[-1][:10], row[4]) == (iso(1)[:10], iso(9)[:10], "Prepend subject: [A]")


def test_a_run_that_was_only_partly_answered_takes_nothing_away(nights):
    nights.read("mfa_registration", 3, **FIRST["mfa_registration"])
    nights.read("mfa_registration", 2, "partial", mfa_registration={})
    nights.read("mfa_registration", 1, **SECOND["mfa_registration"])
    assert _found(nights, {k: FINDS[k] for k in ("noticed-mfa-lost", "noticed-mfa-set-up")}) == {}


def test_a_mailbox_that_takes_turns_is_dated_by_when_it_was_looked_at(nights):
    """A big client's mailboxes aren't all read each night. The rest keep what they had, and one looked in for the
    first time isn't full of new rules."""
    rules = {"a:1": _rule("a", "Old", _to("b@x.com"))}
    seen = lambda **at: {"c": {"checkedAt": {k: iso(v) for k, v in at.items()}}}  # noqa: E731
    nights.read("inbox_rules", 9, inbox_rule=rules, inbox_rule_coverage=seen(a=9))
    nights.read("inbox_rules", 5, inbox_rule=rules | {"b:1": _rule("b", "B's", {})}, inbox_rule_coverage=seen(a=9, b=5))
    assert nights.rows("noticed-rules") == []
    later = rules | {"b:1": _rule("b", "B's", {}), "a:2": _rule("a", "New", {})}
    nights.read("inbox_rules", 1, inbox_rule=later, inbox_rule_coverage=seen(a=1, b=5))
    (row,) = nights.rows("noticed-rules")
    assert (row[3], row[0][:10], row[-1][:10]) == ("New", iso(1)[:10], iso(9)[:10])


def test_people_who_werent_read_on_a_site_or_a_list_havent_left(nights):
    unread = _site("same", guests=["old@y.com"]) | {"userList": False, "guests": [], "admins": []}
    for days_ago, site in ((3, _site("same", guests=["old@y.com"])), (2, unread), (1, _site("same"))):
        nights.read("site_access", days_ago, access_status={"s": READ}, site={"same": site})
        if days_ago == 2:
            assert nights.rows("noticed-site-access") == []
    assert [r[3] for r in nights.rows("noticed-site-access")] == ["old@y.com"]
    staff = FIRST["distribution_lists"]["distribution_list"]["l1"]
    nights.read("distribution_lists", 2, distribution_list={"l1": staff})
    nights.read("distribution_lists", 1, distribution_list={"l1": staff | {"members": None, "membersRead": False}})
    assert nights.rows("noticed-lists") == []


def test_a_full_list_of_shared_files_doesnt_say_what_went(nights, monkeypatch):
    from officesentry import overnight

    monkeypatch.setattr(overnight, "FILES_KEPT", 1)
    for days_ago, held in ((2, FIRST), (1, SECOND)):
        nights.read("shared_files", days_ago, **held["shared_files"])
    assert nights.rows("noticed-sharing-ended") == []


def test_a_forwarding_address_that_couldnt_be_looked_up_hasnt_changed(nights):
    to = {"ForwardingAddress": "Contact", "ForwardingRecipient": {"ExternalEmailAddress": "SMTP:z@evil.com"}}
    boxes = {"a": _box("a", **to)}
    nights.read("mailboxes", 2, mailbox=boxes)
    nights.read("mailboxes", 1, mailbox={"a": boxes["a"] | {"ForwardingRecipient": None}})
    assert nights.rows("noticed-mailboxes") == []


def test_a_change_from_over_a_year_ago_and_another_clients_arent_here(nights, two_tenants):
    nights.read("teams", 500, **FIRST["teams"])
    nights.read("teams", 400, **SECOND["teams"])
    nights.read("teams", 1, **SECOND["teams"])
    nights.read("teams", 2, tenant=two_tenants[1], **FIRST["teams"])
    nights.read("teams", 1, tenant=two_tenants[1], **SECOND["teams"])
    assert nights.rows("noticed-teams") == []
    assert len(nights.rows("noticed-teams", two_tenants[1])) == 6


def test_phone_numbers_are_hidden_where_the_settings_hide_them(nights, db):
    from officesentry import phone_numbers

    for days_ago, held in ((2, FIRST), (1, SECOND)):
        nights.read("phone_numbers", days_ago, **held["phone_numbers"])
    for full in (True, False):
        phone_numbers.save_full(db, full)
        assert {r[2] for r in nights.rows("noticed-numbers-moved")} == {phone_numbers.shown("+44207946001", full)}


# -- The history the changes come from -------------------------------------------------------------


@pytest.mark.parametrize("seed", range(3))
def test_stepping_through_the_history_gives_what_each_night_held(nights, db, seed):
    """Whatever came, went and came back, and with the last nights not in the history yet."""
    pick = random.Random(seed)  # noqa: S311
    held = []
    for n in range(12, 0, -1):
        held.append({str(i): {"v": pick.randrange(3)} for i in range(6) if pick.random() < 0.7})
        nights.read("teams", n, recorded=n > 3, team=held[-1])
    got, now = [], {}
    keep = {"team": lambda object_id, data: data["v"]}
    for step in state_steps.steps(db, nights.tenant_id, "teams", keep, iso(9.5), iso(0)):
        for object_id, value in step.changed["team"].items():
            assert now.get(object_id) != value  # only what differs
            now[object_id] = value
        now = {k: v for k, v in now.items() if v is not None}
        got.append(dict(now))
    assert got == [{k: d["v"] for k, d in night.items()} for night in held[2:]]
