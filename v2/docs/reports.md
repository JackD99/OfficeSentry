# Finding and reading reports

**Reports** in the menu has every report on one page, and one search finds any of them. There are two kinds:

- **Reports** are whole subjects: MFA coverage, licence waste, mailbox sizes. [Every report](report-list.md) says what each one
  shows.
- **Detailed reports** are behind them, each the answer to one question. "Who can search everybody's mail?" "Which leavers still
  have a licence?" They're for your team: a client login can't open them.

## Find one

Open **Reports**, or press `g` then `r`. The box at the top of every page searches the same way.

- **Search** in your own words, or ask a whole question, such as "who can read everyone's email". "2fa" and "ownerless
  team" find what they should, and a small spelling mistake doesn't matter. Reports come first, then **In more detail** has the
  detailed ones.
- **Browse** by group, such as *Admins and roles* or *Email security and delivery*. Under each group, **detailed** opens the
  detailed reports about it. Each line there is one page, and the buttons beside it are other questions about the same data.
- **For clients** lists only the reports made for the person who runs the business.
- **What are you doing?** starts from a task: *Someone is leaving*, *Suspected break-in*, *A renewal is coming*. *Answering
  support calls* is the one for a helpdesk.

Pick a client under **Show for** to see that client's numbers, or **All clients** to add them up. An orange number means some of
its rows need somebody.

**Favourite** keeps a report at the top of the page. Your favourites and the last reports you opened are yours alone.

A client's own **Reports** tab lists every report with what it says about that client. *Needs somebody* narrows it to the
reports whose figure is a problem. Reports with nothing to show for that client are in one closed line at the end, with why.
One that couldn't be read keeps its place, marked *Not read*.

<!-- since 2.32.0 -->
## Find a person

The box at the top of every page finds people too. Type a first name, a surname or both, and people come before computers
named after them. Short names work: "Liz" finds Elizabeth. Type a computer's whole name to open the computer.

It finds clients by name, or by the kind of business where the name says it, such as "dentist" or "solicitors".
<!-- /since -->

## Read one

Most reports open with a sentence or two: what matters now, then what changed in the last 30 days. "Of the 23 devices that need
attention, 2 belong to Global Administrators. Since 24 November, 2 have been fixed." Every number opens exactly the rows it
counts.

| It says | It means |
|---|---|
| **0**, or *None found* | Everything it asks about was read, and there are none |
| **Not checked**, or **Couldn't be read** | Something it needs is missing, so there's no answer. The page says what |
| **Not available** | The client doesn't have the licence or service it's about |

