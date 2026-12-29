# Checks and our own standard

What Office Sentry looks for at every client, how to promise a list of it, and how to add checks of your own.

## How checks work

A check looks at one thing after every collection, such as whether every admin has MFA. [The check catalogue](checks.md) lists them all,
with the data each one reads and what it recommends. A failing check has the severity of its worst finding.

**Not checked** means the data wasn't collected, or the client's licences can't support it. It says which, and never counts as
passed. What it found before stays open.

**A setting can look right while the thing it should stop still happens.** Where Office Sentry also has a record of what happened, such as
old sign-in methods, MFA or guest invitations, the check compares the two over the last 30 days. When they disagree, it fails and
names who it was.

- A sign-in that was stopped doesn't count, nor does anything from before the setting was in place or in the 24 hours after.
- When there's no record to compare with, a passing check ends *from the setting alone* and says why.
- The finding closes 30 days after the last time it happened.

**A few checks go out of date sooner**: those on antivirus, software weaknesses, data loss policies and Azure. When what they need wasn't
read in the last two days, they show as not checked. When Microsoft Defender is off on at least half of the computers, that's one
finding, because another antivirus is probably protecting them.

**After an update, or when you connect something new,** problems that were there before are listed and nobody is alerted. Only what comes
after is news.

Grades are worked out from these checks: see [Client grades](client-grades.md). A client's own people see a check only when they
were [given its report](client-portal.md).

## Our own standard

You promise different things to different clients. A **standard** is your list of the checks a client should pass, and
you can have one for each service level. Office Sentry then shows every client against its own: what's met, what's
missing, what slipped, and what you agreed to leave.

### Set a standard up

1. Put your clients in groups by service level under **Settings → Client groups**, if you haven't yet.
2. Open **Settings → Our standards** and choose **Start with our suggestion**. It ticks 16 checks that suit most
   clients: MFA, old sign-in methods, admins, mail forwarding, the audit log, app consent and mail domains. None of them
   needs Intune or Entra ID P2.
3. Tick or untick checks until the list is what you promise, and give it a name, such as Gold.
4. Tick the client groups it's for, and save.

