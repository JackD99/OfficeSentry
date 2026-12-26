"""Email reports that put several sources together: phishing tests by person, signs of a break-in, what's left when
people leave, and what couldn't be read (``mail_tests_tables.py``, ``mail_checks_tables.py``)."""

from __future__ import annotations

from .categories import topic

TESTS, ENDS, ODD = "phishing-test-people", "mail-loose-ends", "mail-odd-ones"

# -- Phishing tests ------------------------------------------------------------------------------

tests = topic("phishing-tests")

did = tests.family("Test by test", "What people did in each test.", TESTS, "what-people-did-in-each-test")
did.add(
    "phishing-tests-each", "All", "What people did in each phishing test", "Who clicked, fell for or reported which.",
    words="simulation results attack training",
)  # fmt: skip
did.add(
    "phishing-tests-each-fell", "Fell for it", "Who fell for which phishing test", "And when.",
    only={"fell-for-it": "Yes"}, words="compromised password simulation",
)  # fmt: skip
did.add(
    "phishing-tests-clicked-only", "Clicked, then stopped", "People who clicked a phishing test but went no further",
    "They followed the link and didn't give anything away.", only={"clicked": "Yes", "fell-for-it": "No"},
    words="simulation link opened",
)  # fmt: skip
did.add(
    "phishing-tests-admins", "Admins", "Admins who fell for a phishing test",
    "Their account can do the most harm. Start here.", only={"fell-for-it": "Yes", "admin": "Yes"},
    show=["admin", "admin-roles"], words="privileged simulation compromised", staff_only=True, also=("risky-people",),
)  # fmt: skip

over = tests.family("Over time", "Whether people are getting better.", TESTS, "results-by-month")
over.add(
    "phishing-tests-by-month", "By month", "Phishing test results by month", "Are people getting better at this?",
    words="trend improvement simulation awareness",
)  # fmt: skip

teams = tests.family("By department", "Which team needs a session.", TESTS, "results-by-department")
teams.add(
    "phishing-tests-by-department", "By department", "Phishing test results by department",
    "The team that falls for most comes first.", words="team simulation awareness",
)  # fmt: skip

last = tests.family("Last tested", "Who has been tested, and who hasn't.", TESTS, "when-each-person-was-last-tested")
last.add(
    "phishing-tests-last", "All", "When each person was last sent a phishing test", "Everybody who works here.",
    words="simulation coverage",
)  # fmt: skip
last.add(
    "phishing-tests-never", "Never tested", "People never sent a phishing test",
    "In the last 12 months. New starters are easy to miss.", only={"never-tested": "Yes"}, sort="-account-created",
    words="untested coverage gap new starters",
)  # fmt: skip
last.add(
    "phishing-tests-never-reported", "Never reports", "People who have never reported a phishing test",
    "Show them the Report button in Outlook.", only={"reported-one": "No"}, sort="-tests",
    words="report button awareness",
)  # fmt: skip

training = tests.family("Training given", "Who was given what, and who did it.", TESTS, "training-given")
training.add(
    "phishing-training-given", "All", "Phishing training people were given", "Finished or not.",
    count="status", words="awareness course assigned",
)  # fmt: skip
training.add(
    "phishing-training-finished", "Finished", "Phishing training people have finished",
    "With dates, for an auditor or insurer.", only={"status": "Finished"}, sort="-finished-on",
    words="completed evidence audit certificate",
)  # fmt: skip

# -- Signs of a break-in -------------------------------------------------------------------------

signs = topic("mail-threats").family(
    "Signs of a break-in", "Mailboxes somebody else may be in.", "mail-break-ins", "mailboxes-with-a-warning-sign",
    also=("risky-people",),
)  # fmt: skip
signs.add(
    "mail-break-in-signs", "All", "Mailboxes with a sign of a break-in",
    "Risky rules, mail going out, dangerous links and accounts at risk.",
    words="compromised hacked bec breach takeover",
)  # fmt: skip
signs.add(
    "mail-break-in-several", "Two or more", "Mailboxes with two or more signs of a break-in",
    "Drop other work for these.", least={"signs": 2}, words="compromised hacked bec breach takeover urgent",
)  # fmt: skip

# -- Leavers, starters and what depends on a mailbox ---------------------------------------------

left = topic("leavers").family("Leavers' mail", "What's still open in each mailbox.", ENDS, "leavers-mail")
left.add(
    "leavers-mail", "All", "Every leaver's mailbox and what's still open", "Forwarding, rules, lists, phones, replies.",
    words="offboarding ex-employee disabled mailbox",
)  # fmt: skip
left.add(
    "leavers-mail-loose-ends", "Something open", "Leavers' mailboxes with loose ends",
    "At least one thing still needs closing.", least={"loose-ends": 1}, words="offboarding checklist unfinished",
)  # fmt: skip
left.add(
    "leavers-mail-nobody", "Nobody looks", "Leavers' mailboxes nobody can open",
    "Mail still arrives and nobody will see it.", only={"who-can-open-it": "", "forwards-to": ""},
    words="unattended unread offboarding",
)  # fmt: skip

uses = topic("mailboxes").family(
    "What depends on it", "What breaks if a mailbox goes.", ENDS, "what-depends-on-each-mailbox"
)
uses.add(
    "mailbox-depended-on", "All", "What depends on each mailbox", "Check this before you delete one.",
    count="how", words="dependencies delete remove impact used by",
)  # fmt: skip
uses.add(
    "mailbox-depended-on-blocked", "Blocked accounts", "What still depends on a blocked account's mailbox",
    "Move these to somebody else first.", only={"account": "Sign-in blocked", "type": "User"},
    words="leaver dependencies delete licence", also=("leavers",),
)  # fmt: skip

new = topic("mailboxes").family("New people's mail", "Is it ready, and like their team's?", ENDS, "new-people-s-mail")
new.add(
    "starters-mail", "All", "How new people's mail is set up", "Everybody added in the last 30 days.",
    words="new starters onboarding joiner",
)  # fmt: skip

unmade = topic("mailboxes").family(
    "No mailbox", "Paid for and not there.", ENDS, "licensed-for-email-no-mailbox", also=("waste",)
)
unmade.add(
    "licensed-no-mailbox", "All", "People licensed for email who have no mailbox",
    "A licence for somebody who doesn't use it, or a mailbox that failed.", words="unused waste provisioning missing",
)  # fmt: skip

# -- The odd ones out, outside organisations and what couldn't be read ----------------------------

odd = topic("mailboxes").family(
    "Set up differently", "Settings unlike the rest of the client's.", ODD, "settings-that-don-t-match-the-rest"
)
odd.add(
    "mailboxes-set-up-differently", "All", "Mailboxes set up differently from the rest",
    "Usually a one-off fix somebody forgot about.", count="setting", words="inconsistent outlier exception drift",
)  # fmt: skip

outside = topic("mailbox-access").family(
    "Outside organisations", "Every company with a way in.", ODD, "outside-organisations-with-a-way-in",
    also=("outside-people",),
)  # fmt: skip
outside.add(
    "mail-outside-organisations", "All", "Outside organisations with a way into email",
    "Who can use a mailbox, gets copies, is on lists or has a connector.",
    words="external partner supplier third party",
)  # fmt: skip

unread = topic("mail-settings").family(
    "What couldn't be read", "What email reports are missing.", ODD, "what-couldn-t-be-read", also=("what-we-read",)
)
unread.add(
    "mail-not-read", "All", "What we couldn't read about email", "And why.",
    words="missing failed collection permissions coverage",
)  # fmt: skip