It never says "none" when it can't tell, and a device that has gone from the list isn't called fixed. **Last read** says how old
the data is, and [**Refresh now**](reading-microsoft-365.md#see-when-a-report-was-last-read-and-read-it-again) reads it again.

*Show as it was on* shows a report as the client was at the end of an earlier day, as far back as the kept data goes.

### Graphs

Select the small line beside a figure to open it as a graph. Each change on it names the rows that joined the count and the ones
that left, and why. *Show the 9 rows* opens exactly those, as they were that day.

- **What's left** shows how much of a job is still to do, such as devices still to make compliant.
- **Day by day** shows the last 30 days of sign-ins, admin changes, mail or file access as bars. Select a day to see what stood
  out on it, and what else happened at the client that day.
- A day with no data is drawn differently from a day when nothing happened. Clients don't see these graphs.

## Open a row

A row about a person, mailbox, group, site or device opens [its page](people-and-devices.md). Any other row opens its details beside
the table: every column, what its result means and what else in the report is about the same thing.

- **How long it's been like this**, such as "Not compliant since 3 December 2026 (22 days)".
- **The 3 days before and after**: what else happened to that account, from the reports you can open.
- **While it was off**: on *Admin activity*, for how long a Conditional Access policy was off, who turned it off and on again, and
  who signed in without MFA meanwhile. Names only show to people who can open *Activity history*.
- **Whose network an address is on**, such as "Example Hosting, a hosting company". No address is sent anywhere to find that out, and
  it never says whether one is a VPN.
<!-- since 2.32.0 -->
- **The other rows about the same thing**, from each other table in the report, the worst first.
- **Who or what it's about**: the top of that person's, device's, mailbox's, group's or site's own page.
- **The sign-ins behind a figure**, on *Conditional Access in practice* and *Sign-in activity*: the newest five, for people who
  can open *Activity history*.
- **What a Conditional Access policy is set to**, and what to do before switching a report-only one on.
- **Copy for a ticket** copies the whole row as text, with when the data was read and a link.
- **The arrows at the top**, or `j` and `k`, go to the next and previous row without closing the details.
<!-- /since -->

The details have an address you can share with anyone who can open the report. It holds no name or email address.

## Change what a table shows

| To | Use |
|---|---|
| Show only some rows | *Filter*. It also has **Who** (Global Administrators, people who have left) and **Since** (new, fixed or changed in 30 days) |
| Leave a value out | The eye beside it in *Filter* |
| Keep only the first 10, 25, 50 or 100 | *Rows* |
| Hide or move a column | *Columns*. *Usual order* puts them back |
| Drop a whole table | *Columns → Leave this table out* |
| Count by another column | The title over the chart, such as *By operating system*, or *Count by* in *Columns* |
| See what another report knows about the same rows | *Columns → Add a column from another report*, up to 6 |

The PDF, XLSX, CSV, saved views and emails show what the page shows. Headline figures still count every row. A long table shows
its first rows, with *Show more* and *Show all*. The search, filters, counts and downloads still cover all of them.

In a column from another report, *Not listed* means that report was read and doesn't have the row. *Not known* means it couldn't
be read. Rows are matched on Microsoft's ID, never on a name, and somebody who can't open the other report doesn't see its column.

## Save and share

- **Views** saves the filters, columns and sort by name, for any client. Change something and it reads as changed, with *Update*,
  *Save as new* and *Back to saved*.
- **Views → Make this the team's default** opens the report that way for everybody. It needs *Settings*. *Settings → Report defaults*
  lists them.
- **Copy** puts the rows shown on the clipboard as a table, for a ticket, an email or a spreadsheet.
- **Download** gives a PDF, spreadsheet or CSV with the rows and columns shown.
- **Email this** sends it once. **Views → Email this view on a schedule** sends it regularly
  ([Sending reports](sending-reports.md)). On a detailed report, that's **Schedule**.
- **Views → Make a check of this** turns a filtered report into [a check of your own](standards-and-checks.md#our-own-checks).

Some detailed reports are about one person, or could embarrass somebody if they were sent by mistake. They're marked **Team only**,
and the buttons that would send them aren't there.

## What changed

*What changed*, under Today, covers every client for the last 7, 30 or 90 days. A client's own *Changes* tab covers any two days
the kept data reaches back to.

- It has key figures then and now, new and fixed findings, changes to admins, accounts, Conditional Access, forwarding, apps,
  devices and groups, and a comparison of every report, row by row.
- Policies that stopped, new admins, mail forwarded outside and MFA lost come first.
- A setting changed and put back in between shows as *No net change*. *Activity history* has the steps.

Two more views are on a client's *Changes* tab, for your team:

- **Day by day** is the client's year, month by month, for a review meeting: findings, admin changes, reports sent, failed
  nights and your notes. It downloads as PDF, XLSX or CSV.
- **Sign-in and admin logs** (*Activity history*) has every sign-in and directory audit event Office Sentry has read, kept
  [beyond the 30 days Microsoft keeps them](../DEPLOY.md#how-long-data-is-kept).

## Who sees what

Every page follows the access you've given people. Somebody who can't open email reports doesn't see them here, in a list, a
count or a search, and nobody sees a client they haven't been given.

## The extra detail

Some reports name what others only count, such as the apps on each computer or who changed what in Intune. They're on for
every client, with nothing new to approve. To switch them off for one client, open its **Settings** tab, **What's
collected**; for several at once, tick them in **Settings**, **What's collected**. Both pages have the full
list, and [What Office Sentry reads](what-office-sentry-reads.md#the-extra-detail) has it in your clients' words.

Three of the logs behind them are Microsoft's own:

| Log | First reading goes back | Needs |
|---|---|---|
| Changes made in Intune | A year | Intune |
| Accounts Entra creates and removes in other apps | 30 days, all Microsoft keeps | Entra ID P1 |
| Changes to Windows 365 Cloud PCs | A year, or as far as Microsoft has it | Windows 365 |

They're kept for a year. They say who changed what and when, and which settings. What a setting was and became is only
kept for Intune's compliance rules: anywhere else it could be a password, a key or a script. Only your team sees these
reports, and they can't be emailed.

[The audit log](audit-log-addon.md) keeps more too: changes to SharePoint sites, lists and labels, to mailboxes and
distribution lists, and to Exchange's own settings. They start from the first reading with the extra detail on, and are kept
as long as the rest of the audit log.

Switch the extra detail off for a client and nothing more is kept. **Also delete what was kept** is ticked for you.

## Where the rows come from

The detailed reports ask for no new permissions. They use what Office Sentry collects each night, some of it read only for
them: see [what Office Sentry reads](what-office-sentry-reads.md). The numbers are counted after each collection, so a
report that a new version adds may stay empty until the next one.

Two of the reports made from [the extra detail](#the-extra-detail) are about devices:

- **Apps on each company computer**: which computers have an app, which are missing what the others have, and each one's
  memory and Windows edition. Only computers Intune marks as the company's: never a phone, a personal device or one
  whose owner isn't known. At least 50 computers are read each night, so a large client takes up to a week the first
  time.
- **Work apps on phones**: who uses Outlook, Teams and other apps under an app protection policy, and who reads work mail
  without one. Never the phone's name or its other apps.
