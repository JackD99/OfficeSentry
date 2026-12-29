# Your day in Office Sentry

What's new, what's yours to do and what's coming up, across every client you look after. This is for your team. What your
clients see is in [Client portal](client-portal.md).

## The menu

The menu has *Today*, *Planning*, *Clients*, *Reports* and *Settings*. You only see the pages your role opens.

| Place | Pages |
|---|---|
| **Today** | Today, My work, Old findings and What changed |
| **Planning** | *Coming up* (everything, only renewals, or only Microsoft's changes), *To propose* (by client or by project), *To send* (what goes out, and reviews to approve) and *Seats to bill* |
| **Clients** | Every client, the ones that need somebody first |
| **Reports** | [Every report on one page](reports.md) |

The pages of a place are linked at the top of each, with how many are waiting, such as *My work 28*. There's no number while
the figures are being worked out. Changes save as you choose them, with *Undo*.

*Make this my home page*, or your *My account* page, picks where you land after signing in and where the logo goes.

## Today

One line for each thing: how serious it is, the client, what happened and when. Press a line to deal with it, *Seen* to clear
it, or "…" to hand it on or snooze it until tomorrow morning or for a week.

- **Needs review**: critical and high findings that are new or came back.
- **Coming up**: what to act on now or this week.
- **Waiting for data**: collections that failed or are out of date, and access not granted yet.
- **Fixed** and **Snoozed** are folded below.

Lines handed to you sit together at the top, with who handed them on. Critical and high findings stay there until they're
fixed, accepted as a risk or handed on, however old.

A line is new until you open it, press *Seen* or *Mark all as seen*, or it has been there for 30 days. That's yours alone: it
changes nothing for your colleagues. A line you've seen is new again if the finding is fixed and comes back.

Until the first collection has run, admins see the **Get started** checklist here instead.

**By email:** an admin can send Today's list to the team every weekday morning, under *Planning → To send*.

## Helpdesk

Made for answering the phone. It's where First line starts, and anybody else can open it by searching for *helpdesk*.

- *Who's calling?* finds people as you type, by a first name and part of the client's name. Enter opens the first match.
- Below it are Microsoft's outages at the clients you're given, or a line saying there are none and how many clients
  couldn't be checked.
- Then the last eight people and devices you opened. Nobody else sees that list, and *Clear* empties it.

## My work

Everything handed to you, at every client you see, until it's done: findings (one line for each check at each client), things
on Coming up, failed collections, access not granted yet and clients' replies. Give a job a day to do it by, and what's past
its day comes first. Paused clients' work isn't listed, but the page names those clients. Clients never see any of it.

If you've picked a client group, the page says how many of your jobs are at clients outside it.

**Work by person** shows the same list for each colleague, for anybody who can annotate findings: how many jobs, at how many
clients, and how many are past their day. Tick several to hand them to a colleague together, to cover someone who's off. What
that colleague can't open stays where it is, and the page says so. Work whose holder has left or lost access is listed as
*needs someone else*.

**One job has one owner.** Something on Coming up and the finding about it are the same job, such as a lapsing subscription, a
nearly full mailbox or an app's last secret. Hand it on, date it, snooze it or mark it as in hand on any page, and every page
says the same.

## Coming up

What falls due in the next 90 days across your clients, sorted into *Act now*, *This week*, *This month*, *Later* and *No
date*:

- subscription renewals and trials;
- app secrets and certificates, and those that expired in the last 30 days;
- Apple's push certificate and tokens in Intune. Without the push certificate, no iPhone, iPad or Mac can be managed;
- teams and groups about to expire, and mailboxes nearly full;
- DMARC still at p=none;
- accepted risks whose review date comes up;
- what Microsoft is switching off that something at the client still uses, and people who can only use a text or voice code;
- domain names that run out, once you turn on [domain lookups](reading-microsoft-365.md#domain-names-and-renewals);
- people who are leaving, once somebody has [set their last day](people-and-devices.md#somebody-is-leaving). Only staff who
  can open that client's people see them here.

*Act now* is only for what has stopped working, or stops by tomorrow. Everything else goes by the days it has left. What costs
nothing when it's missed, such as an old secret that's been replaced, is never more urgent than *This month*. Something whose
finding you've accepted as a risk isn't listed: its review date is.

Each row says who it's with. Its *More* menu hands it to a colleague, sets a day to do it by, or marks it as in hand. When a
subscription renews, the next renewal starts with nobody. The list filters, downloads as PDF, XLSX and CSV, and can come as a
[weekly email](sending-reports.md#emails-for-your-team).

## Microsoft's changes

*Planning → Coming up → Microsoft's changes* has the work for what Microsoft is switching off, across every client you see:
each change by date, the clients it affects, how many people or devices, who has it, and how many clients are planned or
finished. A client that couldn't be checked says *Not checked*, and why. A few changes are ones Office Sentry can't look for, and
they're listed so nobody forgets to ask.

Open a change to mark each client *Planned* or *Finished*, hand it to a colleague, or copy a short note for the client with
their own number in it. Office Sentry doesn't send it. Changing the wording for every client needs *Accept risks and annotate*
at all of them.

## When it's Microsoft's fault

**An outage** shows as one line, such as *Microsoft is having trouble delivering mail, since 23 December*, at the top of Today
and the office board, on each affected client's Overview, and on a person's page when it's about something they use. Thirty
clients with the same incident are one line. It's read about every 15 minutes. Clients don't see it.

**When the same data stops at most clients on one night**, there's one message instead of a line and an alert for each: *This is
probably Microsoft, not your setup*. It says what stopped, at how many clients, and which reports still work. It isn't counted
against any client. An expired certificate, withdrawn consent, a missing licence or too many requests never count. It links to
the [known problems](known-problems.md), and *Settings → Support* has a report written for you to check and post, with no
client in it.

## To propose

What to raise with each client: subscriptions that have lapsed, projects to propose, renewals in the next 30 days and unused
licences, with how many reviews wait to be approved. Account managers start here.

**By project** groups each client's failing checks and missing licences into the projects that fix them, such as *Identity and
Conditional Access* or *Windows upgrade*, worst first, with the findings behind each, the size of the job and a rough estimate.
Smaller jobs are listed as quick fixes on the client's page. Mark each project Proposed, Agreed or Declined with a note, and
download a proposal PDF for the client without the notes or estimates. Accepted risks don't count, and a project drops off once its
findings are fixed.

**Check a prospect** looks at a domain that isn't a client yet, from public information only: whether Microsoft knows it as a
Microsoft 365 domain, how its people sign in, who receives its mail, and its SPF, DMARC, DKIM, MTA-STS and TLS-RPT records. It
opens with a verdict and what to raise, and makes a branded PDF for the meeting. It needs *Update projects*.

## Findings

A client's *Findings* tab has one line for each problem, worst first, with how many it affects and who has it. Open one for what
to do, where in Microsoft to do it, and the people or devices. *Full list* shows every finding as a table.

**A finding's sheet** has the evidence, its history, where else the same check fails, and the fix as steps. From there you can:

- keep a note and hand it to a colleague who sees that client;
- **Copy for a ticket**, or *Email the contact*, which opens your own mail app;
- open the same thing in Microsoft's admin centre, with your own Microsoft sign-in. Where Microsoft has no address for one
  thing, the link opens the nearest page and says what to search for.

Notes and hand-offs stay with your team. They're never on a client's pages, in a report or in an email.

**Accept risk** needs a reason, and can have a review date when it comes back. A critical or high one needs both a review date and
someone on the team to look after it. If it's fixed and comes back, it's open again until somebody accepts it again. Accepted
risks leave the totals and get a section of their own. Second line, Team leader and Administrator can accept risks to
start with.

**Group by** puts findings under the check, or under the person, device or item they're about, so an account that six checks flag
reads as one job. *One ticket* copies everything about one of them. A line says when one piece of work closes several.

**Who would notice** says who turning a setting off would reach, from the client's own data, such as accounts that signed in
with SMTP AUTH in 30 days. It says nothing when that couldn't be read, and never says a setting is safe to turn off.

A finding that later collections couldn't check stays open and says *Not re-checked since*. For an account that looks like an
emergency, directory sync or service account, the finding says what to do instead when the usual advice would lock someone out.
When an update of Office Sentry changes what a check looks for, the findings it opens or closes the first time aren't alerted or
counted as new or fixed.

### Old findings

*Today → Old findings* has everything open for over 90 days at the clients you see, by check. Tick the clients and decide once:

- **Hand to someone**, with a date to do it by.
- **Plan as a project**, where there's enough work for one.
- **Accept the risk**, always with a reason and a review date.
- **Not part of our service**, with a note for the team. The findings stay open and count as before, and clients aren't told.
  *Not in the standard* marks the clients whose [standard](standards-and-checks.md#our-own-standard) leaves the check out.

A page then says how many findings at which clients it covers. Nothing is saved until you say so. *Decided lately* undoes a
decision. A finding comes back to the list when whoever has it leaves, its project is declined, or the risk reaches its review
date.

## Search

Press `/` (or Ctrl+K, ⌘K on a Mac), or click *Search*, on any page. It finds clients, people, mailboxes, groups, sites, devices,
apps, domains, licences, sign-in addresses, forwarding addresses, reports, settings and your saved views, and only what you can
open.

- Type what you'd say. "Alfie from Contoso" finds the Alfies at Contoso, and "north mfa" opens that report for that client. Add
  `pdf` or `xlsx` for the file.
- Enter opens the highlighted row. The last row searches everything for what you typed.
- Names spelt almost the same are offered under *Did you mean*, never mixed with real matches.
- A Teams phone number finds who has it, when numbers are shown in full (*Settings → Data retention*).
- While it's empty, it lists the reports you viewed last.

**Shortcuts:** `?` on any page lists them. `j` and `k` move through a table, Enter opens the row, and `g` then a letter opens a
page (`g c` Clients, `g r` Reports, `g y` My work).

## Move between clients

**Switch client**, beside a client's name, opens the page you're on for another client. It lists the ones you opened last first.
Pick a **client group** at the top of Clients, What changed or Reviews to see only those clients, there and on My work, Coming up and
Projects.

## Office board

*Office board*, in the "…" menu on Clients, is one dark, full-screen page for the office TV. Each client is a tile with its grade, open
critical and high findings and Secure Score, or a word when something needs someone, such as *Not read* or *Out of date*. Those come
first. The page reloads itself every 5 minutes.

It shows only what the person signed in may see, so sign the TV in with an account that holds only what the board should show.
Like any session it ends after `OFFICESENTRY_SESSION_HOURS` (8 unless you set it).
