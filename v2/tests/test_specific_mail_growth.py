"""The library's entries on mailboxes that shrank or will fill, and people suddenly sending far more email
(``mail_growth_tables.py``), read from nights that were kept."""

from __future__ import annotations

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from tests.test_specific_mail import GB, NOW
from tests.test_specific_mail_joined import own, user
from tests.test_state_history import _collect

# Entries the tests below hold to their rows.
OVER_TIME = {"mail-sent-jumped", "mailboxes-shrank", "mailboxes-full-soon"}


def stored(*rows):
    return [(r["_id"], {k: v for k, v in r.items() if k != "_id"}) for r in rows]


def rows(db, tenant_id, key, *columns):
    report = data_reports.build(db, store.get_tenant(db, tenant_id), ENTRIES[key].report, NOW,
                                opens=data_reports.everything)  # fmt: skip
    assert not report.unavailable, report.unavailable
    answer = judge(report, ENTRIES[key])
    section = answer.section
    return sorted([str(section.rows[i][section.columns.index(c)]) for c in columns] for i in answer.rows)


def usage(**sent):
    people = [
        (f"{n}@x.com", {"upn": f"{n}@x.com", "email": None if c is None else {"sent": c}}) for n, c in sent.items()
    ]
    return {"user_usage": people, "usage_status": [("status", {"available": True, "concealed": False})]}


def test_somebody_sending_three_times_as_much_is_a_jump(db, two_tenants):
    tenant = two_tenants[0]
    _collect(db, tenant, {"user": stored(user("ann"), user("bob"))}, "users", days_ago=1)
    _collect(db, tenant, usage(ann=100, bob=100, cat=10, dan=None), "m365_usage", days_ago=35)
    _collect(db, tenant, usage(ann=300, bob=299, cat=199, dan=None), "m365_usage", days_ago=1)
    assert rows(db, tenant, "mail-sent-jumped", "Person", "Times as many") == [["ann@x.com", "3.0"]]
    assert len(rows(db, tenant, "mail-sent-by-person", "Person")) == 3


@pytest.mark.parametrize("before", [None, 20, 80])
def test_a_jump_is_not_known_without_a_count_from_a_month_before(db, two_tenants, before):
    if before:
        _collect(db, two_tenants[0], usage(ann=1), "m365_usage", days_ago=before)
    _collect(db, two_tenants[0], usage(ann=900), "m365_usage", days_ago=1)
    assert rows(db, two_tenants[0], "mail-sent-by-person", "Sudden jump") == [["Not known"]]


def sizes(**full):
    return {"mailbox_size": [(n, {"mailbox": f"{n}@x.com", "totalBytes": gb * GB, "itemCount": gb * 10,
                                  "sendQuotaBytes": 100 * GB}) for n, gb in full.items()]}  # fmt: skip


def test_mailboxes_that_shrank_and_will_fill(db, two_tenants):
    tenant = two_tenants[0]
    _collect(db, tenant, {"mailbox": stored(own("ann"), own("bob"), own("cat"))}, "mailboxes", days_ago=1)
    _collect(db, tenant, sizes(ann=10, bob=50, cat=80), "mailbox_usage", days_ago=32)
    _collect(db, tenant, sizes(ann=8, bob=41, cat=90), "mailbox_usage", days_ago=1)
    assert rows(db, tenant, "mailboxes-shrank", "Mailbox", "Items gone") == [["ann@x.com", "20"]]
    assert rows(db, tenant, "mailboxes-full-soon", "Mailbox") == [["cat@x.com"]]
