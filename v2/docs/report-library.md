# The report library

**Reports** has the pages you'd send to a client. The **Report library** has the detail behind them: about 1,500
specific reports, each the answer to one question. "Who can search everybody's mail?" "Which leavers still have a
licence?" "Which apps stop working this month?"

It's for your team. A client login can't open it, and *Reports* doesn't get longer because of it.

## Find one

Open **Report library** in the menu, or press `g` then `l`.

- **Search** in your own words. It looks at names, descriptions and the words people use for the same thing, so "2fa" and
  "ownerless team" find what they should.
  <!-- since 2.30.0 -->
  You can ask a whole question, such as "who can read everyone's email", and a small spelling mistake doesn't matter.
  **Ready to send to a client**, above the results, has the finished reports on that subject.
  <!-- /since -->
- **Browse** by category, such as *Admin rights* or *Mailboxes*. Each line is one page. The buttons beside it are other
  questions about the same data, each with its number.
- **By job**, when you have a task and not a question: *Someone is leaving*, *Suspected break-in*, *A renewal is coming*,
  *Taking on a client*. Each is a short list to go through in order.

<!-- since 2.30.0 -->
*Answering support calls* is the list for a helpdesk.
<!-- /since -->

Pick a client under **Show for** to see that client's numbers, or **All clients** to add them up. An orange number means
some of its rows need somebody.

**Pin** a report to keep it at the top of the library.

<!-- since 2.30.0 -->
Some reports were folded into a wider one that shows the same rows with a filter. Their old links, pins and schedules open
that one with the filter on.
<!-- /since -->

## Read one

The line under the title says what it comes to, how many need dealing with first, and whether that's more or fewer than a
month ago. You can filter, sort, choose columns and open a row, as in any detail report.

| It says | It means |
|---|---|
| **0**, or *None found* | Everything it asks about was read, and there are none |
| **Couldn't be read** | Something it needs is missing, so there's no answer. The page says what |
| **Not available** | The client doesn't have the licence or service it's about |

It never says "none" when it can't tell.

## Send one

On a client's report: **Email this** sends it once, **Schedule** sends it regularly, and **Download** gives a PDF,
spreadsheet or CSV with the same rows. **All clients** opens the same question for every client you look after.

Some reports are about one person, or could embarrass somebody if they were sent by mistake. Those stay on screen, and the
buttons that would send them aren't there.

<!-- since 2.30.0 -->
They're marked **Team only**, in search results and on the report.
<!-- /since -->

## Who sees what

The library follows the access you've already given people. Somebody who can't open email reports doesn't see email
reports here, in a list, a count or a search, and nobody sees a client they haven't been given.

## Reports that wait until the client has been told

A few reports keep more than the client was told when they approved Office Sentry. They stay empty until somebody ticks
that the client has been told, on the client's **Settings** tab under **Extra data**, or for many at once in
**Settings**, **Extra data**. There's a message ready to send, and nothing new to approve.

Three of the logs behind them are Microsoft's own:

| Log | First reading goes back | Needs |
|---|---|---|
| Changes made in Intune | A year | Intune |
| Accounts Entra creates and removes in other apps | 30 days, all Microsoft keeps | Entra ID P1 |
| Changes to Windows 365 Cloud PCs | A year, or as far as Microsoft has it | Windows 365 |

They're kept for a year. They say who changed what and when, and which settings. What a setting was and became is only
kept for Intune's compliance rules: anywhere else it could be a password, a key or a script. Only your team sees these
reports, and they can't be emailed.

The [audit log add-on](audit-log-addon.md) keeps more too: changes to SharePoint sites, lists and labels, to mailboxes and
distribution lists, and to Exchange's own settings. They start from when you ticked that the client was told, and are kept
as long as the rest of what the add-on reads.

Switch it off for a client and nothing more is kept. **Also delete what was kept** is ticked for you.

## Where the rows come from

The library asks for no new permissions. Its reports use what Office Sentry collects each night, some of it read only for
the library: see [what Office Sentry reads](what-office-sentry-reads.md). The numbers are counted after each collection, so a
report that a new version adds may stay empty until the next one.

A few reports stay empty until you've ticked that the client has been told, under **Extra data** on their *Settings* tab.
Two of them are about devices:

- **Apps on each company computer**: which computers have an app, which are missing what the others have, and each one's
  memory and Windows edition. Only computers Intune marks as the company's: never a phone, a personal device or one
  whose owner isn't known. At least 50 computers are read each night, so a large client takes up to a week the first
  time.
- **Work apps on phones**: who uses Outlook, Teams and other apps under an app protection policy, and who reads work mail
  without one. Never the phone's name or its other apps.
