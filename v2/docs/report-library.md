# The report library

**Reports** has the pages you'd send to a client. The **Report library** has the detail behind them: over 1,600
specific reports, each the answer to one question. "Who can search everybody's mail?" "Which leavers still have a
licence?" "Which apps stop working this month?"

It's for your team. A client login can't open it, and *Reports* doesn't get longer because of it.

## Find one

Open **Report library** in the menu, or press `g` then `l`.

- **Search** in your own words. It looks at names, descriptions and the words people use for the same thing, so "2fa" and
  "ownerless team" find what they should.
- **Browse** by category, such as *Admin rights* or *Mailboxes*. Each line is one page. The buttons beside it are other
  questions about the same data, each with its number.
- **By job**, when you have a task and not a question: *Someone is leaving*, *Suspected break-in*, *A renewal is coming*,
  *Taking on a client*. Each is a short list to go through in order.

Pick a client under **Show for** to see that client's numbers, or **All clients** to add them up. An orange number means
some of its rows need somebody.

**Pin** a report to keep it at the top of the library.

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

## Who sees what

The library follows the access you've already given people. Somebody who can't open email reports doesn't see email
reports here, in a list, a count or a search, and nobody sees a client they haven't been given.

## Where the rows come from

The library asks for no new permissions. Its reports use what Office Sentry collects each night, some of it read only for
the library: see [what Office Sentry reads](what-office-sentry-reads.md). The numbers are counted after each collection, so a
report that a new version adds may stay empty until the next one.

<!-- since 2.29.0 -->
A few reports stay empty until you've ticked that the client has been told, under **Extra data** on their *Settings* tab.
Two of them are about devices:

- **Apps on each company computer**: which computers have an app, which are missing what the others have, and each one's
  memory and Windows edition. Only computers Intune marks as the company's: never a phone, a personal device or one
  whose owner isn't known. At least 50 computers are read each night, so a large client takes up to a week the first
  time.
- **Work apps on phones**: who uses Outlook, Teams and other apps under an app protection policy, and who reads work mail
  without one. Never the phone's name or its other apps.
<!-- /since -->
