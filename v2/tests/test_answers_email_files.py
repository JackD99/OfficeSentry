"""What the email, files and Teams reports say under their titles (``reports.answers_email`` and ``answers_files``):
only what their rows prove, every number opening its rows, and nothing from a report the reader can't open."""

import re
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from officesentry import store
from officesentry.reports import answer_rows, answers, data_reports, matters, views
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant
from tests.test_answers import count_in, rows_of
from tests.test_collectors import USERS

MINE = [key for key, make in answers.ANSWERS.items() if make.__module__ == answer_rows.__name__]
BOB = "bob@x.com"
CAROL = {**USERS[0], "id": "u9", "userPrincipalName": "carol@x.com", "displayName": "Carol Reid"}


def ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def in_words(days: int) -> str:
    d = date.today() - timedelta(days=days)
    return answers.day(d) if d.year == date.today().year else f"{answers.day(d)} {d.year}"


SINCE = f"Since {in_words(30).rsplit(' 20', 1)[0]}"


class Month:
    """A client as it was 35 days ago and as it is now, both read in full, whose stored data a test can change."""

    def __init__(self, db, tenant_id: int):
        self.db, self.tenant = db, store.get_tenant(db, tenant_id)
        self.runs = {
            when: {
                r["collector"]: r["id"] for r in db.execute(f"SELECT * FROM runs WHERE finished_at {op} ?", (ago(20),))
            }
            for when, op in (("then", "<"), ("now", ">="))
        }

    def put(self, when: str, collector: str, kind: str, change) -> None:
        """``change`` takes the objects of a kind and gives what they are instead."""
        run = self.runs[when][collector]
        found = change([dict(o) for o in store.run_objects(self.db, run, kind)])
        self.db.execute("DELETE FROM objects WHERE run_id = ? AND kind = ?", (run, kind))
        store.add_objects(self.db, run, kind, [(o["_id"], {k: v for k, v in o.items() if k[0] != "_"}) for o in found])

    def both(self, collector: str, kind: str, change) -> None:
        for when in self.runs:
            self.put(when, collector, kind, change)

    def says(self, key: str, opens=data_reports.everything) -> str:
        report = answers.build(self.db, self.tenant, key, opens=opens)
        for part in (*report.answer.first, *report.answer.then) if report.answer else ():
            check(report, part)
        return report.answer.text if report.answer else ""


def check(report, part) -> None:
    """A number opens exactly that many rows, and a name only rows; words with no link hold no count of rows."""
    if not part.rows:
        assert not re.match(r"\d[\d,]* (?!in the last|against)", part.text), part.text
        return
    query = views.part_view(report, part)[0].query()
    table = next(s for s in report.sections if s.title == part.rows[0].table)
    opened = rows_of(report, query) if query else len(table.rows)
    if re.match(r"(all |the |both |one\b|\d)", part.text.lower()) and re.search(
        r"^\D*\d|^(one|both)\b", part.text.lower()
    ):
        assert opened == count_in(part.text), (part.text, opened)
    assert opened, part.text


@pytest.fixture
def month(db, two_tenants):
    seed_tenant(db, two_tenants[0], users=[*USERS, CAROL])
    db.execute("UPDATE runs SET finished_at = ?", (ago(35),))
    seed_tenant(db, two_tenants[0], users=[*USERS, CAROL])
    db.execute("UPDATE runs SET status = 'succeeded'")
    return Month(db, two_tenants[0])


def test_every_report_says_something_it_can_open(month):
    """Over the whole seed, for someone who opens everything, someone who opens only that report, and a sent copy."""
    for key in MINE:
        month.says(key)
        alone = month.says(key, opens=lambda asked, key=key: asked == key)
        assert "Global Administrator" not in alone and "has left" not in alone, key
        sent = month.says(key, opens=None)
        assert not re.search(r"\b(Ann|Bob|Carol)\b|@", sent), (key, sent)


