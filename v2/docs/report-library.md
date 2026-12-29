# Finding a report

**Reports** in the menu has every report on one page, and one search finds any of them. There are two kinds:

- **Reports** are whole subjects: MFA coverage, licence waste, mailbox sizes. *For clients* lists the ones worth sending.
- **Detailed reports** are behind them, about 1,400, each the answer to one question. "Who can search everybody's mail?"
  "Which leavers still have a licence?" "Which apps stop working this month?"

Detailed reports are for your team. A client login can't open them, and its own Reports page doesn't get longer because of
them.

## Find one

Open **Reports**, or press `g` then `r`. The box at the top of every page and the one on a client's Reports tab search the
same way.

- **Search** in your own words. It looks at names, descriptions and the words people use for the same thing, so "2fa" and
  "ownerless team" find what they should.
  You can ask a whole question, such as "who can read everyone's email", and a small spelling mistake doesn't matter.
  Reports come first, then **In more detail** has the detailed ones.
- **Browse** by group, such as *Admins and roles* or *Email security and delivery*. Under each group, **detailed** opens the
  detailed reports about it. Each line there is one page. The buttons beside it are other questions about the same data, each with its number.
- **For clients** lists only the reports made for the person who runs the business.
- **What are you doing?** is for when you have a task and not a question: *Someone is leaving*, *Suspected break-in*,
  *A renewal is coming*. *Answering support calls* is the one for a helpdesk. Each starts with the reports to open first, then has the detailed ones to go through in order.

Pick a client under **Show for** to see that client's numbers, or **All clients** to add them up. An orange number means
some of its rows need somebody.

Press **Favourite** on any report to keep it at the top of the page.

Some detailed reports were folded into a wider one that shows the same rows with a filter. Their old links, favourites and
schedules open that one with the filter on.

<!-- since 2.32.0 -->
## Find a person

The box at the top of every page finds people too. Type a first name, a surname or both, and people come before computers
named after them. Short names work: "Liz" finds Elizabeth. Type a computer's whole name to open the computer.

It finds clients by name, or by the kind of business where the name says it, such as "dentist" or "solicitors".
<!-- /since -->

## Read one

The line under the title says what it comes to, how many need dealing with first, and whether that's more or fewer than a
month ago. You can filter, sort, choose columns and open a row, as in any report.

| It says | It means |
|---|---|
| **0**, or *None found* | Everything it asks about was read, and there are none |
| **Couldn't be read** | Something it needs is missing, so there's no answer. The page says what |
| **Not available** | The client doesn't have the licence or service it's about |

It never says "none" when it can't tell.

## Send one

On a client's report: **Email this** sends it once, **Schedule** sends it regularly, and **Download** gives a PDF,
spreadsheet or CSV with the same rows. **All clients** opens the same question for every client you look after.

Some detailed reports are about one person, or could embarrass somebody if they were sent by mistake. Those stay on screen,
and the buttons that would send them aren't there.

They're marked **Team only**, in search results and on the report.

## Who sees what

The page follows the access you've already given people. Somebody who can't open email reports doesn't see email
reports here, in a list, a count or a search, and nobody sees a client they haven't been given.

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