[Our own checks](#our-own-checks) are at the end of the list, marked as yours. Somebody who can't open the report one is made
from reads "One of our own checks" there, as not known.

For the next service level, open the first one and choose **Copy to a new standard**.

A group has one standard. A client in two groups with different standards is held to every check in both. A client in no
such group has no standard, and the page says how many of those there are.

### See who is below it

**Clients → Change report → Our standard** lists every client you see, those missing the most first.

| Result | What it means |
|---|---|
| Below standard | At least one promised check is missing |
| Can't tell yet | Nothing is known to be missing, but something couldn't be read |
| Meets it | Every promised check is met, or not met and agreed as an exception |

Open a client for its own list. Each check there is one of these:

| | What it means |
|---|---|
| Met | The check passed, and everything it looks at was read in the last eight days |
| Missing | The check found something nobody has agreed to leave |
| Exception | Everything it found is an accepted risk. You see who accepted it, why, and when to look at it again |
| Couldn't be read | The licence or permission isn't there, Microsoft didn't answer, or the data is too old. It never counts as met |
| Nothing to check | The client has no mailboxes, SharePoint or teams for it to look at, so it's left out of the count |

A setting that looks right doesn't count as met while somebody got past it in the last 30 days: the check says who.

**Slipped** means missing now, and met or an agreed exception 30 days ago. If the data from then can't say, nothing is
claimed.

The XLSX download has the clients shown, every promised check and every exception.

### Agree an exception

There's nothing new to learn. Open the finding, choose **Accept risk**, say why, and set a date to look at it again. The
check becomes an exception, and is missing again from that date.

### Problems outside what you promise

A check that isn't in a client's standard still runs, and its findings stay open. To say you've seen them and they aren't
yours to fix, open **Today**, choose **Old findings**, and pick **Not part of our service**. Checks that the standard
leaves out are marked there, client by client. A check the standard does promise still reads **Missing**, whatever anybody
says there, and only your team sees the decision.

### Put it in the monthly review

It's off until you choose it. Then the client's monthly review has a part called **What we promised**: the standard's
name, how many of its checks are met, and which are missing, agreed as exceptions or couldn't be read. An exception shows
only the check and when you'll look at it again. The page, the PDF and the workbook all have it.

Our own checks aren't in the review. It says how many more checks the standard has.

- **For every client on a standard**: tick **Show each client its own result** on the standard.
- **For one client**: open its **Our standard** page and choose **Show it**, or **Leave it out**. That beats what the
  standard says.
- **For one month**: untick **What we promised** when you review the month. A check you leave out of the month isn't named
  here either. The part then says how many of its checks the report doesn't cover.

The review's own **Accepted risks** part still says why each risk was accepted, and that your company accepted it, never who on
your team did. Leave that part out if the client shouldn't read it.

### Who can use standards

Administrators and team leaders make, change and delete standards. Everybody on the team who sees a client's findings
sees how that client stands, for the clients they're given. Whoever reviews a client's month chooses whether its review
shows it. Clients don't see these pages. Each change is in the activity log, with the checks added and taken out.

A standard changes no finding, alert or grade. [Client grades](client-grades.md) use the same rules for every client,
and the Grade page says how the two fit together.

## Our own checks

Every MSP has rules that no product knows about, such as "only finance opens the accounts mailbox". Turn a filtered report
into a check, and every client you choose is judged by it after each collection. It takes about two minutes, and there's
nothing to write but its name.

### Make a check

1. Open a report for any client, and filter it until only the rows that **shouldn't be there** are left.
2. Choose **Views**, then **Make a check of this**.
3. Give it two names: how things should be ("Only finance opens the accounts mailbox"), and what's wrong when they aren't
   ("Somebody outside finance can open the accounts mailbox").
4. Say how serious it is and what to do about it.
5. Pick every client, or client groups by **Settings → Client groups**, and save.

The page says what it finds at the client you started from before you save. The other clients are checked in the next few
minutes, from what's already collected.

Some views can't be a check, and the page says why: one cut to its first rows, one filtered by a single date or by a column
added from another report, and a table that's a log or a list of totals.

### Read the results

**Settings → Our own checks** has every check and how many clients pass it. A client's own results are under **Findings →
Our own checks**.

| Result | What it means |
|---|---|
| Needs attention | Something is on its list. Each row is a finding |
| Passed | The report was read in full in the last eight days, and nothing is on its list |
| Accepted | Everything it found is an accepted risk |
| Couldn't run | It can't be sure. It says why, and it never counts as passed |
| Not checked yet | It's new, or it was changed, and hasn't looked since |

A check couldn't run when the report wasn't read, was read only in part or is too old, when the client's licence lacks
what the filter looks at, or when the filter's table or column isn't in the report any more. A row where the filtered column says
"Unknown" counts as not known, not as fine. What the check found before stays open until it can look again.

What's there the first time is listed, and nobody is alerted. After that, a new finding goes out with your other alerts,
unless you untick **Alert us about new findings**. New critical and high ones are on Today too. They all say "our own
check".

To agree to one, choose **Accept risk** and say why. A critical or high one needs an owner and a review date.

You can also put a check in [our own standard](#our-own-standard), next to the built-in ones.

### What it doesn't change

Our own checks never change a [client's grade](client-grades.md). They aren't in the monthly review, the forms for
insurers, projects or the API either.

### Change or delete a check

- **A new name, severity or advice** changes only that.
- **A new filter**: open the report with the filter you want, choose **Make a check of this**, and pick the check under
  **Use this filter for a check you have**. It starts again. Things it still finds keep their history and accepted risks.
  The others are removed, and aren't counted as fixed.
- **Deleting it**, or taking a client off it, removes what it found there, with the accepted risks.

After an update, open **Our own checks** and look for any that couldn't run. If an update renames a column that a check
uses, the check says so and stops until you choose its filter again. If an update words a value in that column differently,
such as "Switched off" for "Disabled", the check can't always tell, so look at the ones that matter to you.

### Who can use our own checks

- **To make, change or delete one**, you need to manage client groups and see every client, and to be able to open the whole report
  everywhere. Each change is in the activity log.
- **Your team** sees a check at the clients they're given, if they can open its report there. Nobody else is told what it's called or what it found.
  In a standard they read "One of our own checks", as not known. Alert emails follow the same rule for each address with an account.
  A Teams, Slack or webhook post goes to the channel you chose, whoever is in it.
- **Clients** see a check only if you tick **Share it with clients**, and only where their portal shows Findings and that
  report. They read its names, what to do and their own rows, and not your reasons for accepting a risk.