def test_a_first_month_says_nothing_of_a_change(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    db.execute("UPDATE runs SET status = 'succeeded'")
    only = Month(db, two_tenants[0])
    for key in MINE:
        assert SINCE.split(" ", 1)[1] not in only.says(key), key


def forwards(to: str | None):
    def change(boxes):
        return [{**b, "ForwardingSmtpAddress": f"smtp:{to}" if to and b["_id"] == "u1" else None} for b in boxes]

    return change


def no_rules(_rules):
    return []


def test_mail_forwarding(month):
    month.both("inbox_rules", "inbox_rule", no_rules)
    month.put("then", "mailboxes", "mailbox", forwards(None))
    month.put("now", "mailboxes", "mailbox", forwards("ann@gmail.com"))
    said = month.says("mailboxes")
    assert said.startswith(
        "Ann, a Global Administrator, forwards mail to ann@gmail.com, but it's blocked from leaving."
    )
    assert said.endswith(f"It was set up {SINCE[0].lower()}{SINCE[1:]}.")
    # The report that says who is an admin has to be open too, and a sent copy names nobody.
    # What Ann is called is in the list of accounts, and without that it's the address the row has.
    assert month.says("mailboxes", opens=lambda key: key != "admins").startswith("Ann forwards mail to ann@gmail.com")
    assert month.says("mailboxes", opens=lambda key: key == "mailboxes").startswith(
        "ann@x.com forwards mail to ann@gmail.com"
    )
    assert month.says("mailboxes", opens=None).startswith("One mailbox forwards mail outside, but it's blocked")
    # The other way round: what stopped is said by name, and nothing forwards.
    month.put("then", "mailboxes", "mailbox", forwards("ann@gmail.com"))
    month.put("now", "mailboxes", "mailbox", forwards(None))
    assert month.says("mailboxes") == (
        f"No mailbox forwards mail outside the organisation. {SINCE}, forwarding from Ann's mailbox has stopped."
    )
    # A mailbox that has gone hasn't stopped forwarding.
    month.put("now", "mailboxes", "mailbox", lambda boxes: [b for b in forwards(None)(boxes) if b["_id"] != "u1"])
    assert month.says("mailboxes") == "No mailbox forwards mail outside the organisation."
    # Part of it wasn't read, so nothing is called clean.
    month.db.execute("UPDATE runs SET status = 'partial' WHERE id = ?", (month.runs["now"]["inbox_rules"],))
    assert month.says("mailboxes") == ""


def test_a_renamed_mailbox_is_not_new(month):
    month.both("inbox_rules", "inbox_rule", no_rules)
    old = {"PrimarySmtpAddress": "annie@x.com", "UserPrincipalName": "annie@x.com"}
    month.put("then", "mailboxes", "mailbox", lambda boxes: [{**b, **old} if b["_id"] == "u1" else b for b in boxes])
    assert "Since" not in month.says("mailboxes") and "set up" not in month.says("mailboxes")


def test_what_was_decided_does_not_lead(month):
    month.both("inbox_rules", "inbox_rule", no_rules)
    where = "WHERE rule_key = 'external_forwarding' AND object_id = 'mailbox:u1'"
    assert month.db.execute(f"SELECT 1 FROM findings {where}").fetchone()
    month.db.execute(f"UPDATE findings SET snoozed_until = '2999-01-01' {where}")
    assert month.says("mailboxes") == ""
    month.db.execute(f"UPDATE findings SET snoozed_until = NULL, accepted_at = '2026-01-01T00:00:00Z' {where}")
    assert month.says("mailboxes") == "Nothing is forwarded outside, apart from one you've accepted."
    assert "accepted" not in month.says("mailboxes", opens=lambda key: key != "findings")


def test_inbox_rules(month):
    assert month.says("inbox-rules") == (
        "Ann, a Global Administrator, has a rule that hides mail about invoices and payments, and another that "
        "forwards mail outside."
    )
    month.put("then", "inbox_rules", "inbox_rule", lambda rules: [r for r in rules if r["_id"] != "u1:r1"])
    assert month.says("inbox-rules").endswith(f"{SINCE}, one more rule needs checking.")
    month.both(
        "inbox_rules",
        "inbox_rule",
        lambda rules: [{**rules[-1], "_id": f"u7:{n}", "displayName": f"To the manager {n}"} for n in (1, 2)],
    )
    odd = lambda rules: [{**r, "displayName": "."} for r in rules]  # noqa: E731
    assert month.says("inbox-rules") == "None of the 2 inbox rules hides mail or sends it outside."
    month.put("now", "inbox_rules", "inbox_rule", lambda rules: odd(rules[:1]))  # to a colleague, under a blank name
    assert month.says("inbox-rules").startswith("info@x.com has a rule that needs checking.")


def test_who_can_open_other_mailboxes(month):
    def give(*who):
        rows = [
            {"AccessRights": ["FullAccess"], "User": u, "mailbox": "info@x.com", "mailboxId": "u7",
             "mailboxType": "SharedMailbox", "_id": f"u7|{u}"}
            for u in who
        ]  # fmt: skip
        return lambda _: rows

    month.put("then", "mailboxes", "mailbox_permission", give("ann@x.com"))
    month.put("now", "mailboxes", "mailbox_permission", give("ann@x.com", BOB))
    said = month.says("mailbox-permissions")
    assert said.startswith("Bob, who") and " still has access to info@x.com." in said
    assert said.endswith(f"{SINCE}, Bob was given full access to info@x.com.")
    # Without Leavers it says what this report shows, not that he has left.
    assert month.says("mailbox-permissions", opens=lambda key: key != "leavers").startswith(
        "Bob, whose sign-in is blocked,"
    )
    sent = month.says("mailbox-permissions", opens=None)
    assert sent == (
        "One person whose sign-in is blocked still has access to other mailboxes. "
        f"{SINCE}, one permission has been given."
    )


def size(used: float, archive: bool = False):
    gb = 1024**3

    def change(rows):
        shares = {"u1": used, "u7": 0.4}
        return [
            {**r, "totalBytes": int(50 * gb * shares[r["_id"]]), "sendQuotaBytes": 50 * gb, "archive": archive}
            for r in rows
        ]

    return change


def test_the_fullest_mailbox(month):
    month.put("now", "mailbox_usage", "mailbox_size", size(0.98))
    assert (
        month.says("mailbox-size") == "Ann's mailbox is 98% full, with 1.0 GB left and no archive to move old mail to."
    )
    month.put("now", "mailbox_usage", "mailbox_size", size(0.98, archive=True))
    assert month.says("mailbox-size") == "Ann's mailbox is 98% full, with 1.0 GB left."
    month.put("now", "mailbox_usage", "mailbox_size", size(0.6))
    assert month.says("mailbox-size") == "The fullest mailbox is Ann's, at 60%."
    assert month.says("mailbox-size", opens=None) == ""


def click(person: str, outcome: str, days: int) -> dict:
    return {
        "_id": f"{person}{days}",
        "person": person,
        "outcome": outcome,
        "domain": "bad.example",
        "app": "Teams",
        "at": ago(days),
    }


def test_who_opened_a_dangerous_link(month):
    days = [(date.today() - timedelta(days=d)).isoformat() for d in range(90)]
    read = {"clicks": "read", "link_totals": "read"}
    month.put("now", "email_threats", "email_threats_status",
              lambda rows: [{**rows[0], "clickDays": days, "parts": {**rows[0]["parts"], **read}}])  # fmt: skip
    month.put("now", "email_threats", "threat_day", lambda _: [])
    month.put("now", "email_threats", "link_total", lambda _: [{"_id": "Allowed", "messages": 5, "people": 2}])
    month.put("now", "mail_protection", "policy", lambda rows: [r for r in rows if r.get("TrackClicks") is not False])
    from officesentry.collectors.email_threats import BLOCKED, WENT_PAST

    clicks = [click("ann@x.com", WENT_PAST, 3), click(BOB, BLOCKED, 5)]
    month.put("now", "email_threats", "link_click", lambda _: clicks)
    month.put("now", "mfa_registration", "mfa_registration",
              lambda rows: [{**r, "isMfaRegistered": False, "methodsRegistered": []} for r in rows])  # fmt: skip
    said = f"Ann, a Global Administrator, may have opened a dangerous link on {in_words(3)}"
    assert month.says("email-threats") in (f"{said}.", f"{said}, and hasn't set up MFA.")
    assert "MFA" not in month.says("email-threats", opens=lambda key: key != "mfa")
    assert month.says("email-threats", opens=None) == f"One person may have opened a dangerous link on {in_words(3)}."


def test_phishing_this_month_against_the_month_before(month):
    def figures(now: int, was: int, gap: int | None = None):
        return lambda _: [
            {"_id": (datetime.now(UTC).date() - timedelta(days=d)).isoformat(),
             "counts": [["in", "phish", "Bulk", now if d <= 30 else was]]}
            for d in range(1, 62) if d != gap
        ]  # fmt: skip

    month.put("now", "email_threats", "threat_day", figures(3, 1))
    assert month.says("email-threats") == (
        "More phishing and malware was caught than a month ago: 90 in the last 30 days, against 30 in the 30 before."
    )
    month.put("now", "email_threats", "threat_day", figures(3, 1, gap=40))  # a day Microsoft gave nothing for
    assert month.says("email-threats") == ""
    month.put("now", "email_threats", "threat_day", figures(10, 9))
    assert month.says("email-threats") == ""


def test_shared_mailboxes(month):
    def allowed(on: bool):
        return lambda users: [*(u for u in users if u["_id"] != "u7"),
                              {**users[0], "_id": "u7", "displayName": "Info", "userPrincipalName": "info@x.com",
                               "accountEnabled": on, "lastSignInDateTime": None}]  # fmt: skip

    month.put("then", "users", "user", allowed(False))
    month.put("now", "users", "user", allowed(True))
    assert month.says("shared-mailboxes") == (
        f"Info can be signed in to directly, which it never needs. It couldn't be on {SINCE.split(' ', 1)[1]}."
    )


def test_domains(month):
    def dmarc(policy: str):
        return lambda rows: [
            {**r, "dmarc": f"v=DMARC1; p={policy}; rua=mailto:a@x.com", "dmarc_policy": policy}
            if r["domain"] == "x.com"
            else r
            for r in rows
        ]

    month.put("then", "domain_health", "domain", dmarc("reject"))
    month.put("now", "domain_health", "domain", dmarc("none"))
    assert month.says("domains") == (
        "Forged mail from x.com is still delivered. Its DMARC record only asks for reports. "
        f"{SINCE}, DMARC on x.com went from Pass to Weak."
    )
    assert month.says("domains", opens=None) == (
        "Forged mail from one domain is still delivered. Its DMARC record only asks for reports. "
        f"{SINCE}, one domain got worse."
    )


def test_shared_files(month):
    assert month.says("shared-files") == "Anyone who has the link can change the folder Clients, without signing in."
    month.put("then", "shared_files", "shared_item", lambda items: [i for i in items if i["exposure"] != "anyone"])
    assert (
        "of them was open like this on" in month.says("shared-files")
        or "neither was" in month.says("shared-files").lower()
    )
    # A file that was renamed since is the same file.
    month.put("then", "shared_files", "shared_item", lambda _: [
        {**i, "webUrl": f"{i['webUrl']}-old", "path": "Old name"}
        for i in store.run_objects(month.db, month.runs["now"]["shared_files"], "shared_item")])  # fmt: skip
    assert month.says("shared-files") == "Anyone who has the link can change the folder Clients, without signing in."
    month.put("now", "shared_files", "shared_item", lambda items: [i for i in items if i["exposure"] != "anyone"])
    month.put("now", "sharepoint_usage", "site", lambda sites: [{**s, "anyoneLinks": 0} for s in sites])
    assert month.says("shared-files") == "No file or folder can be opened by just anyone with a link."


def test_teams(month):
    assert month.says("teams") == "The Supplier channel in Project Phoenix includes people from outside."
    month.put("then", "teams", "team", lambda teams: [{**t, "apps": []} if t["_id"] == "g2" else t for t in teams])
    assert month.says("teams").endswith(f"{SINCE}, 2 apps were added to a team.")
    # The apps a new team comes with aren't news.
    month.put("then", "teams", "team", lambda teams: [t for t in teams if t["_id"] != "g2"])
    assert "Since" not in month.says("teams")


def test_groups(month):
    owner = {"id": "u2", "name": "Bob", "type": "user", "enabled": False, "guest": False}

    def alone(groups):
        read = {"examined": True, "ownerCount": 2, "enabledOwnerCount": 2, "owners": []}
        only = {**read, "ownerCount": 1, "enabledOwnerCount": 0, "owners": [owner]}
        return [{**g, **(only if g["_id"] == "g2" else read)} if g["kind"] == "microsoft365" else g for g in groups]

    month.both("groups", "group", alone)
    assert month.says("groups", opens=lambda key: key != "leavers") == (
        "The only owner of Project Phoenix is Bob, whose sign-in is blocked."
    )
    assert month.says("groups", opens=None) == "One team or group has no owner who can sign in."
    month.put(
        "then",
        "groups",
        "group",
        lambda groups: [{**g, "guests": [], "guestCount": 0} if g["_id"] == "g1" else g for g in groups],
    )
    assert month.says("groups").endswith(f"{SINCE}, one guest was added.")


def test_sites(month):
    owned = lambda n: lambda sites: [{**s, "ownerCount": n} for s in sites]  # noqa: E731
    month.put("now", "site_access", "site", owned(0))
    assert month.says("sharepoint") == "Finance has links that anyone can open, and nobody who can sign in owns it."
    assert month.says("sharepoint", opens=lambda key: key != "site-access") == "Finance has links that anyone can open."
    month.put(
        "then",
        "site_permissions",
        "site",
        lambda sites: [
            {**s, "groups": [{**g, "members": [m for m in g["members"] if m["kind"] != "guest"]} for g in s["groups"]]}
            for s in sites
        ],
    )
    assert month.says("site-permissions") == (
        "From outside, dan@contractor.com is an owner of Finance and can change who gets in. "
        f"{SINCE}, dan@contractor.com was made an owner of Finance."
    )


def test_an_automatic_reply_left_on(month, monkeypatch):
    from officesentry.reports import auto_replies

    monkeypatch.setattr(auto_replies, "first_seen", lambda snap, now: {"u1": ago(70)[:10]})
    assert month.says("auto-replies") == (
        f"Ann, a Global Administrator, has had an automatic reply on since at least {in_words(70)}."
    )
    monkeypatch.setattr(auto_replies, "first_seen", lambda snap, now: {"u1": ago(40)[:10]})
    assert month.says("auto-replies") == ""


def test_a_threat_that_was_released(month):
    assert month.says("quarantine").startswith("One malware message was released to Bob. It arrived on ")
    assert month.says("quarantine", opens=None).startswith("One malware message was released. It arrived on ")
    month.put("now", "quarantine", "quarantine_message", lambda rows: [r for r in rows if r["state"] != "released"])
    assert month.says("quarantine") in (
        "None of the phishing or malware that was held has been released.",
        *(f"{who} was sent" for who in ("Ann", "Bob")),
    ) or " was sent " in month.says("quarantine")


def test_distribution_lists(month):
    def everyone(**more):
        return lambda rows: [{**r, **more} if r["DisplayName"] == "Everyone" else r for r in rows]

    month.put("then", "distribution_lists", "distribution_list", everyone(RequireSenderAuthenticationEnabled=True))
    assert month.says("distribution-lists") == f"{SINCE}, one list was opened to senders outside."
    month.put("now", "distribution_lists", "distribution_list", everyone(ManagedBy=[]))
    assert month.says("distribution-lists").startswith("Anyone outside can email Everyone, and nobody owns it. Since")
    assert month.says("distribution-lists", opens=None).startswith(
        "Anyone outside can email one list, and nobody owns it."
    )


def test_leavers_phones_come_before_unused_ones(month):
    assert "still getting mail" in month.says("mobile-devices") or "still has a" in month.says("mobile-devices")
    month.put("now", "users", "user", lambda users: [{**u, "accountEnabled": True} for u in users])
    month.put("now", "mobile_devices", "mobile_device", lambda rows: [
        {**r, "FirstSyncTime": ago(400), "LastSuccessSync": ago(120 if r["_id"] == rows[1]["_id"] else 1)} for r in rows
    ])  # fmt: skip
    assert re.fullmatch(r"Ann's \S+ hasn't synced for (119|120) days\.", month.says("mobile-devices"))


def test_a_hold_that_was_taken_off(month):
    held = lambda on: lambda boxes: [{**b, "LitigationHoldEnabled": on} for b in boxes if b["_id"] == "u1"]  # noqa: E731
    month.put("then", "mailboxes", "mailbox", held(True))
    month.put("now", "mailboxes", "mailbox", held(False))
    assert month.says("mailbox-holds") == f"{SINCE}, one mailbox was taken off litigation hold."
    month.put("now", "users", "user", lambda users: [{**u, "accountEnabled": False} for u in users])
    assert month.says("mailbox-holds").startswith("No hold keeps the mail of Ann, who looks like a leaver. Since")


def test_moving_off_an_old_outlook(month):
    old = month.says("mail-apps")
    assert old.startswith("Carol Reid uses an Outlook that no longer gets security updates.")
    assert month.says("mail-apps", opens=None).startswith("One person uses an Outlook")


def test_mailbox_auditing_only_speaks_when_it_is_off(month):
    setting = lambda off: lambda rows: [{**r, "AuditDisabled": off} for r in rows]  # noqa: E731
    month.put("then", "mailboxes", "mail_settings", setting(False))
    month.put("now", "mailboxes", "mail_settings", setting(False))
    assert month.says("mailbox-auditing") == ""
    month.put("now", "mailboxes", "mail_settings", setting(True))
    assert month.says("mailbox-auditing") == (
        f"Mailbox auditing is off for the whole organisation. On {SINCE.split(' ', 1)[1]} it was on."
    )


def test_what_gets_past_the_spam_filter(month):
    assert month.says("mail-protection") == "“Partner never spam” and “Gateway servers” let mail skip the spam filter."
    assert month.says("mail-protection", opens=None) == "2 mail rules let mail skip the spam filter."
    month.put("now", "mail_protection", "transport_rule", lambda _: [])
    assert "spam filter" in month.says("mail-protection") or not month.says("mail-protection")


def test_the_site_that_holds_most(month):
    gb = 1024**3

    def sites(share: int, old: int):
        return lambda _: [
            {"_id": n, "site": n, "siteUrl": f"https://x.sharepoint.com/sites/{n}", "used": used * gb,
             "current": used * gb, "versions": 0, "staleBytes": stale * gb}
            for n, used, stale in (("Projects", share, old), ("Sales", 100 - share, 0))
        ]  # fmt: skip

    month.put("now", "sharepoint_storage", "site_storage", sites(60, 40))
    assert month.says("sharepoint-storage") == (
        "Projects holds 60.0 GB, 60% of what every site uses, and more than half of it hasn't been touched for 2 years."
    )
    month.put("now", "sharepoint_storage", "site_storage", lambda _: [
        {"_id": str(n), "used": gb, "site": f"S{n}", "siteUrl": f"https://x.sharepoint.com/sites/{n}"}
        for n in range(3)])  # fmt: skip
    assert month.says("sharepoint-storage") == ""


def test_files_still_shared_from_an_unused_onedrive(month):
    month.put("now", "shared_files", "shared_item", lambda items: [
        {**i, "personal": True, "owner": "gone@x.com"} if i["exposure"] == "anyone" else i for i in items])  # fmt: skip
    ends = " still shared outside, though the account is no longer in use."
    assert month.says("onedrive") == f"Files in gone@x.com's OneDrive are{ends}"
    assert month.says("onedrive", opens=None) == "One OneDrive of accounts no longer in use still shares files outside."


def test_who_outside_can_change_files(month):
    grant = {"can": "Edit", "expires": None, "how": "Direct", "kind": "guest", "outside": True, "who": "lee@other.com"}
    month.put("now", "shared_files", "shared_item", lambda items: [
        {**items[0], "exposure": "external", "firstSeen": None, "sharedAt": None, "grants": [grant]}
    ])  # fmt: skip
    assert month.says("file-permissions") == "From outside, lee@other.com can change a shared file or folder."
    assert month.says("file-permissions", opens=None) == "One person from outside can change a shared file or folder."


def test_a_failed_link_leaves_the_description():
    section = data_reports.Section("T", ["A", "B"])
    for row in (["x", "1"], ["x", "2"], ["y", "1"], ["y", "2"]):
        section.add(row)
    assert answer_rows.only(section, [0], "A", "B").where == {"A": ["x"], "B": ["1"]}
    with pytest.raises(answer_rows.CantOpen):
        answer_rows.only(section, [0, 3], "A", "B")


def test_a_guest_s_own_address_needs_the_list_of_accounts(month):
    guest = {"_id": "g9", "userPrincipalName": "kim_other.com#EXT#@x.com", "displayName": "Kim", "userType": "Guest",
             "mail": "kim@other.com"}  # fmt: skip
    month.put("now", "users", "user", lambda users: [*users, guest])
    snap = TenantSnapshot(month.db, month.tenant)

    def called(opens) -> str:
        whose = matters.of(snap, datetime.now(UTC), opens)
        asked = SimpleNamespace(matters=whose, opens=opens)
        return answer_rows.Names(asked, snap).of(guest["userPrincipalName"])

    assert called(data_reports.everything) == "kim@other.com"
    assert called(lambda key: key != "all-users") == ""
