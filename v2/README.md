# Office Sentry: technical reference

Read-only Microsoft 365 reporting for MSPs: nightly snapshots of every
client's Microsoft 365, cross-client rollups, month-over-month changes and
branded client reports. The [root README](../README.md) is the product page
with screenshots; this page lists every feature in detail. Running it on a
server is in [DEPLOY.md](DEPLOY.md), and on Portainer, a NAS, Kubernetes or a
cloud in the [deploy guides](docs/deploy/README.md). Changing the code is in
the [developer guide](../DEVELOPING.md).

**Read-only by design.** You register one multi-tenant Entra app, once, and
each client's admin opens a consent link to add their tenant: there is no app
or device-code step per client. The app asks only for read permissions, the
Graph client has no write methods, and the Exchange client only runs an
allow-listed set of `Get-` cmdlets. The certificate's private key is encrypted
in the database, never kept as a file; only the public `.cer` can be
downloaded, by people who manage settings. Report emails sent through
Microsoft 365 go from a mailbox in your own tenant, through a separate
send-only app.
The audit log's own app also starts and stops the activity feed of each client who approves it: its only calls that aren't reads.
Microsoft Purview's rules are read the same way as Exchange's, with a list of `Get-` commands of its own.

**Certificates and extra access are watched.** People who manage settings see
a banner, and the team gets an email and an alert, 60, 30 and 7 days before a
certificate Office Sentry signs in with (an app connection's, the mail app's or
the sign-in app's) expires. *Settings → App connection → Replace certificate*
adds a new one next to the old, tests it and switches without stopping
collection; [SECURITY.md](../SECURITY.md#if-a-certificate-or-key-leaks) has the
steps for a leaked key. A client whose tenant gave the app more than the
read-only permissions, or any admin role besides Global Reader, shows as
needing attention on its *Settings → Manage* page and in *Client settings*.

## Reports

- **Monthly Security & Licensing Review** (`/tenants/<id>/report`): two summary
  pages that open with what needs a decision (up to three points in the client's
  words, each with why it matters, what you're asking and when it was last
  checked), then key figures with their 4-week change, findings found and fixed
  each month and what was done, then an appendix with the detail: what
  changed, the Secure Score trend, failing checks with affected accounts and
  recommendations, licence waste in money, passing checks, checks that the
  client's licences can't support, and data freshness. The *Summary PDF* (and the
  "Monthly review: summary only" option in plans and schedules) is the two
  summary pages on their own. The page, the PDF, the email and the client's home
  page open with the same points in the same order. On the page each one links to
  its evidence and back; on a phone the evidence opens under it.
- **Reports** (`/reports`): every report on one page, in short groups with plain names (Sign-in and MFA, Mailboxes, Licences and
  usage...), opened for one client or across all of them. Point at a report, or
  move to it with the keyboard, to see what it shows; *Show descriptions* says it beside every name. *What are you doing?* (*By
  question* for a client's people) starts from a job, or what somebody wants to know. *For clients* lists only the ones worth
  sending a client. Your favourites, reports you opened recently, custom reports and saved views come first, a line each; *Clear*
  empties the recent ones. The search also finds clients and settings. It knows the short
  forms people type, such as CA sessions, PIM or EXO, and takes a whole question:
  "who hasn't used their licence" finds *Licence waste*. When no report has every
  word, it shows the closest ones and says so.
- **Detailed reports** (staff): about 1,400 of them behind the main reports, each one question asked of rows
  Office Sentry already has ([how it works](docs/report-library.md)). An entry is a named set of filters on a main
  report's table, or on a *source*: a table built only for them (`reports/specific/*_tables.py`). It has the
  permissions of what its rows come from, and a source can be kept to staff, to one client at a time or out of emails.
  Entries are in 15 categories, each with topics, and those that ask different things of one table share a page.
  Counts are made after each collection. "None" is only said when everything the entry reads was read.
  `reports/specific/entry.py` says how to write one, and `tests/test_library_rows.py` fails for one that has never
  found anything.
  `reports/specific/retired.py` lists the ones folded into another: add a report there when you take it out, so old links,
  favourites and schedules open the rows it had. An entry that is only a filter on another one belongs there.
  The addresses they had as the *Report library* (`/library`, and `g l`) still work.
- **One search** (`web/report_search.py`): the Reports page, a client's Reports tab and the box at the top of every page
  find the same reports in the same order, main ones first. The number of reports is `library.count()` everywhere, and
  the number of detailed ones is `specific.count()`; they're never added together.
- **Clients** (`/`): a row for every client you look after, with every figure of the
  monthly review in it, the ones that need somebody first. The counts above the
  list narrow it: critical or high findings, a Secure Score that fell, MFA under
  75%, and data that isn't up to date. A figure opens the rows it counts, *Columns*
  hides what you don't read, and each row has its review as a PDF. *Download*
  covers every client in the list. "…" holds the office board, connection health,
  prospect check and adding a client.
  Its *Change report* menu swaps the table to any other report for every client
  (`/across/<report>`): the insurance evidence pack and every detail report
  (its headline figures as the columns), limited to the clients you can see.
  Each says which clients it covers, the date of their data and how the rows are
  ordered. On a detail report, selecting a client names the first few rows to look
  at and links to the rest; a client without data says why and when it was last
  collected. A group with one client shows that client's figures instead of a
  comparison. New detail reports appear automatically, and `/across/review` opens
  the Clients page.
  **Every row** (`/across/<report>/rows/<table>`) stacks every client's rows of one table of
  a detail report under a Client column, with the same filters, sorting, saved
  views and PDF, XLSX and CSV downloads (filtered and sorted first, then up to
  10,000 rows a table; it says when it stops there). The worker keeps those rows ready,
  and the page says so when a client's are older. **Checks** (`/across/checks`)
  lists the problems most clients have first, with the clients each one is at:
  open one for what to do and a link to each client's findings. *Squares* shows
  every check for every client in one grid instead, a square per check, and
  *Category* names the checks of one area. A failing or accepted square opens
  that client's findings, and there are XLSX and CSV downloads.
  **Over time** (`/across/over-time`) shows one measure for every client month
  by month over the last 12 months: open critical and high findings, Secure
  Score, users with MFA or unassigned paid licences. Each value is taken at the
  month's end and shaded by how good it is, with the number always shown. The
  clients that slipped come first, then the worst now, with how many improved
  and slipped and the total or average across them. XLSX and CSV downloads have
  every month; a phone shows the last three. It's built from the figures and
  findings Office Sentry already keeps, so nothing new is read from Microsoft.
  **Our work this quarter** (`/across/our-work`, for people who see findings)
  counts what the team got done over the three months ending this one, or the
  three before: findings fixed (resolved in the quarter and not back since),
  how many were critical or high, risks accepted, and Secure Score, users with
  MFA and unused paid licences as the quarter began and as it ended. It's
  broken down by client, month, check and the person each fixed finding was
  handed to, with an XLSX of every table, a branded PDF for the management
  meeting and a *PDF without names* (clients as Client 1, Client 2, and no team
  names) to show a prospect. Built from what Office Sentry already keeps.
  It also says how the findings were fixed: put right, removed with the
  account, device or app they were about, or no longer relevant. One that
  closed before Office Sentry kept that is counted as not known.
  **Every report for all clients** has a line above its table. When four
  clients or fewer hold at least half of what's to review, it names them. Then
  it says how many clients have fewer, more or the same number to review as 30
  days ago. Each count opens the table with only those clients. The *Since*
  column has each client's own difference, on the page and in the PDF, XLSX
  and CSV. It's blank for a client whose data couldn't be compared, and while
  the worker is still working out a client's changes after an update.
  **One app, every client** (`/across/one-app`, for people who see app
  reports) looks an app up by part of its name or by its Microsoft app ID, for
  the day a supplier says its app was broken into. It lists every client that
  has it: whether it's switched on, its application and delegated permissions
  and who approved them, the secrets and certificates added to it there, when
  it last signed in (Entra ID P1) and when Office Sentry first saw it. Clients
  whose apps couldn't be read, or not in the last 36 hours, are listed
  separately and never counted as not having it. A client's name opens the
  app's row there. PDF, XLSX and CSV downloads. It's as recent as each client's
  last collection, and only covers the clients you can see. To link to an app,
  use `/across/one-app?app=<app ID>`.
  **Our standard** (`/across/standard`, for people who see findings) shows each
  client against the checks you promise at its service level: met, missing,
  slipped in the last 30 days, agreed as an exception (an accepted risk), or
  not read, which never counts as met. Set the standards up under *Settings →
  Our standards* and give each to client groups. If you choose to, the
  client's monthly review says what you promised and how it stands
  ([Our own standard](docs/our-standard.md)).
  **Our own checks** (`/admin/own-checks`, for people who manage client groups)
  turn a filtered report into a check: *Views → Make a check of this* on any
  report. After every collection each client it's for passes, fails or couldn't
  run, with its findings under *Findings → Our own checks*, on Today and in
  alerts. They can be part of our standard, and are never in a grade, a monthly
  review or the API. A client sees one only if you share it
  ([Our own checks](docs/own-checks.md)).
  **Backup products** (`/across/client-backups`, for people who see app
  reports) says which backup product each client has connected to Microsoft
  365, whether its app is switched on and when it last signed in, for when an
  insurer asks. Clients with none, or whose product hasn't signed in for over
  7 days, come first. It shows a product is connected, **not** that a backup
  worked or can be restored. A product is recognised by its app ID, and only
  where its maker or Microsoft publishes that: AvePoint, Barracuda,
  ConnectWise (SkyKick), IBM, NetBackup and Alcion. Others, such as Datto and
  Veeam, are suggested when an app is named like one, and anyone who manages
  every client can add one with a click or by its app ID. Microsoft's own
  Microsoft 365 Backup and products that sign in with a user account don't
  show. The insurance evidence says what was found beside the backup question
  and leaves the answer to you. PDF, XLSX and CSV downloads.
  **Microsoft's baseline** (`/across/microsoft-baseline`, for people who see
  findings) shows how many of Microsoft's recommended settings each client
  meets, and how many clients meet each setting. A number under a setting opens
  those clients. The XLSX has every client and setting, and the settings Office
  Sentry can't read.
- **What changed** (`/changes`, and each client's *Changes* tab): a standalone
  month-over-month report for the last 7, 30 or 90 days, or, on a client's
  *Changes* tab, between any two days the kept data reaches back to. It covers
  key figures then and now, new and fixed findings, admin, account, Conditional
  Access, forwarding, app, device and group changes, and a row-by-row
  comparison of every detail report. Each person sees the changes in the
  report areas they open on that client, and findings only with findings.
  Across every client it opens with one sentence, names the clients that
  couldn't be compared and why, and says "No net change" where nothing differs
  between the two dates: a setting changed and put back in between shows in
  *Activity history*, not here. A client's own page names both dates.
  Each client's line says what changed in a sentence: Conditional Access
  policies that stopped, new admins, mail forwarded outside and MFA lost come
  first, and what's left is counted at the end. Each part opens the changes it
  counts on that client's page, and only mentions reports you can open there.
  A client's own page puts key changes together by who or what they're about: a
  new starter's account, licence and laptop are one entry. *By day* lists the
  same changes by when they came. Some have no exact time from Microsoft, so
  those say which two reads they came between. New findings on an account, a
  device, a group, a site or a domain that arrived in the period are marked,
  and fixed ones say how they were fixed. People who set up MFA, or no longer
  have it, are key changes too.
- **Downloads**: the reports above have CSV and XLSX. Values from clients can
  never become spreadsheet formulas.
- **Copy**: a report table's *Copy* button puts the rows shown (after its
  filters and search) on the clipboard with their headings, as a table to paste
  into a ticket, an email or Teams, or into a spreadsheet.
- **Activity history** (`/tenants/<id>/activity`, a client's *Changes →
  Sign-in and admin logs*, staff only): every sign-in and directory audit event
  Office Sentry has read, kept beyond the 30 days Microsoft keeps them
  (sign-ins 180 days, daily summaries 25 months, audit events 7 years by
  default): how far back each is detailed, the last 30 days, sign-ins per day,
  each month with a CSV of every sign-in, and admin changes worth a second
  look. Each person's page shows their sign-ins by month from it.
  Its figures and its admin changes to review cover the dates chosen on *Changes*.
- **Timeline** (`/tenants/<id>/timeline`, a client's *Changes → Day by day*,
  staff only): the client's year month by month, for a review meeting. Each
  month opens with a one-line summary (findings found and fixed, Secure Score
  and MFA then and now, admin changes, reports sent, failed nights) over its
  dated entries: findings found, fixed, come back or accepted, admin changes
  from the activity history, reports sent and approved, month-end notes and
  next steps, failed collections and the client's own milestones. Beside it,
  Secure Score, MFA, open critical and high findings and unassigned paid
  licences at each month's end over twelve months. Filter by kind, look back
  12 or 24 months or everything kept, and download it as PDF, XLSX or CSV.
  Each person sees only the parts whose report they open on that client.
  Opened from What changed, it lists what happened between the dates you chose there, and so do its downloads.
- **Coming up** (`/upcoming`): what falls due in the next 90 days across your
  clients, sorted into *Act now*, *This week*, *This month*, *Later* and *No
  date*, with a line of the periods that hold something: subscription
  renewals and trials, client app secrets and
  certificates (and those expired in the last 30 days), teams and groups about
  to expire, mailboxes at 90% of their send limit or forecast to fill, DMARC
  still at p=none, and accepted risks whose review date comes up. Office
  Sentry's own certificates are added for admins. It filters and downloads
  (PDF, XLSX, CSV) like a report table, and comes as a weekly email too (below).
  It also lists Apple's push certificate, app purchase tokens and enrolment
  tokens in Intune: once the push certificate runs out, no iPhone, iPad or Mac
  can be managed until it's renewed.
  People who can only use a text or voice code are listed too, with the day
  Microsoft stops sending them.
  So is everything else Microsoft is switching off that something at the
  client still uses, such as printers that send email with a password or a
  version of Windows about to lose its updates. One that somebody has to look
  at says so. The client's *Microsoft deadlines* report has who and what each
  one affects, and which couldn't be checked.
  Domain names that run out are listed as well, once you turn on
  [domain lookups](docs/domain-names.md).
  So is anyone who is leaving, once somebody has set their last day (below).
  Only staff who can open that client's people see leavers here. They're left
  out of the weekly email, reports for clients, the office board, the API and
  AI assistants.
  *Act now* is only for what has stopped working, or stops by tomorrow: a full
  mailbox, a subscription people have been cut off from, a domain that ran out.
  Everything else goes by the days it has left, so a mailbox that fills up in 84
  days is under *Later*. What costs nothing when it's missed, such as an old
  secret that's been replaced, is never more urgent than *This month*. Today, the
  office board and the emails use the same words, and only *Act now* and *This
  week* are on Today. Something whose finding you've accepted as a risk isn't
  listed: its review date is.
- **Search all clients** (*Search* in the menu, `/search`, for
  staff): one search through the latest data of every client you can see, for
  clients by name or domain (listed first),
  people, groups, mailboxes, addresses mail is forwarded to (by an admin or an
  inbox rule), SharePoint sites, sign-in IP addresses, apps and app
  registrations, devices and domains. "Which clients forward to this address?"
  or "who signed in from this IP?" is one search. Each result opens the
  person's or object's page, or the detail report filtered to that row, and it
  only finds what you can open.
  It finds licences too, by name ("Visio") or Microsoft's product code
  (`VISIOCLIENT`): each opens on the people who have it, for someone who can open
  *Licences and subscriptions* on that client.
  It finds reports, pages and settings as well, the same ones as the jump box
  below. Type what you'd say. "Alfie from Contoso" finds the Alfies at Contoso, in
  either order, and part of a licence's name is enough ("business premium").
  Accents don't matter. When nothing matches, names spelt almost the same are
  offered under *Did you mean*, never mixed with real matches: "Alfie Novak"
  suggests Alfie Nowak. Like everything else here, they only come from what you
  can open.
  A Teams phone number finds who has it, however it's spaced and with or without
  its country code, for someone who can open *Teams phone numbers* on that
  client. That needs numbers shown in full (*Settings → Data retention*): while
  they're part-hidden, no search finds them.
  Press `/` (or Ctrl+K, ⌘K on a Mac), or click *Search*, to open the **jump
  box** over any page: type a few letters to land on a client, a report for
  a client ("north mfa"), a report across every client, a custom report, one
  of your saved views, a page or a setting, or a person, mailbox, forwarding
  address, site, app, device or domain from the search; add `pdf` or `xlsx`
  ("north mfa pdf") for the report's file.
  Enter opens the highlighted row, and the last row searches everything for
  what you typed. While the box is
  empty it shows the reports you viewed last, then the other places you opened from it.
- **Keyboard shortcuts** (staff): `?` on any page lists them. `j` and `k` move
  down and up the rows of a table, Enter or `o` opens the row (a finding's
  sheet on Findings), and `g` then a letter opens an entry of the menu or a page
  inside one (`g c` Clients, `g r` Reports, `g y` My work).
- **A short menu** (staff): *Today*, *Planning*, *Clients* and *Reports*, then *Settings*.
  *Today* has Today, My work, Old findings and What changed. *Planning* has *Coming up* (everything, or only
  renewals or Microsoft's changes), *To propose* (by client or by project), *To send* (what goes out, and reviews to
  approve) and *Seats to bill*. *Reports* is one page. The pages of a place are linked at the top of each, with how many are waiting:
  *My work 28*, *To send 5*. There's no number while the figures are being worked out. You only see the pages your
  role opens. First line's first place is *Helpdesk*. Every address is the one it had, and search finds each page by
  the name it used to have.
- **Changes save as you choose them**, with *Undo*: a project's status, who a job is handed to, a review's reviewer.
  Tick several projects to change them together. *Hand to* also lists colleagues who can't be picked, and why.
- **Home pages** (staff): **Today** (`/today`, for technicians) is one list
  with a line for each thing: how serious it is, the client, what happened and
  when. Press a line to deal with it, *Seen* to clear it, or "…" to hand it on or
  snooze it. Its parts each have a count: *Needs review* (critical
  and high findings first seen or back), what's coming up to *Act now* on or for
  *This week* (nearly full mailboxes are one line, however many clients),
  *Waiting for data* (collections that failed or are out of date, and access not
  granted yet), and, folded, what was *Fixed* and *Snoozed*. Under the list is
  which clients' data it knows about.
  Anyone who can annotate a client's findings hands any line to a colleague who
  sees it on that client, or snoozes it until tomorrow morning or for a week:
  snoozed lines leave the list and the counts until the snooze ends, and a hand-off
  on a failed collection or a renewal goes once that line clears.
  **To propose** (`/clients`, for account managers) is what to raise with each client: subscriptions that have
  lapsed, projects to propose, renewals in the next 30 days and unused licences, with how many reviews are waiting to
  be approved above it. Pick yours on the
  *My account* page or with *Make this my home page*: the logo opens it, signing
  in lands there, and the menu marks the place it's in with *Home*. A new
  account manager starts on it.
  Someone whose role opens nothing that Today lists, such as First line, doesn't
  get Today at all: they start on Helpdesk.
  Until the first collection has
  run, admins see the **Get started** checklist there instead. *Renewals in 30
  days* opens Coming up on those renewals.
- **Helpdesk** (`/helpdesk`): where First line starts, and anyone else whose role has nothing on Today but can search
  across clients. It's made for answering the phone. *Who's calling?* finds people as you type, by a first name and part
  of the client's name, and Enter opens the first match. Below it are Microsoft's outages open now at their clients, or
  a line saying there are none and how many clients couldn't be checked, then the last eight people and devices they
  opened. It covers every client they're granted, whichever client group they picked elsewhere, and nothing on it opens
  that their role doesn't. Everyone else can open it from the search box by typing *helpdesk*, with *My work* a click
  away for anyone who can be handed work.
- **New to you**: a line on Today is new until you open it, press *Seen* or
  *Mark all as seen*, or it has been there for 30 days. Opening the page doesn't use anything up, so you can leave and come back. What you've seen
  is yours alone: it changes nothing for your colleagues and never changes the
  finding. A line you've seen is new again if the finding is fixed and comes back.
- **Handed to you**: the lines handed to you sit together at the top of Today,
  above the rest, with who handed each one on. Critical and high findings handed to you stay there, however old,
  until they're fixed, accepted as a risk or handed on. A client's Findings tab has a *Handed to me* view of the open
  findings handed to you there, which keeps the sheet, filters and downloads,
  and every finding row tells staff who holds it. Client accounts never see who
  holds what.
- **My work** (`/my-work`, `g y`): everything handed to you, at every client you
  see, whatever its age or severity, until it's done: findings (one line for
  each check at each client), things on Coming up, failed collections, access
  not granted yet and clients' replies. Give a job a day to do it by, and
  what's past its day comes first. Paused clients' work isn't listed, but the
  page names those clients. Client accounts never see any of it.
- **Client groups on your lists**: *My work*, *Coming up* and *Projects* show the client group you picked, as the pages
  beside them do, and so do their downloads. *My work* says how many of your jobs are at clients outside it. It also
  says when this month's reviews are given to you, with a link to them.
- **Work by person** (`/my-work/team`): the same list for each person on the
  team, for anyone who can annotate findings, at the clients where they can.
  It shows how many jobs each person has, at how many clients, how many are past
  their day, and who has none. Tick several to hand them to a colleague
  together, to cover someone who's off: what that colleague can't open stays
  where it is, and the page says so. Work whose holder's account was deleted or
  switched off, or who can't open it any more, is listed as *needs someone else*,
  and everyone who could hand it on is told on their own My work.
- **Hand on from Coming up**: each row says who it's with, and its *More* menu
  hands it to a colleague, sets a day to do it by, or marks it as in hand, which
  puts it on your list if nobody has it. It stays with them when its title or
  date changes. When a subscription renews, the next renewal starts with nobody
  (migration 0099).
- **One job, one owner**: something on Coming up and the finding about it are one
  job: a lapsing subscription, a nearly full mailbox, an app's last secret, or a
  domain whose DMARC isn't enforced. Hand it on, set its date, snooze it or mark
  it as in hand on any page, and every page says the same: Today, Coming up, My
  work, the client's Findings, *To propose*, *Renewals* and the
  client's own report, for staff. It's counted once on My work and once in
  Today's total. A finding can be marked as in hand too, from its sheet. When you
  update, a job that two people had goes to whoever was handed it last. Both see
  that on My work, the activity log records it, and handing it on again settles
  it (migration 0121).
- **Microsoft's changes** (`/microsoft-changes`, under *Planning*): the work for
  what Microsoft is switching off, across every client you see. Each change is
  listed by date with the clients it affects, how many people or devices, who
  has it, and how many clients are planned or finished. The figures are the ones
  on each client's *Microsoft deadlines* report, and Azure retirements are
  included where Azure is connected. A client that couldn't be checked is shown
  as *Not checked*, with why. So are five changes Office Sentry can't look for,
  such as the end of Windows Server 2016 support, so nobody forgets to ask. Open
  a change to mark each client as *Planned* or *Finished*, hand it to a colleague
  (it's then on their *My work* until it's finished) and copy a short, plain note
  for the client with their own number in it. Edit it before you copy it, or
  change the wording for every client. Office Sentry doesn't send it. The page
  only counts: who and what is behind a count is in the client's report.
  Marking, handing on and changing the wording need *Accept risks and
  annotate*, and changing the wording also needs every client. Whoever was
  handed a client can mark that one. Everything is
  in the XLSX and CSV downloads (migration 0104).
- **Today by email**: an admin can send Today's ledger to the team every weekday
  morning (*To send → Today's ledger*), below.
- **Office board** (`/board`, *Office board* on the Clients page): every client
  on one dark, full-screen page for the office TV, without the menu. Each client
  is a tile with its grade, open critical and high findings and Secure Score, or
  a word when something needs someone: new critical or high findings in the last
  day, *Not read* (outlined) when its collection failed, *Out of date*, *No
  access yet* or what's due this week. Those come first, worst first. Above them
  are five figures for the day: new critical and high findings, clients read in
  the last 36 hours, what to act on now or this week, lines not
  handed to anyone yet, and critical and high findings fixed this week. The clock ticks and the page
  reloads itself every 5 minutes. When there are more clients than fit the
  screen, the ones that need someone stay and the rest take turns every 15
  seconds. It needs the same access as Today and shows each client only what the
  person signed in may see there; pick a client group first for a board of that
  group. Sign the TV in with an account that holds only what the board should
  show. Like any session it ends after `OFFICESENTRY_SESSION_HOURS` (8 unless
  you set it), so the TV is signed in again each morning.
  A client you've just added says *New client* for a day. What its first read
  found isn't counted as new.
- **When it's Microsoft's fault**: an open Microsoft 365 incident shows as one line, such as *Microsoft is having trouble
  delivering mail, since 23 December*, at the top of Today and the office board, on each affected client's Overview, and
  on a person's page when it's about something their licences or mailbox use. One incident at 30 clients is one line that
  says how many and opens to their names. Advisories stay on *Service health*. First line see it without opening a
  report, at the top of Clients because they have no Today, and only for the clients they're granted. A client's own
  people don't see it. It's read about every 15 minutes (`outages.py`). While an incident is open, the line also
  counts the clients whose outages weren't read in the last 36 hours. With none open, nothing shows.
- **When it stops at most clients at once**: Microsoft changes something, and the same data source stops at every client on
  the same night. Instead of a line and an alert for each, there's one message, *This is probably Microsoft, not your
  setup*, which says what stopped, at how many clients, and which reports still work. It's on Today, the office board
  and System status, on Clients for people who have no Today, and on the pages at a client that use the source. It isn't counted against any client. It
  takes the same answer from Microsoft at three clients or more, and at more than half of those the source is read for
  (`shared_faults.py`). An expired certificate, consent that was withdrawn, a missing licence or too many requests never
  count, and one client that fails is still that client's problem. It links to the
  [known problems](docs/known-problems.md), and *Settings → Support* has a report written for you to check and post, with
  no client in it. When it started with an update of Office Sentry, it says that instead. A client's own people don't see it.
- **Licence prices** (*Settings → Licence prices*): what a client pays for each
  licence a month, used to cost licence waste, right-sizing savings, renewals
  and the To propose page. A licence's price is your own price for it when you've
  entered one, else Microsoft's list price, plus your margin. Microsoft's US
  list prices are built in and dated (`officesentry/list_prices.py`, updated in
  a release when Microsoft changes them); they apply when the currency is USD,
  and can be turned off. **Your margin** is one percentage covering what your
  reseller adds and what you add, applied to every price, negative for a
  discount. A client with a different reseller or a discount can have **its own
  margin**, which replaces yours on its licences. Priced reports tell the team
  where their prices came from; clients and downloads never see the margin.
- **Laptops** (at the foot of *Settings → Licence prices*): what you'd quote
  for a new laptop and the age you replace one at, for every client. The
  *Laptop replacement plan* uses both. With no price it leaves the cost out.
- **Import a price list** (*Settings → Licence prices → Import a price list*):
  paste or upload whatever your reseller exports, in any currency. The columns
  don't have to be in any order: the headings on the first row say which holds
  the licence (a product name or a part number, matched through wording like
  "NCE" or "Annual commitment") and which holds the price, and a year's prices
  are divided by 12. You see every row, what it matched and what will change
  before anything is saved; rows that aren't licences Office Sentry reports on
  are left out.
- **Findings** (`/tenants/<id>/findings`): one line for each problem, worst
  first, with how many it affects and who has it. Open one for what to do, where
  in Microsoft to do it, and the people or devices. *Full list* shows every
  finding as a table. Every finding keeps first seen, resolved and reopened dates. Anyone who can accept risks (Second line, Team
  leader and Administrator by default) can accept one with a reason and an
  optional review date after today, when it comes back for review; accepted
  risks leave the totals and get their own section.
  A critical or high risk can only be accepted with a review date and someone on the team to look after it. Only the
  team sees who that is. Risks accepted before the upgrade stay accepted, and the page lists those that still need
  either. When a risk that was accepted is fixed and comes back, it's open again until somebody accepts it again, and
  it's handed to whoever looked after it. The finding's history keeps every time it was accepted, and how that ended.
  When an Office Sentry update changes what a check looks for, the findings it
  opens or closes the first time it runs say so in their history. They aren't
  alerted, emailed or made into tickets, and no page or report counts them as
  new or fixed, because nothing changed at the client.
  A finding that later collections couldn't check (a site whose owners
  Microsoft won't show, say) stays open, says *Not re-checked since* its last
  date, and ranks below the ones that were. For an account that looks like an
  emergency, directory sync or service account, the finding says what to do
  instead when the usual advice would lock someone out or stop something.
- **Old findings** (`/across/old-findings`, for staff who compare clients and see findings): everything open for over 90
  days at the clients you see, by check, worst first and then oldest. It's the same count as *Open over 90 days* on each
  client's Findings page. Tick the clients and decide once (`findings.manage`):
  - **Hand to someone**, with a date to do it by. It goes on their My work.
  - **Plan as a project**: marks the recommended project behind the check as proposed at each client
    (`projects.manage` too). It's offered where there's enough work for one.
  - **Accept the risk**, always with a reason and a review date, and with an owner when any of them is critical or high.
  - **Not part of our service**, with a note for the team. The findings stay open and count exactly as before: in the
    grade, our standard, reviews, insurance answers, the API and emails. Clients aren't told. A finding's own sheet has
    it too. *Not in the standard* marks the clients whose standard leaves the check out, as a start.

  A page then says how many findings at which clients it covers, and which clients it leaves out and why. Nothing is saved
  until you say so, and if anything has changed since, it asks again. *Decided lately* undoes a decision, for the findings
  nobody has changed since. A finding is back on the list when whoever has it leaves or loses the client, its project is
  declined, or the risk reaches its review date (`old_findings.py`; migration 0124).
- **A finding's sheet** (`/tenants/<id>/findings/<finding id>`, or Open on any
  row of the Findings tab, in place beside the table): the evidence behind the
  finding (for an account, the facts from its page), its history, where else
  the same check fails across the clients the person sees, the fix as steps,
  *Copy for a ticket*, *Email the contact* (a `mailto:` link for the person's
  own mail app; Office Sentry sends nothing) and *Accept risk*. Anyone who can
  accept risks can also keep a note on a finding and hand it to a colleague
  who sees that client (`findings.note`, `hand` and `snooze`; migration 0048).
  Notes and hand-offs stay with the team: never on a client's pages, in a
  report or in an email. Nothing is ever written to the client's tenant.
- **One thing, many findings**: *Group by* on the open findings puts them under the check, as before, or under the
  person, device or item they're about (`by=open-findings:thing`), so an account that six checks flag reads as one job.
  The totals stay the same: how many people, devices and items the findings are about is a figure of its own.
  - Findings go together on Microsoft's id, never on a name two people or laptops could share. A team whose only owner
    is blocked, and a person whose manager is, go with the blocked account. A computer never goes under its owner: the
    owner's name is beside it, for whoever opens *Devices*. The client's own settings stay together.
  - *One ticket* opens everything about one of them, with one text to copy: each finding, and each step of the fix once.
    A finding's sheet says *Also on this computer* (or group, site or domain) and links to all of it.
  - A line says when one piece of work closes several: "A security key on this account answers 3 of the 6", or "4 loose
    ends from one person leaving". There are only a few of these (`reports/one_fix.py`), each tested by making that one
    change in stored data and running every check again. "Leaving" needs *Leavers* on that client.
  - The choice is in the address, so saved views, the PDF, the workbook and the CSV follow it.
- **Who would notice**: for a setting left open, the sheet and its ticket say who turning it off would reach, from the
  client's own data: the accounts that signed in with SMTP AUTH or another old protocol in 30 days, the files with an
  Anyone link, the apps people let in themselves, and the personal devices enrolled now. It names the date it was read
  and what happens to what's already there. It never says a setting is safe to turn off, says nothing when the data
  couldn't be read, and needs the report it comes from on that client.
- **Open in Microsoft**: a person's, device's, mailbox's, group's and site's
  page, a finding's sheet and a Conditional Access policy's details link to
  the same thing in Microsoft's admin centres, in that client. Where Microsoft
  has no address for one thing, the link opens the nearest page and says what
  to search for there. It's only a link: it opens in a new tab with your own
  Microsoft sign-in, so you need access to that client (GDAP, or an account of
  its own). Office Sentry sends Microsoft nothing and still changes nothing.
  Only your team sees the links: never clients, auditors, a PDF, an email or a
  ticket's text. Every address, with where it comes from, is in
  `officesentry/microsoft_links.py`: Microsoft doesn't document some of them,
  so if one stops opening the right page, please report it.
- **Copy anything into a ticket**: *Copy for a ticket* is also on the page of
  every person, device, mailbox, group and site. It copies a short summary:
  who or what it is, the client, what needs attention, the open findings with
  how to fix them, and when the data was read. On the checklist for somebody
  leaving, *Copy checklist for a ticket* copies every step as a list to tick
  off (`- [ ]`, which many ticket systems turn into tick boxes). The text only
  has what the person copying can open, and says so when something was left
  out (`reports/ticket_text.py`).
- **Client grades** (`/tenants/<id>/grade`, staff with *Security findings and
  reviews*): every client's grade from A to E, the worst of five parts (admin
  accounts, sign-in and accounts, mail, devices, sharing and apps), each part
  its worst open finding after accepted risks are set aside and graded only
  when half its checks could run. The grade sits beside the client's name on
  every page about them and on the Clients page, and leads the
  Overview's figures; its page shows what
  moves each part, the grade on each of the last twelve month-ends (from the
  findings table, nothing extra stored) and the comparison with the other
  clients the person sees of about the same size, none of them named. The
  rules are in [docs/client-grades.md](docs/client-grades.md).
  The review's words come from the letter, and what was fixed is said beside it.
  An install with clients from before 2.25 looks at which grades change
  (`/grades/change`) and starts the new rules itself.
- **Peer comparison**: a client's grade, Secure Score, MFA coverage, privileged
  accounts, open critical and high findings and licence waste per user beside
  the usual range (the middle half) of your other clients. Your team sees it on
  the client's Overview; a client sees it only where you choose, as a custom
  report block or on their home page. A figure needs five other clients that
  have it, and no client is named or counted. See
  [docs/client-grades.md](docs/client-grades.md#showing-a-client-how-they-compare).
- **Auditor links**: one client's evidence pack for an auditor or insurer, with no
  account. The link opens a frozen, branded copy with its downloads, for 30 days
  at most; it can be revoked, every open is counted, and it stops when the person
  who made it loses access to the client. Off until an admin turns it on. See
  [docs/auditor-links.md](docs/auditor-links.md).
- **Since last month**: new and fixed findings, admin role changes, new,
  disabled and deleted accounts, licences people were given or lost, and
  Conditional Access policies added, switched or edited, compared with the
  snapshot from 4+ weeks earlier.
- **Emailed reports** (a client's *Emails* tab, and *To send* under *Planning*
  for every client at once):
  - Send any mix of reports (the monthly review, the evidence pack, any detail
    report) weekly, monthly or quarterly, at a time in the schedule's own timezone.
    Data collected longer ago than the freshness limit (12 hours by default) is
    collected again first.
  - **Saved views** too: a report with your filters, columns and sort, as a PDF,
    XLSX or CSV, for one client, or with every client's rows (or one group's)
    for your team.
    The message after saving a view leads to its email, with the view chosen. The
    email follows the view: save it again under the same name and the next email
    sends it as it is then.
  - Only the emails you can still change follow your view. Any other goes on sending the version it has.
  - Recipients are contacts: the client's people get the email, your team gets a
    hidden copy. Optional note at the top of the email.
    New contacts also get the client's report plan emails, so only someone who can open every report the plan sends adds one.
  - **Only when there's something new**, for saved views: the email goes when a row is on the list that wasn't at the
    last check, such as a new guest or a file shared outside, and names it. Check weekly, monthly, quarterly or every
    weekday. What's compared is who or what each row is about, so a changed date, size or name isn't news, and neither
    is a column you hide. One that came and went between two checks isn't seen.
    - The first email only says how many rows there are now. The file has the whole list, with what's new first.
    - When something couldn't be read, nothing is called new and nothing is lost: the next check that works compares
      with the last one that did. Your team is told once if that goes on for over 3 days, and *To send* always
      shows when each list was last checked. Something missing for 14 days becomes the new starting point, and the
      email says so.
    - It isn't offered for tables of settings, totals or events, views of the first few rows, or lists of over 10,000
      rows for one client. A list of findings goes to the client's contacts or to your team, not both.
      Your team's isn't kept in Report history, which the client can open.
  - **Who may get an email is checked each time it goes.** An address that belongs to a disabled or deleted account, or
    to one that can't open everything the email sends, is left out, and the delivery history says who and why. An email
    across clients needs them all. An address with no account, such as a shared mailbox, still gets it, and so does a
    client's contact whose own sign-in was never for that client. *To send* and *Today* list who is left out: give
    them access, remove the address, or keep sending.
    - **Look at that list soon after updating.** An email that has already gone isn't sent again to somebody you give
      access or keep on later: they get the next one.
    - **Check for leavers by hand too.** An account deleted before 2.14.0 is only found when its username was the email
      address. If somebody signed in with another name, remove their address from the contacts yourself.
    - Alerts about Office Sentry itself, such as a failed backup, and reminders about certificates that expire go to
      every team contact whose account isn't disabled or deleted. System status says so when that leaves nobody.
  - Deleting a client group pauses the emails that cover it, until someone chooses who they cover.
  - A cross-client **digest** for your team, worst clients first.
    It opens with what's new, critical first, and names each one. What a client's first read finds isn't new: a client
    you've just added has one line, such as *First read on 18 Dec 2026, 9 high findings*, there and on Today.
    New findings and what changed are together under each client's name, the most pressing client first. Clients with
    only other changes, and those with nothing new, share a line each. A client whose data is out of date is never
    listed as having nothing new. The XLSX has every client's sentence.
  - A weekly **Coming up** email for your team, with the same list as the
    Coming up page above.
  - **Today's ledger** for your team every weekday morning, at a time in its own timezone: what happened across every client (or one group) since the last email, worst first, with who each line is handed to, then what was seen before and is still open. Monday's covers the weekend, and snoozed lines are left out as on Today.
  - **Alert emails** when a scan finds something new and critical (or high), for
    one client or all of them. They come from the same alert event as the
    Teams/Slack alerts below. A client's first scan never emails.
    They name the findings, so choosing who gets them needs security findings.
  - Preview (desktop and phone width), Send now, pause, and a delivery history
    with failures, automatic retries (5 min, 30 min, 2 h) and a Retry button.
    Send now on a client's report opens its preview: who it goes to, the email and each attached file. Nothing goes
    until you press Send now there. It also says when your company name is missing.
  - A client's **first report** is set out as a starting point: where things stand today, the three things to do first,
    and when you plan to do them. Every finding and figure is still in it. The second report shows what has improved.
    The first one waits, with the reason on the client's *Emails* tab and on Today, until you've added your company name and the
    first collection has finished, then a scheduled one goes by itself, once. Its PDF and Excel files wait too. Clients
    that have already had a report don't get one.
  - **Email this**, on every report and on Findings, sends it once to the client's contacts or your team, with the
    filters and columns you have on the page. Choose PDF, Excel or both, and add a note.
    - You see the email and open the files first, and exactly those are sent. If who gets it changes meanwhile, it's
      shown again instead of sent.
    - When it goes to the client, it warns you if it names people, or if the report isn't one they see in the portal.
      A list of findings leaves out what the client's other reports leave out, and says which.
    - What the client was sent is in their Report history. A copy only for your team isn't, because the client can open
      that. What you look at and don't send is deleted after a day.
    - A report filtered on Who or on what changed can't be emailed: take that filter off first.
  - No email goes twice by itself. When Office Sentry stopped, or the mail server didn't answer, just as one was
    handed over, the history says *Not confirmed*: check whether it arrived, and press Retry if it didn't.
  - Sent over SMTP or Microsoft 365 (Graph `sendMail` from a mailbox in your own
    tenant, through a separate send-only app), under Settings → Email delivery.
  - Every file a client was sent is kept as it was sent, in the client's
    **Report history** (under *Emails*), to download again later.
- **Alerts** (Settings → Alerts): a Microsoft Teams (Workflows), Slack or generic
  JSON webhook message when a client gets new findings at or above a chosen
  severity (one message per client per collection), when a collection fails
  after working last time, optionally when it works again, and optionally when a
  client's report is ready ("The October 2026 report for Contoso is ready", a
  link to the report history, never the files). The webhook URL
  and optional HMAC signing secret are stored encrypted; signed requests carry
  a timestamp and key id, so a receiver can refuse a replayed one (DEPLOY.md,
  "Signed webhooks"); only https URLs that
  resolve to public addresses are called (`OFFICESENTRY_ALLOW_PRIVATE_WEBHOOKS=1`
  allows internal ones).
  The "report is ready" post is a summary card: the client's grade and how it
  moved, open findings by severity, what's new and fixed in the last 30 days
  and Secure Score, above the link to the report history. The generic webhook
  carries the same as `figures`.
- **Activity alerts** (Settings → Alerts, "Changes in a client's tenant"): the
  same webhook when someone makes a risky change in a client's tenant, read from
  its directory audit log each time it's collected: someone given an admin role
  ("Contoso: bob@contoso.com made Global Administrator", or made eligible for
  one), a Conditional Access policy deleted, turned off or set to report-only,
  security defaults turned off, and a sign-in method removed from an admin.
  Each change is posted once, with who made it and when, and links to the
  client's Admin activity report; tick the ones you want. A client's first
  collection doesn't alert on what happened before it, and nothing new is
  needed from the client.
  Two of them are about apps: a secret or certificate added to an app ("Contoso:
  Secret added to the app Mail Sync Pro"), and an app given an admin role or
  powerful access across the whole organisation, such as reading everyone's
  mail. A change Microsoft logs several times is told once. Replacing one of
  the certificates Office Sentry signs in with isn't an alert, but a secret or
  anyone else's certificate added to Office Sentry's own app still is. If you've ever saved this page, tick the
  two to start them.
- **Audit log alerts** (Settings → Alerts, "Files and mailboxes", while the
  [audit log](docs/audit-log-addon.md) is read): the same webhook when its
  records show mail forwarding set or an inbox or mail flow rule that forwards,
  copies or deletes mail, someone deleting 100 or more files in a clock hour, an
  admin opening someone else's mailbox (again only after a day away), auditing
  turned off or a mailbox excluded from it, a mailbox export, malware in a file
  or, if ticked, an Anyone link. Each is posted once, by the collection that
  first reads it, however late Microsoft delivers it; records first read more
  than 7 days late are only listed in the report.
  What can't wait is looked for every 30 minutes, so you usually hear within
  about two hours ([what goes when](docs/audit-log-addon.md#alerts-through-the-day)).
- **Changes by email**: tick *Email these changes (and alerts) to the team contacts
  too* and risky changes and audit log alerts also go to your team contacts, one
  email per client per collection, with or without a webhook. New findings keep
  their own alert emails, and a client's Emails tab never lists these.
- **Generic JSON alerts** also carry the alert's `severity` (`critical` to
  `low`, or `info` for a report sent or something working again) and a `key`
  that stays the same for the same problem (a collection that keeps failing, a
  certificate, a system problem), with `resolves: true` on the message that
  says it's over, so a ticketing system can update one ticket instead of
  opening another.
  A finding of [one of our own checks](docs/own-checks.md) comes in a message of
  its own. It has `own_finding` where a built-in one has `id`, `check` is `own:`
  and the check's number, and its `problem` ends "(our own check)".
- **Autotask PSA** (Settings → Autotask PSA, [setting it up](docs/autotask.md)):
  a ticket in the MSP's own Autotask for the alerts chosen there (new findings
  at or above their own severity, risky changes, a collection that starts
  failing, problems with Office Sentry itself), with or without the webhook.
  Each client is matched to an Autotask company by a person (a name that
  fits is only offered); a client without one files in the MSP's own company, or gets
  none. The priority follows the alert's severity, a problem that lasts makes
  one ticket and gets a note when it clears, and a ticket Autotask didn't take
  is tried again for up to 11 hours. An API user's secret and tracking
  identifier are stored encrypted; the only writes are new tickets and notes.
- **ConnectWise PSA and HaloPSA** ([ConnectWise](docs/connectwise.md),
  [HaloPSA](docs/halopsa.md)): the same tickets in those, built from the
  vendors' documentation and not yet tried on a real account. What was found
  goes where clients can't see it, or not at all (*Only the title and the
  link*). The keys can only be opened by the worker, which makes every request.
- **Hudu and IT Glue** (Settings → Hudu and IT Glue, [setting it up](docs/hudu-and-it-glue.md)): one record per client
  in the MSP's own documentation tool, saying how their Microsoft 365 is set up. Off until an admin connects it, matches
  a client to a company and switches that client on, after a preview of exactly what's sent. It's written when something
  changed and once a week, only ever to Office Sentry's own records, and stops for a person to decide when somebody
  edited one. Correcting a wrong match empties the record in the old company first. New, and not yet tried on a real
  account of either.
- **System status and system alerts** (Settings → System status): whether the
  worker runs, data is being collected, backups are recent and there's room on
  the disk, with what to do about anything that isn't. The team is emailed and
  the alert webhook posted when the worker stops, a backup fails, the disk is
  over 85% full or most clients fail to collect; once when it starts, daily
  while it lasts and when it's fixed. `/health/ready` answers 503 for uptime
  monitors when the portal can't do its job (DEPLOY.md, "Is it working?").
- **Ready for real clients** (Settings → System status → Ready for real clients): the seven things that keep an MSP safe
  once its clients' data is here. The keys and a backup are kept somewhere else, a backup has been tried, the disk is
  encrypted, a second Administrator can sign in, someone gets the warnings and something watches the server. It ticks
  what it can see, asks about the rest and never shows a key. One line on an Administrator's home page says how many
  are left (DEPLOY.md, "Is it working?").
- **Backups** (Settings → Backups): whether they're working, every copy on the
  server, **Back up now**, and when and how many to keep. The worker signs each
  copy with a key the portal never has, so a file someone else left there, or a
  copy that was changed, is spotted and never counts as a backup (DEPLOY.md,
  "Signed backups"). Connect Backblaze B2, Wasabi, Amazon S3, Hetzner or other
  S3-compatible storage and every backup goes there too, encrypted, locked so
  nobody can delete it for 30 days, and tested every week. Only the recovery key
  your browser makes opens it on a new server (DEPLOY.md, "Cloud copies").
  An Administrator restores a copy from the same page, from the server or the
  cloud: it shows what would be lost first, keeps a safety copy to undo with,
  never reopens what was closed since (disabled accounts, ended tokens, deleted
  clients), and holds emails, alerts and tickets until someone has looked
  things over (DEPLOY.md, "Restoring a backup").
  Backups can go to Azure Blob Storage too. If the
  server is lost or someone broke into it, a new one brings everything back from
  its first page, before there's an account: *Restore from a backup instead*
  (DEPLOY.md, "Restoring from the cloud").
- **People, mailboxes, groups and sites** (a client's *People* tab): a page per
  account (`/tenants/<id>/users/<object id>`: sign-in, MFA and methods, admin
  roles, administrative units, licences and their use, forwarding and
  delegates, devices, sharing, its sign-ins by month and how the account
  changed), and the same for things that aren't people. *Mailboxes* lists every
  mailbox with its size, forwarding, who else can open it and its inbox rules;
  each page (`/tenants/<id>/mailboxes/<id>`) has size and growth over the kept
  months, forwarding and rules, who can open or send from it, protocols, its
  automatic reply, the phones syncing it and email activity. *Groups and teams*
  lists every team, Microsoft 365 group, security group and distribution list;
  each page (`/tenants/<id>/groups/<id>`) has its owners, members and nested
  groups, what membership gives (Conditional Access policies, admin roles,
  licences), mail settings and traffic, the team's site and admin changes.
  *Sites* lists every SharePoint site with its storage, files, sharing links and
  last activity; each page (`/tenants/<id>/sites/<id>`) has storage over the
  kept months with the libraries and largest files, sharing settings and shared
  files, the team or group behind it, activity and a link to *Site access*.
  What a page repeats from a log or from shared files (sign-ins, admin
  changes, the audit log's records) is there for whoever can open the
  report it comes from.
  Every page opens with what needs attention and its open findings, shows
  what changed, and downloads as PDF and XLSX. Names and addresses in reports
  and search results open these pages. A blocked account's page, or any
  account's after *Leaving? Show what to tidy up*, adds **Before you close this
  account**: what's still tied to it (licences with their monthly cost, the
  mailbox and whether it can become a shared one, who else can open it and
  which other mailboxes the person can open, forwarding, phones and tablets,
  the OneDrive and shared files, devices, distribution lists, teams and
  groups the person alone owns, admin roles), each with what to do, and a
  PDF of it with a line for the client to sign.
  **Somebody is leaving on Friday**: *Set a leaving date* on their page takes
  their last day, a note for your team and who looks after it. They go on
  Coming up with what they'd leave behind (licences, other mailboxes they can
  open, devices, teams and groups only they own, and people who report to
  them) and on that colleague's My work. The first time the client's accounts
  are read after the last day, Office Sentry checks whether they can still
  sign in. If they can, they move to *Act now* on Coming up and
  Today, and whoever looks after it is emailed once, or your team's contacts
  if that colleague can't get it. If the accounts couldn't be read, it says it
  isn't known. A last day ends at midnight in the time zone chosen in
  *Settings → Branding*. Setting one needs *Accept risks and annotate* and *People* on
  that client. It changes nothing in the client's Microsoft 365, and client
  accounts never see it. The date is forgotten 90 days after the last day,
  once the account is closed.
  Below it, **What was done, and when** is a dated record: the last sign-in,
  sign-in blocked, password reset, signed out everywhere, licences, admin
  roles, sign-in methods, computers and phones removed, and the mailbox
  changed to a shared one or its forwarding turned off. It starts 30 days
  before sign-in was blocked, and says how many days things have been left
  open since. The time and who did it come from the client's audit log when
  one event there can be the one, for whoever can open Admin activity.
  Otherwise it says which two nightly reads it happened between. The PDF
  has the same record.
  A person's page and a device's open with the answer for whoever is on the
  phone: whether they can sign in (or what Intune says of the device), how many
  things need attention and how bad the worst is, then the last sign-in, MFA
  and failed sign-ins. *What they use* and *What changed lately* are beside
  the problems. Each problem is there once: an open finding is on the line that
  says the same thing, with the day it was first seen, and an accepted risk is
  counted apart. Everything else is folded to a line that says what's inside, and
  what was read and has nothing in it is one line at the end. Something that
  couldn't be read is never in that line. *Open all* opens every part, a link to
  a part opens it, and printing the page prints all of it
  (`reports/glance.py`, `reports/problems.py`).
  A mailbox's, a group's and a site's page are laid out the same way. A mailbox
  opens with how full it is, where its mail is forwarded, its automatic reply and
  who else can use it. A group opens with whether anyone active owns it and how
  many members it has. A site opens with whether anyone with a link, or people
  outside, can open something on it. "Nothing needs attention" is only said when
  everything the page looks at was read and nothing is left out for whoever is
  reading, including a check you left out of a client's portal.
  An account's page also has what the newer reports say about that person: why
  they're one of the *People to look at first*, what a new starter still needs
  (with a one-page PDF to work through), a route to admin rights, the
  protection and known weaknesses on their computers, and what a report-only
  policy would do to them. Each part needs the same access as its report, on
  the page and in its downloads. Someone on your team who can't open one is
  told which reports are left out. Data that's missing or more than a week old
  reads *Not known*.
  A person's PDF is short: what needs attention, what to do about each thing
  and what happened lately come first, then the rest in brief. Repeats are
  joined, and a table that's cut says how many rows there were; the XLSX has
  every row. *Download* on *People* itself is the same for everybody at the
  client: the overall picture, who needs attention and why, what to do about
  each reason, and a line for each person. Above 150 accounts the PDF lists
  the 100 to look at first and says how many it left out, and the XLSX has
  everybody. Both say only what whoever downloads them can open.
  <!-- since 2.32.0 -->
  When the signs say an account may be stolen, its page opens by saying so,
  with the signs and what to do in Microsoft, in order. If your role can't open
  one of the reports the signs come from, the page says which. A client who can
  open the page is told to contact you instead, with the support contact on
  *Branding* or their own.
  <!-- /since -->
  An account's *Timeline* is what happened to it in the last 90 days, oldest
  first: admin changes, failed, risky and unusual sign-ins, risk detections,
  dangerous links clicked, quarantined phishing, security alerts, phishing
  tests, and new inbox rules, forwarding, app consents, MFA methods and admin
  roles. A change that only a nightly read noticed is dated "Between 22 and
  23 Dec 2026". It says what it looked at and what hasn't been read, and
  leaves out what comes from a report you can't open.
  *Compare with someone else, or an earlier day* on an account's page is for "it
  works for them but not for me" and "it worked last week". It shows only what's
  different between two people at the same client, or about one person since a
  day you pick: teams and groups, licences and what they include, admin roles,
  MFA and Conditional Access policies, the mailbox, which other mailboxes they
  can open, devices and apps. Under that is what's the same and what couldn't
  be compared: something that wasn't read is never shown as "No". The address
  holds both people, or the day, so you can send it to a colleague. It's for
  your team only. An earlier day shows what comes from the reports you can open.
- **A page for each device** (`/tenants/<id>/devices/<id>`, by its Intune or Entra
  ID; also as PDF and XLSX): who uses it, whether it's compliant and encrypted,
  whether its recovery key and local admin password are saved, its updates,
  antivirus and known weaknesses, whether it's due for replacement, its Autopilot
  and Entra ID records, its open findings and what changed. It opens from the
  device's name on a person's page, in every report that knows which device it
  means, and in search. It needs *Devices*, and says only what the reports the
  reader can open say. Where two devices share a name, a table that has only the
  name doesn't link to either.
- **Following one person, device, group or site.** For your team, *Needs
  attention* on their page also has the lines reports flag about them, worst
  first, each with the report it comes from. Under it, *Checked, and not named
  in* lists the main reports that don't name them, and *Couldn't check* the ones
  with nothing to go on, read in part, or more than a week old. Neither is an
  all-clear: it's what those reports held when they were last read. A report
  opened from there shows only that person or thing, with a strip to go to the
  next report that names them, back to their page, or to show everyone. Its
  downloads hold the same rows. A report you can't open for that client is never
  looked in for you, and the page doesn't say whether it names them. At a client
  with more than 500 accounts, the lists are worked out after each collection.
- **Your other clients.** The details of an app, a guest, an inbox rule or an
  outside address mail is forwarded to show which of your other clients have the
  same one. A guest's own page shows it too. Only exact matches count (an app's
  ID, a whole address, a rule with the same name that does the same), and only at
  clients, and in reports, you can open. Client accounts never see it.
- **Selecting a row** opens what the row is about. A row about a person, mailbox,
  group, site or device opens its page. A row about something that happened, or
  a setting, opens its details beside the table: every column, what its result
  means, the rows elsewhere in the report about the same thing, and a button to
  the person or device it names. The small icon beside the name goes straight to
  that person or device. The details have an address (`?row=`) to share with
  anyone who can open the report; it holds no name or email address, and once
  newer data no longer has the row, the page says so. A row with nothing more to
  say doesn't open.
  Figures work the same way. One above *People*, *Mailboxes*, *Groups and teams* or
  *Sites* shows only the ones it counts (`?only=`), and one that sums up a part of
  its page goes there. On *What changed*, a change opens its row in the report it
  came from (as it was at the start, when it has gone since) and a finding opens
  that finding. A counted computer on *Seats to bill* opens its page.
  <!-- since 2.32.0 -->
  - **The other rows about the same thing**: the first few rows of each other table in the report that name it, the worst first,
    such as each person a policy would stop. Select one to open it in the same place.
  - **Who or what it's about** (your team only): the top of that person's, device's, mailbox's, group's or site's own page, with
    what needs attention first.
  - **The sign-ins behind a figure** (your team only, for people who can open *Activity history*): on *Conditional Access in
    practice* and *Sign-in activity*, the newest five sign-ins the row counts, with who, when, which app, where from and whose
    network, and how many there are in all.
  - **What a Conditional Access policy is set to** (your team only), wherever a row counts what one did, and what to do before
    switching a report-only one on.
  - **Copy for a ticket** (your team only) copies the whole row as text, with those sign-ins, when the data was read and a link.
  - **The arrows at the top**, or `j` and `k`, go to the next and previous row without closing the details.
  <!-- /since -->
  - **How long it's been like this**: a row says since when, such as "Not compliant since 3 December 2026 (22 days)", worked
    out from what was read each night. When it began before the records did, or on nights nothing was read, it says so and
    gives no exact day. A person's page and a device's say the same on their History.
  - **The 3 days before and after**: a row about something a person did, or that happened to them, lists what else happened
    to that account, in order. Something known only to the day says it may be before or after. What couldn't be checked is
    named, so a short list isn't taken for an all-clear. For your team only, and only from reports they can open.
  - **While it was off**: on *Admin activity*, turning off a Conditional Access policy or security defaults says for how
    long, who turned it off and on again, and who it covers signed in meanwhile without MFA or with an old protocol. Sign-ins
    are looked at for policies that require MFA in every app or block old protocols. Who signed in without MFA is named only
    to people who can open *Activity history*: anyone else sees how many.
  - **Whose network an address is on**: such as "Example Hosting, a hosting company" beside a sign-in's address. It goes by the network
    number Microsoft gives with each sign-in and a list that comes with Office Sentry, so no address is sent anywhere. It
    never says whether an address is a VPN.
- **Detail reports** (`/tenants/<id>/data/<report>`, each also as PDF, XLSX and CSV),
  grouped as in the report menu ([Detail reports by
  group](#detail-reports-by-group), below). A client's Reports tab (`/tenants/<id>/data`)
  lists every one with what it says about that client: its answer in a sentence and its main
  figure, or *Not read* where there's nothing to go on. A menu of subjects beside the list (above it on a phone) and a
  search box narrow it, and so does *Needs somebody*: the reports whose figure is a problem and that list something
  serious. The worker works the lines out after each collection. A sentence that draws on another report
  leaves that part out for anybody who can't open it, and people signing in for a client see what each report is
  about instead. The menu that opens from each
  report's name and the overview's Reports card list the same reports. Every table can be
  filtered by the values in it (or by age, for dates), sorted, and have columns
  hidden; headers stay visible while scrolling, a table wider than the page says
  how many more columns it has and moves to them, and the view can be saved by
  name and reused on any client. Downloads contain the rows and columns shown.
  The busiest tables have a bar chart that follows the filters (click a bar for
  its rows), and headline figures carry a line of their last 90 days.
  Every headline number opens the rows behind it, here and on the Clients page.
  When a figure relies on data that was never collected for that client, it says
  *Not checked* instead of 0, or that it may be wrong, and a note at the top of
  the report names what to refresh.
  A figure that isn't a count of rows says what they are, such as *Listed by domain*.
  *All clients* says beside the client when one of its figures may be short because of data that was never collected.
  *Show as it was on* (`?on=`) shows a report, its PDF and its XLSX as the
  client was at the end of any earlier day the kept data reaches back to (the
  daily history, 25 months by default), with a link to what changed since then.
  Selecting a day on a report's trend chart shows the report as it was that day.
  The row under the chart names the day picked and its value, steps to the day
  before or after (or press the arrow keys), and opens it; a storage chart shows its history on its own or
  with the forecast.
- **What a report says**: nearly every report opens with a sentence or two in place of its
  description: what matters now, then what changed in the last 30 days. "Of the 23 devices that need attention, 2 belong
  to Global Administrators. Since 24 November, 2 have been fixed." Every number opens exactly the rows it counts.
  - It says only what the client's data proves. A device that has gone from the list isn't called fixed, something that
    couldn't be read is never good news, and there's no "since" when the start of the 30 days can't be compared.
    *Secure Score trend* gives the reason the score moved when its controls add up to it: controls that gained or lost
    points, more computers to count, or controls Microsoft started or stopped counting.
  - Each table's *Filter* also has **Who** (Global Administrators, and people who have left) and **Since** the date 30 days
    ago (new, fixed or changed, with what each cell said then struck out). *Who* needs *Admins and roles* or
    *Leavers* on that client, and nothing hints at it without them.
  - The PDF, the workbook, the API and assistants have the same sentences. A file of only some of the rows, or with a
    column hidden, keeps the description instead, and an emailed copy names nobody. A view filtered on *Who* or *Since* can be saved but not
    emailed. Clients see the description.
  - That covers sign-ins and identity, devices and apps, email, files and Teams, the tenant's
    settings and licences. *Sign-in activity* names who signed in from a country that's new for them, *Inbox rules* a rule that
    hides mail about invoices, *Software weaknesses* the update that closes the most, and *Licences and subscriptions* why the
    bill moved in 90 days, counted at today's prices so correcting a price never looks like growth. A report with nothing
    worth saying keeps its description.
  - When a sentence uses something from another report, such as who is a Global Administrator, only someone who can open
    that report for the client sees it.
- **Graphs that say what moved a figure**: select the small line beside a figure to open it as a graph. Each change on it
  names the rows that joined the count and the ones that left, and why, such as "Compliance: Not compliant, now
  Compliant". *Show the 9 rows* opens exactly those, as they were that day.
  - A device that has gone from the list is said to have gone, not to be fixed. When the rows kept for a day don't add
    up to the figure, or Microsoft answered only in part, the graph says so.
  - *What's left*: Devices, MFA coverage, Microsoft 365 Copilot, Software weaknesses and SharePoint storage have a
    line under their figures, such as "9 devices still to make compliant, up from 8 on 1 October". It opens as a graph of
    the two counts and the gap between them. The graph is in the PDF your team downloads too, and not in emailed copies.
  - *Day by day*: Sign-in activity, Admin activity, Mail flow, and Files and mailbox access show their last 30 days
    as bars. Select a day to see what stood out on it and open its rows. A day with no data is drawn differently from a
    day when nothing happened. Who failed to sign in, and each sign-in, are only for those who can open
    *Activity history*: anyone else sees how many.
  - The Secure Score chart marks the days Microsoft changed how many points there are to get.
  - *What else happened that day*: a selected day also lists what stood out in the client's other reports that day, from the ones
    you can open, and names what couldn't be checked.
  - Every graph works from a keyboard, has its changes as a list under it, and has an address you can share. Clients don't
    see them.
- **Trimming a report**: the eye beside a value in a table's *Filter* leaves its
  rows out (`x=`), *Rows* keeps the first 10, 25, 50 or 100 in the table's order
  (`top=`), and *Columns → Leave this table out* drops a table (`omit=`; the last
  one shown stays, and the page keeps its heading with *Put back*). The PDF, XLSX,
  CSV, saved views, scheduled emails and Every row follow; headline figures still
  count every row.
  The arrows in *Columns* move a column earlier or later (`order=`), and *Usual
  order* puts them back. The page, its cards on a phone, the PDF, XLSX, CSV, a copied
  table, saved views and the team default all follow. A column added to the report
  later takes its usual place, and one that's gone is passed over.

  On a phone a long table shows its first rows with *Show next 20* and *Show all*.
  A search looks through every row and counts what it finds. If a filter or sort
  can't load, the rows on screen stay and *Try again* asks once more.
  A page opens with the first rows of a long list and says how many there are,
  with *Show more* and *Show all* under it: 100 rows of a report's table (40 of
  each when the page has several, and under group headings some from every group,
  each heading keeping its own count), and fewer on Clients, Checks, Projects,
  Today and Client settings, which list every client. The search, the filters,
  sorting, the counts, *Copy* and every download still cover all the rows.
- **Count by any column**: the title over a table's chart is a menu, *By operating system*, with the columns worth
  counting. A table without a chart has *Count by* in *Columns*. Builds of one Windows version are one bar, and a bar
  opens exactly the rows it counts. The choice is in the address (`count=`), so saved views, the PDF and the team
  default keep it.
- **Add a column from another report**: *Columns → Add a column from another report* lists what your other reports know
  about the same people, devices, groups or sites, such as each device's owner's department. It filters, sorts, moves,
  saves and downloads like the table's own columns (`with=`), up to 6 on a page.
  - Rows are matched on Microsoft's id, never on a name. *Not listed* means the other report was read and doesn't have
    that row; *Not known* means it couldn't be read, or not in full.
  - You only see a column from a report you can open on that client. If somebody opens your link without that access, the
    column is left out, the page says why, and a filter on it shows no rows rather than all of them. A row for every
    client says *Not known* for the clients where you can't open the other report.
  - For an email with such a column, the check on who may get it asks about both reports, and so does its copy in Report
    history. Only somebody who can open both can send one. When a scheduled email goes to a client's own people, a
    column is only in it if their portal shows the report it's from. If not, saving the email and its preview say so.
  - A team default leaves them out, and they can't be in an email that goes only when there's something new.
- **Team default views**: someone who can manage settings can make the view on
  screen a report's default for the whole team with *Views → Make this the team's
  default*. The report then opens on it for every client, and its downloads,
  scheduled XLSX attachments and Every row follow (Every row without the row
  limit). *Reset* or `?default=off` shows every row, a link or saved view that
  names its own view isn't touched, and *Settings → Report defaults* lists them,
  opens each one across every client and removes them.
- **Favourite reports**: *Favourite* on a detail report puts it in your
  favourites, which list first in the menu a report's name opens and have their own place in the
  menu on the Reports tab, for every client you open that report on, in the order you starred them (up
  to 30). They're your own, not shared with the team; press it again to take
  the star off.
- **Recently viewed** (staff): the last five reports you opened, on any computer.
  The jump box (`/`) lists them while it's empty, with the client each was for:
  `/` then Enter goes back to the one before. They're also near the top of the
  Reports page and the menu a report's name opens, and in the menu on a client's Reports tab, where they
  open on that client. A report leaves the list when you can no longer open it,
  or its client. Only the report and the client are kept, not when you looked,
  and nobody else sees your list.
- **Looked up recently** (staff): the people and devices whose pages you opened, on *Helpdesk*, on any computer. It keeps
  their ID and client, not when you looked, and shows today's name. One leaves the list when you can no longer open it
  or it's gone from the client's latest data. Nobody else sees your list, and *Clear* empties it and *Recently viewed*.
- **Reports with nothing to show** for a client are in one closed line at the end of the menu a report's name opens, the Reports
  tab and Reports page. The line says how many there are and why: the client has no licence for them, or none of what
  they list, such as administrative units or Cloud PCs. They still open from a search, a link, a favourite or a saved
  view. One that gets something to show goes back to its place, marked *New* for two weeks. A report that couldn't be
  read, or that waits for the client's approval, is never put there: it keeps its place, marked *Not read*. So does one
  where "none" is the answer you opened it for, such as risky users or mail forwarding. It's worked out after each
  collection, and *Show as it was on* a past day lists every report in its place.
- **New in this release**: the reports a release adds have a list of their own
  on the Reports page, beside *All reports* and *By question*.
- **What a saved view shows**: opening one names it, its client and its filters
  above the table. Change a filter and it reads as changed, with *Update*, *Save
  as new* and *Back to saved*; *Rename* is there while it's as saved. Changing
  report keeps the filters the next one has and names those it doesn't.
- **Long reports**: a table comes before its chart unless change over time is the
  question, a filtered table says which rows it has ("2 of 56 accounts") with a
  way back to all of them, and sorting puts rows without a value last either way.
- **Evidence and certifications** (`/tenants/<id>/evidence`): the client's
  schemes, each judged from the data. Packs for other countries are behind a
  link at the end. **Cyber Essentials** and **CE Plus**
  (`/tenants/<id>/evidence/cyber-essentials`, PDF, Word, text, XLSX, CSV)
  show every control as Pass, Fail, Partly or Your evidence, with the
  figures, the fix, a text to paste, what changed since an earlier day and
  what the CE Plus assessor tests, plus the answers for the IASME portal
  (Danzell set, by question number). The **cyber insurance proposal** and
  **supplier security questionnaire** packs judge the controls those forms
  ask about the same way (a gap on a few accounts is Partly) and give the answers
  in each form's wording with text to copy and paste, and the Microsoft 365
  data and date behind each. Questions Microsoft 365 can't answer carry a
  text to complete. Staff can override any answer with a note, which fills
  every form and scheme.
  **Standard answers** (*Settings → Standard answers*, [how they work](docs/standard-answers.md)) are written
  once and used for the clients you tick, where neither the client's own answer nor the data has one. Each
  answer your team wrote says who wrote it and when: the person on your own pages, and your company's name in downloads
  and wherever a client or an auditor reads it. A standard one over a year old isn't used until somebody confirms it.
  A control is only Pass when every check it rests on has run. If one
  couldn't, a certification shows Not collected and every other scheme shows
  Partly, with what wasn't checked and why. Something the client doesn't have
  (no SharePoint licence, no teams) doesn't count against it.
  Antivirus, supported software and updates come from the data where it's
  there. Defender off or out of date on a Windows computer, or an application
  past its support date, is a gap. When all is well on what can be seen, the
  text says so with the numbers and leaves the rest for you to complete, such
  as phones, Macs, servers and licences. Updates still waiting are listed, but
  14 days is never judged: Office Sentry can't see when one was installed.
  An earlier day is judged with the risks accepted on that day, also when one was renewed or withdrawn since.
  For days before the update to 2.12.0 those come from the activity log, so one may be missing, and the page says so.
  **IASME Cyber Assurance**, **ISO/IEC 27001 Annex
  A** (by control number) and **UK GDPR** (the ICO's security outcomes and
  the accountability records) are packs on the same page, with the
  governance and data protection answers to complete, as are the **CIS
  Microsoft 365 benchmark**, **NIST CSF 2.0**, **SOC 2** and the
  **Essential Eight**.
  A pack opens with an index of its sections, each with how much is done and
  what's left, and a **Sections** button stays in view to come back to it.
  Every control and question has its own link to share, and a report opened
  from one shows the way back to it.
  *In place all year* shows an assessor that the Conditional Access policies a scheme rests on were on through the last 12
  months, not only today: a strip for each, when each was off, and how many days were read. It's in the PDF, Word, text and
  XLSX too.
- **Microsoft's security baseline** (`/tenants/<id>/evidence/microsoft-baseline`,
  on the same page): the settings Microsoft recommends for every plan, which it
  calls Baseline Security Mode, as its page listed them on 25 December 2026.
  Office Sentry reads 16 of the 46 and shows each as Met, Partly met or Not met.
  One that couldn't be read this time says why. The other 30 (mostly policies
  inside the Office apps, and SharePoint and Teams admin settings) are always
  listed under **Settings not read**, with where to check each, and never count
  as met. A setting about something the client doesn't have, such as Teams
  Rooms, is listed as not applying.
  For a setting that isn't fully on, **Who would be affected** says who would
  notice if you switched it on, where the data shows it: accounts still using old
  sign-ins, admins without a passkey, apps that sign in with a password. It says
  so when that isn't known. Names show only to people who can open the report
  they come from. They aren't in the API or in a link shared with an auditor.
  Office Sentry can't switch anything on. PDF, Word, text, XLSX and CSV.
- **HIPAA Security Rule** (`/tenants/<id>/evidence/hipaa`, under Data
  protection): the safeguards of 45 CFR §164.308, §164.310 and §164.312 that
  Microsoft 365 speaks to, judged from the data (activity review, leavers,
  access, malware, log-in monitoring, workstations, unique accounts,
  encryption, audit controls, integrity, authentication and transmission),
  each marked required or addressable, with the risk analysis, training,
  incident and contingency plans, facilities and business associate
  agreements as text to complete. Not strict: an addressable specification
  can be met another way.
- **Recommended projects** (`/projects` and `/tenants/<id>/projects`, for roles
  with *Recommended projects*): each client's failing checks and missing
  licences grouped into the projects that fix them (Identity and Conditional
  Access, Device management, Email security, Windows upgrade, Security licence
  upgrade, Move to cloud-only accounts for small businesses still syncing from
  an office server, and more), worst first, with the findings behind each, the
  parts of the project those findings call for, the size of the job and a
  rough estimate. Only work of half a day or more is a project; smaller jobs
  (and urgent small ones, like one admin without MFA) and repairs (directory
  sync that has stopped) are listed as quick fixes on the client's page and
  offered separately in the month-end review. Account managers mark each
  project Proposed, Agreed or Declined with a note (XLSX and CSV of the list),
  and download a client-facing proposal PDF without the notes or estimates.
  Accepted risks don't count, and a project drops off once its findings are
  fixed.
- **Seats to bill** (`/seats`, and on each client's Reports tab), for people who
  charge by the person or computer: how many each client has, beside the
  number agreed with them, who was added and who has gone since last month, and
  what it comes to. Each client's page names everyone who counts and everyone
  who doesn't, with the reason: a guest, a shared mailbox, a service account,
  blocked, no paid licence, a computer not seen lately or listed twice. You
  choose the rules, for all clients or one, and can decide about one account by
  hand. A count that rests on a failed, partial or old collection says *Not
  known* and what it last was, never a lower number. *Record* keeps a month
  as you billed it; recording it again keeps the first version and asks why.
  Clients never see any of it. The file for one client (PDF, XLSX, CSV) has
  names and counts but not what you agreed, so you can send it to them. See
  [Seats to bill](docs/seats-to-bill.md).
- **Renewals to prepare** (`/renewals`, and on each client's reports), for the
  same people: a page for each renewal in the next 90 days, with the licences
  in it, how many aren't used, who could move to a cheaper one, who was given or
  lost one lately, a suggested number and what it costs now and would cost.
  Someone with *Agree seats and record months* can change the number with a
  reason and save it, then download a one-page PDF for the client to sign. That
  PDF has no prices, and nothing else about it reaches a client. A price, date
  or count that isn't known is said. See [Renewals to prepare](docs/renewals.md).

- **Year plan** (on each client's reports), for the same people: laptops to
  replace, licences that renew, Microsoft's changes, recommended projects and
  your own lines on one page, by quarter. Move a line, type the client's price,
  mark what they've agreed, and download a one-page PDF with only the lines and
  prices you ticked. A line is the record it came from, so nothing counts twice.
  What has no price says so and is never £0, and a cost worked out from your
  own prices never reaches the client. See [Year plan](docs/year-plan.md).

- **Check a prospect** (`/prospects`, for roles with *Update projects*; from
  the Clients and Projects pages): a domain that isn't a client yet, judged
  from public information only, with nothing read from its tenant. Whether
  Microsoft knows it as a Microsoft 365 domain and how its people sign in
  (Microsoft's public OpenID metadata and sign-in realm page: Entra ID or
  federated to another system), who receives its mail, and its SPF, DMARC,
  DKIM, MTA-STS and TLS-RPT records, read in the background (task
  `prospect_check`). The page leads with a verdict, then what to raise (why
  it matters and what you'd do, most serious first), what's already good and
  the table of what was read; a branded PDF goes to the meeting. Checks are
  kept (newest 50 listed), can be checked again and deleted, and every check
  and delete is in the activity log.
- **Client view**: client users land on a page that leads with where they
  stand: their grade, the month's verdict and its most urgent item, with
  buttons for the monthly review and its two-page summary. Under it come the
  account manager's note, what was put right this month, and what there is to
  decide, each with who does it, what's needed from them and the cost. Then
  the rest of the list, key numbers, the other reports and who to contact at
  the MSP; they don't see collection internals
  or run logs.
- **Client portal** (*Settings → Client portal*, and a client's *Settings →
  Client portal*; [docs/client-portal.md](docs/client-portal.md)): which pages,
  detail reports and evidence schemes a client's people see, for every client, a
  client group or one client. A client's own choice wins, then what all its
  groups share, then the choice for every client. Clients can mark a
  recommendation done on their side or ask about it; open replies are lines on
  Today, answered on the client's page. The page shows what each of the client's
  people really sees now, and a change that would show or hide something says
  what, and to whom, before it saves. *See as this client* is a read-only
  preview. It only ever narrows what a client account's role allows.
- **Read-only API** (`/api/v1`, *Settings → API*; [docs/api.md](docs/api.md)):
  the clients, findings, reports, changes, evidence and comparisons on the
  portal's pages, as JSON for scripts and reporting tools. Off until someone
  who manages settings turns it on. Staff with *API tokens* make their own
  tokens under *My account → API tokens*; each request uses that person's role and
  client grants as they are at that moment.
- **Branding** (`/admin/branding`): the MSP's name, logo and colour on report
  covers, the portal, the sign-in page and every browser tab's icon and title ("Powered by
  Office Sentry" stays small in the footer), the support contact clients see
  in reports and on the sign-in page,
  and an optional note printed at the end of every report. The name is also
  the email sender's name unless Email delivery sets one.
  Without a colour of its own, reports and emails use the portal's ink blue.
- **Report covers and wording** (`/admin/branding/reports`;
  [docs/report-covers.md](docs/report-covers.md)): what a
  Summary PDF looks like, a signed letter, notices such as confidentiality and
  a limit on liability, company details, and A4 or US Letter. A client can have
  its own look, letter, logo and wording. The letter and the limit on liability
  are off until turned on.
- **Summary and Detailed PDFs**: every client report downloads as either, with
  or without the letter and the legal wording. *Summary* is for a client's
  owner: what was found in plain words and what to do. *Detailed* is for doing
  the work: a job at a time, worst first, with names that open in Microsoft's
  admin pages. Schedules, report plans and *Email this* ask the same question.
- **Dates and times** (*Settings → Branding*): the time zone times are shown
  in on pages, in emails and in client reports, with its abbreviation (14:37
  GMT), and the date style: 16 Oct 2026 with a 24-hour clock, Oct 16, 2026
  with a 12-hour clock, or 2026-10-16. Until an admin picks one it's the
  server's `OFFICESENTRY_TIMEZONE`. Report tables keep their times in UTC, as
  their column headings say, and only their dates follow the style.
- **Numbers and money** (*Settings → Branding*, beside the date style): how
  figures are written on pages, in emails and in client reports and PDFs:
  1,234.56, 1.234,56, 1 234,56 or 1’234.56, with the currency sign before or
  after the amount. CSV files and spreadsheets keep plain numbers, and what
  you type yourself (commentary, messages, the report footer) is printed as
  you typed it.
- **Appearance** (each person's My account page): light, dark or the same as the device, and for staff a colour
  for the menu and buttons (Harbour by default, or Ink, bottle green, navy, claret, graphite or plum) and
  a layout. Compact puts the menu on the left, with smaller text and shorter rows. Modern puts it across the top, with
  more room. Both show the same things in the same places, and both use one *Menu* on a phone.
  *Row height* makes the rows of every list and table tighter or roomier in either. Save to use your layout across devices. Client reports,
  PDFs and emails keep the MSP's branding. In the public demo the same choices are on the My account page,
  and stay in the visitor's own browser.
  A small preview shows the layout, row height, light or dark and colour being chosen; nothing else changes until you save,
  and Cancel puts your choices back.
- **Data retention** (*Settings → Data retention*, `/admin/retention`): every
  collection is kept as a snapshot, so reports can show history and changes.
  By default the last collection of each of the last 30 days and of each of
  the last 12 months is kept whole, the daily history keeps every collection
  for 25 months by storing each object once per version (`state_history.py`),
  and trend figures are kept for good. The page sets how long snapshots, the
  daily history, sign-in detail (IP addresses and locations), the activity
  history, resolved findings, run logs, the activity log and issued reports are
  kept, with a count of what the next daily pass would delete and the date each
  goes back to. A shorter period lists what it would delete before it saves. Every default
  is in [DEPLOY.md](DEPLOY.md#how-long-data-is-kept).
  Phone call totals per person have a period of their own, and the same page
  says whether phone numbers show in full.
- **Security data through the day** (*Settings → Data collection*, `/admin/data-collection`;
  [docs/how-often-clients-are-read.md](docs/how-often-clients-are-read.md)): admin changes, risky users, risk
  detections and Defender alerts are read about every 15 minutes as well as every night (`daytime.py`), so they show and
  alert within the half hour. A read by day isn't a run: what it finds is laid over the night's (`day_pictures.py`) until
  the next one, and history, trends and What changed only compare nights. One that fails or is cut short changes nothing.
  Each alert goes once, whichever finds it first (`change_ledger.py`, and the findings table). It can be nightly only,
  for all clients or for one.
- **Sign-ins through the day**: for clients with Entra ID P1 the sign-in log is read about every 15 minutes into the
  activity history, and the week is summarised again every 4 hours for the reports and the risky sign-in check
  (`daytime.py`, `FOLLOWED`). It waits for what alerts and for the night, and slows down by itself when Microsoft answers
  that there were too many requests.
- **Last read and Refresh now** on each report: when its data was last read, by night or by day
  (`TenantSnapshot.last_read`), and a way to read that report's own sources again (`refreshing.py`) for people with
  *Refresh data*. Each source waits 5 minutes for each client, or an hour when it takes many requests.
- **Defaults and overrides** (a client's *Settings → Defaults and overrides*;
  [docs/client-overrides.md](docs/client-overrides.md)): the settings that
  apply to all clients, as this client has them. Any of them can be given a
  value for this client only (how long its history is kept, which alerts and
  tickets it makes, who its people contact, its licence margin and its client
  portal) and put back on the default. Each all-clients page lists the clients
  that differ. A change that would delete history, or show a client's people
  more than they see now, says exactly what and asks before it saves.
- One client can also have its own answers on insurance and supplier forms, its own ticket fields, laptop price and age, and documentation record. It can show phone numbers in full, or be left out of auditor links.
<!-- since 2.32.0 -->
- **Settings for a client group** (*Settings → Client groups*, then *Settings for this group*): most of the same settings, set once for a group of clients. A client's own value comes first, then its groups in the order you keep, then the setting for all clients. The client's page says which group a value comes from, and a change shows what it would alter before it saves (`client_settings.py`, `web/group_settings.py`).
<!-- /since -->

### Detail reports by group

Each report is listed under its group in the report menu, in menu order. Who can open one goes by its area (users and
sign-ins, email, files and Teams, devices and apps, or tenant and licences), which roles choose from.

#### Users

- *All users*: every account with its department, job title, manager,
  licences, source (cloud or synced) and last sign-in; each manager with
  their direct reports; member counts by department. Accounts reporting to
  a manager whose sign-in is blocked are flagged.
  *Columns* also has each account's email address, company, office, city,
  country, employee ID and employee type, and downloads include them.
- *New starters, fully set up*: everyone whose account was added in the last 90
  days, and what's still missing: a licence, a second factor, a manager or
  department, the teams and groups most of their department is in, a device, or
  a first sign-in. What somebody should have is judged by the people they work
  with: at least three quarters of a department of three or more, or nine in ten
  of the whole company. Accounts made ready for somebody who hasn't started are
  listed apart, with what to finish before their first day. A new account with
  an admin role is always flagged, since that's also how somebody who broke in
  stays in. It says who added each account where the directory audit log has it.
  Shared mailboxes, rooms and guests aren't counted, and somebody who has left
  again is under *Leavers*. An outside account set up as a member is listed as
  from outside, with nothing to set up, unless it holds an admin role. Like *Leavers*, it leaves out what comes from a
  report you can't open.
- *Leavers, fully closed*: every blocked account with what's still open on it
  (licences and what they cost, forwarding, phones and tablets, access to other
  mailboxes, shared files, devices, admin roles, and groups and lists nobody
  else owns), what to do about each, and the leavers with nothing left. It's
  the checklist on a person's own page for everybody who has left. Shared
  mailboxes, rooms and new starters' accounts aren't counted as leavers. App
  registrations, Power Automate flows and phone numbers aren't collected.

  Both draw on other reports, and follow each person's access to them: what
  comes from a report you can't open is left out, and the page says so.
  Emailing one, or opening a copy that was emailed, needs access to all of them.
- *Inactive accounts*: members and guests with no sign-in for 90 days, or
  never signed in and created over 30 days ago (admins and licensed accounts
  first), guest invitations still unaccepted after 30 days, and disabled
  accounts still holding licences or admin roles. Sign-in dates need Entra ID
  P1.
  A sign-in counts from whichever is newer, the directory or the sign-in log, and failed tries never count.
- *Deleted users and groups*: the Entra ID recycle bin. Every deleted user
  (member or guest, the licences it held) and deleted team or Microsoft 365
  group, when it was deleted and the days left before Microsoft removes it
  for good after 30 days. Licensed members and teams with 7 days or less
  left are flagged. Restoring is done in the Entra or Microsoft 365 admin
  centre; Office Sentry only reads the recycle bin.

#### Sign-in and MFA

- *MFA coverage*: who has set up MFA, who is required to use it (Security
  Defaults, Conditional Access or per-user MFA) and where the two don't match:
  how the tenant requires it, accounts with a gap (admins first), protected
  accounts by method, and whether guests are required to use it.
  *Users with MFA* counts the client's own enabled accounts, here and on every
  other page: not guests, blocked accounts or people who have left. An account
  without MFA that Microsoft lists but the directory doesn't have is named
  beside the figure.
- *Passwords and sign-in methods*: how each member signs in and how strong
  that is (phishing-resistant: passkey, security key, Windows Hello or
  certificate; Authenticator app or token; phone only; none), admins
  without a phishing-resistant method, people whose only second factor is a
  text or call, who can sign in without a password or reset their own, and
  the method each person is asked for first. The tenant's authentication
  methods policy (which methods are on and for whom, SMS, voice and email
  one-time passcodes, the registration campaign, system-preferred MFA)
  against what's recommended, and the authentication strengths Conditional
  Access requires. Password hygiene: password age, passwords set to never
  expire, accounts that never signed in with a password set long ago, and
  each domain's password expiry policy. Who hasn't set up MFA at all stays
  in *MFA coverage*.
  *Password age* also has the day each password runs out, by the policy of
  the account's domain. On-premises Active Directory and other sign-in
  services set their own, so those accounts say which one does.

  Microsoft stops sending text and voice codes on 1 February 2027, and on
  1 July 2027 for Global Administrators and external users. The report starts
  with everyone who has nothing else, each with their own date, since from then
  they must register a passkey before they can sign in. A client with its own
  telephony provider isn't affected, and Office Sentry can't see whether it has
  one.
- *Sign-in activity*: the last 7 days of interactive sign-ins from the
  Entra ID sign-in log (Entra ID P1), summarised rather than stored: accounts
  with repeated failures (wrong passwords, lockouts), addresses failing
  against several accounts (password spraying), successful sign-ins from
  countries the tenant rarely uses, successful sign-ins that needed only a
  password, failure reasons in plain English (MFA and other prompts counted
  apart from failures), and sign-ins by country, app and account. With
  Entra ID P2, risky sign-ins too. Each run reads on from where the last
  one stopped, into the activity history, and says which part is still to
  read if it stops. Each account's page shows its own summary.
  *Sign-ins from unmanaged devices* lists who signed in on a phone or computer
  that Intune doesn't manage, on what and to which apps. Computers joined to an
  on-premises domain aren't counted. Clients without Intune don't have it.
  Beside each unusual country, *Seen before* says whether it's the first time
  for anyone at the client, the first time for that person, or when they were
  last there. It looks back as far as the daily summaries go, says how far that
  is, and stays blank in a client's first month.
  The apps, countries and addresses beside sign-ins without MFA, and beside
  unusual countries, are only those of the sign-ins the row is about.
- *Conditional Access coverage*: every policy in plain words, and for each
  account which enforced policy requires MFA, whether legacy sign-in is
  blocked, which policies exclude it (group membership expanded), and whether
  an enforced policy requires a compliant or hybrid-joined device. Further down
  the page, *Session controls*: how often people must sign in, persistent
  browser, app-enforced restrictions, Defender for Cloud Apps and resilience
  defaults, per policy, with the policy state shown separately. Then *Change
  history*: policy additions, edits and removals between consecutive collections
  over the last 90 days, with before and after values. Same-day reversals stay
  separate.
  Beside each policy, *In place, last 12 months* is a strip of the year: on, report-only, off, and days that weren't read,
  with the same in words ("On since 31 January 2026, except 3 to 10 December 2026"). The CSV, XLSX and PDF have the words.
- *Conditional Access in practice*: what each policy did over the last 30 days,
  counted from the sign-in log (Entra ID P1), and what a report-only policy
  would do if it were switched on: who got in and wouldn't have, on which apps
  and devices, and who would be asked for MFA, flagged when they haven't set it
  up. A report-only policy is judged from when it was last changed. For the
  others: which stopped somebody, who and why, and which applied to nobody. It
  lists up to 500 people for a policy and counts everyone. Only sign-ins where
  somebody typed or tapped something count, not the ones apps make in the
  background. Sign-ins kept from before 2.13 are read again over the first
  nights, 50,000 a night at most.
  For the client, add it to a custom report and leave it at one table: the
  headline figures and the report-only policies, without anyone's name. Where
  you show a client this report but not *MFA coverage*, it leaves out who has
  set up MFA.
- *Legacy sign-ins*: SMTP AUTH, IMAP, POP and other basic-auth sign-ins from
  the last 30 days of the sign-in log (Entra ID P1), and which mailboxes
  still allow SMTP AUTH, POP and IMAP.
  *Columns* also shows whether each mailbox opens in Outlook, on the web, in
  phone mail apps and through EWS.
- *Hybrid identity*: whether accounts are synced from on-premises Active
  Directory, when directory sync and password hash sync last ran, which
  domains are federated, admin accounts synced from AD, and synced versus
  cloud-only account counts. Cloud-only tenants are labelled as such.
  Its *Sync clashes* table lists the accounts, groups and contacts whose
  address Microsoft left out because something else already has it, and which
  account has it, where Office Sentry knows.

#### Admin rights

- *Admins and roles*: every admin role holder with MFA, PIM and sign-in
  status, privileged roles apart from the rest, and a break-glass check.
  Someone who holds a role through a group for a limited time (PIM for groups)
  shows until when. Needs `PrivilegedAssignmentSchedule.Read.AzureADGroup`,
  added in 2.8.
  With Entra ID P2 it also shows what each privileged role asks for when someone
  activates it (approval, MFA, a reason) and how long it then lasts. If someone
  is eligible for a role that doesn't ask for MFA it's flagged, and so is
  Global Administrator without approval.
  *Exchange's own admin groups* lists who was added to a group such as
  Discovery Management or Recipient Management in Exchange itself. They can do
  what it allows without holding any role in Entra ID.
  Groups that Exchange fills from an Entra ID role aren't listed, unless
  somebody put one inside another group in Exchange.
- *Routes to admin*: who could end up with admin rights they don't hold all
  the time, and by which route: owning a group that holds an admin role,
  owning an app that can hand out admin rights, holding a role that can do
  more than its name says, or being able to switch a role on. One row for each
  person or app, the most serious first, with how it works and how to close it.
  Then the apps that could hand out admin rights with nobody signed in, and
  who owns each. It ends with everything it looked at: what couldn't be read,
  isn't licensed or hasn't been collected says so, and a figure of nought then
  reads *Not known*. It draws on *Admins and roles*, *Apps and consents*,
  *Empty, nested and dynamic groups* and *Administrative units*, and leaves out
  what comes from one you can't open. The roles and permissions it goes by were
  compared with Microsoft's own lists on 24 December 2026. An empty list isn't
  proof: the page names what it doesn't look at, such as roles inside Exchange,
  Intune and Azure, who could reset somebody's password, access packages, and
  accounts synced from a client's own servers. A client's own people see it
  only when you select it by name for their portal. It needs no new permission.
  The check *Nobody can give themselves admin rights* watches for a new way in
  through a group or an app somebody controls, and alerts like any other check.
  The first complete collection is each client's starting point: those routes
  are listed as findings, and nobody is alerted. If two weeks go by without a
  complete one, what could be read by then is the starting point. After that,
  a collection that misses part of what it needs, such as the owners of one
  app, still opens new routes but closes none, and the check says what's
  missing. One that misses a whole source, such as who holds admin roles,
  opens and closes nothing. When the members of a group that holds an admin
  role couldn't be read, the finding says that it may be somebody who's already
  an admin through that group. The finding, the alert
  and the ticket carry only a reference, such as *Route 7KQ2M9XA*: who it is,
  and how, is next to the same reference in the report, for people who can
  open it. A route to full control is rated high; one with less reach, or being
  able to switch on owning a group, medium. A client's own people see the check
  only when the report is selected for them. Otherwise it's left out of their
  pages, their downloads and what you email them, and Reviews says so. An alert
  that goes to them and to your team is then sent as two emails: theirs without
  it, and your team's with everything.
- *PIM role activations*: who activated an admin role through Privileged Identity
  Management, which role and when. Only successful, completed activations count.
- *Access reviews* (Entra ID P2, or ID Governance): every access review set
  up in Entra ID, what it covers, who reviews and how often, then each round
  of the last 13 months with how many decisions were made and how many people
  are to be removed. It says first whether admin roles and guests are reviewed
  at all, and which reviews nobody acts on. Two checks and the evidence packs
  use it; a client without the licence keeps its own written answer. Needs
  `AccessReview.Read.All`, added in 2.8.
- *Intune admins*: who can manage devices through Intune's own admin roles,
  which Admins and roles doesn't show, or through an Entra ID role that covers
  Intune: through which group, over which devices and people, and whether they
  have MFA. Then each Intune role in use, built in or custom, with the groups
  that hold it. Needs Intune and `DeviceManagementRBAC.Read.All`, added in 2.8.
- *Administrative units*: every unit with its membership (assigned or
  dynamic, and whether the rule is paused), restricted management units, how
  many users, groups and devices are in each and which admins are scoped to
  it; every scoped admin, flagged when the account is blocked or a guest;
  and the members of each unit by name. Each person's page shows the units
  they are in and administer.

#### Security and alerts

- *People to look at first*: whose account would worry you most if it were
  stolen, for a review call. Each person has their reasons in words, never a
  score: an account Microsoft says is at risk, mail sent outside, a dangerous
  link they went on to, a threat on their computer, an admin role, other
  people's mailboxes, a missing or weak second factor, failed phishing tests
  and a device that isn't secure. Somebody is listed when something already
  looks wrong, or when their account could do a lot of damage and is easy to
  steal. Then what to do about each reason, and what was looked at: anything
  that isn't licensed or couldn't be read says so.
  It also names an inbox rule that hides mail about invoices or payments, other
  ways somebody could get admin rights (such as owning a group that holds a
  role), and signing in with only a password through an old mail app. The ways
  to admin rights show only to somebody who can open *Routes to admin* and the
  reports it draws on. They're never in an emailed copy. A client's own people
  see them if you picked those reports for them.
- *Security alerts*: Microsoft Defender's open incidents and alerts, most severe first, with who is dealing with each and the accounts and devices each names, then the alerts resolved in the last 30 days and what they turned out to be. A check fails while a high or medium alert is open. Never the email, file name or command behind an alert.
  Alerts from data loss prevention and insider risk management are counted
  apart, and the table filters by where an alert came from.
- *Risky users* (Entra ID P2): accounts Entra ID Protection rates at risk
  or confirmed compromised, with the risk level and why, then the risk
  remediated, dismissed or confirmed safe in the last 90 days and how. A
  check fails while any account is at risk, and the account's page flags it.
  Further down the page, *Risk detections*: why each of those accounts was
  flagged, for the last 90 days. Each kind of risk (a leaked password, password spraying,
  an unfamiliar place) with how many are still open, how many accounts it
  touched and what to do about it, then every detection with its place, IP
  address and how it ended. Needs `IdentityRiskEvent.Read.All`, added in 2.8.
- *Secure Score trend*: Secure Score over time and month by month, the
  controls whose points changed in the last 30 days and what happened to each, and where the points
  are: each control's points now against the most possible, with its user
  impact and effort.
- *Data protection*: whether anything stops sensitive data from leaving by
  email, SharePoint, OneDrive, Teams or computers, and how long things are
  kept there. Data loss policies, with the ones that are only testing
  flagged, what each rule looks for and does, the sensitivity labels and who
  can use each, retention policies and labels, and the alerts that are set
  up. Read from Microsoft Purview (nine `Get-` commands); it reads the
  rules, never the files, and can't say how many files carry a label. A part
  that couldn't be read says *Not known*, never none.

#### Sharing and outside access

- *Guests and sharing*: invitation, consent and SharePoint sharing settings,
  and every guest with invitation state and last sign-in.
  Each guest's *From* names the organisation it comes from, to filter on.

  Somebody who signs in with another organisation's account can be set up here
  as a member instead of a guest. Companies with several tenants often do that
  on purpose, to share their people. They're counted with the guests here, in
  *All users*, *Inactive accounts*, *Group membership* and the evidence packs,
  so the totals agree, and lists of accounts call them *Member from outside*.
  That's only a fact about the account, unless it holds an admin role, which
  the *No guests or members from outside hold admin roles* check flags.
  Conditional Access and MFA still go by how Microsoft marks the account, so
  the policies shown for each person are the ones that really apply.
- *Outside organisations*: which other companies can still reach something here,
  and through what, for when the work with a supplier has finished. It puts
  together guest accounts, shared files and folders, teams and groups, private
  and shared channels, sites, email lists, mail forwarding, inbox rules and
  admin roles by the domain after the @. Organisations that get mail
  automatically or hold a privileged role come first, then those whose guest
  accounts nobody has used for 90 days (Entra ID P1). Personal addresses, such
  as Gmail, are listed one by one, since nothing says who they work for. Files
  shared with anyone who has the link can't be put down to a company, so they're
  counted apart. An outside account is known by where it signs in, so one set up
  as a member counts too. Somebody whose only address is one of the client's own
  is listed by name under *Organisation not known*, and a note says how many
  there are and how many hold an admin role. Partners with delegated admin access and other
  companies' apps aren't counted here. Like *Leavers*, it leaves out what comes
  from a report you can't open.
- *Shared files*: every file and folder shared with anyone, with people
  outside the organisation or with the whole organisation. Needs
  `Sites.Read.All`.
  A link or somebody's access goes from the list once its end date passes. Its
  finding then closes, saying so, and isn't counted or sent as fixed.
- *File and folder permissions*: who can open each shared file or folder
  in SharePoint and OneDrive and how (given access directly, sent a link,
  an anyone or organisation-wide link), who shared it and when, what was
  newly shared in the last 30 days, links past their expiry or expiring
  within 30 days, and access by person with guests and outside addresses
  first. After a library's first walk, each night asks Microsoft only for
  what changed in it and re-reads those items' permissions; every library
  is walked whole again after 30 days. Needs `Sites.Read.All`.
  What an item inherits from its library or folder isn't counted as its own,
  even where SharePoint has copied the site's groups to it. Something shared
  before a library was first read has no shared date unless Microsoft gives
  one, and isn't counted as newly shared.
- *Trusted organisations and locations*: the cross-tenant access settings (what other organisations' people can do here, as guests and in Teams shared channels, and whether their MFA and devices are trusted), each organisation with settings of its own, and every named location with the Conditional Access policies that include or leave it out. Trusting every organisation's MFA and wide IP ranges marked trusted are flagged.

#### SharePoint and OneDrive

- *SharePoint sites*: every site's storage and growth, sites shared outside
  the organisation and inactive sites, from Microsoft's usage reports.
- *Site access*: who can reach each SharePoint site and how. Sites with
  no enabled owner or a single one (the Microsoft 365 group's owners, or
  the site administrators of a site with no group), each site's owners,
  administrators, members and guests, what the default library grants
  and to whom (site groups, groups, people, "Everyone"), every guest and
  the sites they can reach, and the people who administer many sites.
  Read from each site's hidden user list and default library with
  `Sites.Read.All`; SharePoint group members on sites with no group are
  in Site permissions.
- *Site permissions*: each team site's SharePoint groups (its owners,
  members, visitors and any others) and who is in them, the lists,
  libraries and subsites that stopped inheriting their site's
  permissions, and everyone in a site's groups by person, guests first. A
  guest in an owners group has full control and fails a check. Read
  through SharePoint's own API with `Sites.Read.All` on Office 365
  SharePoint Online and the app's certificate; until the client approves
  that permission the report says it's waiting. SharePoint only tells an
  app with full control of every site who holds which permission level, so
  the report doesn't show people given access to a site one by one or a
  group whose level was changed, and it says so. A group that hides its
  members shows as hidden, never as empty.
- *SharePoint storage*: for a client whose SharePoint is filling up. How
  full the tenant is (its quota estimated from licences: 1 TB + 10 GB per
  licence + extra storage) and when it will be full at the current rate;
  where the space goes (current files, older versions, recycle bins,
  Preservation Hold libraries, other); every site and library by size;
  the largest folders and files, the files with the most version history,
  the largest files untouched for two years and the largest recycle bin
  items, each with what to do about it; and OneDrives over 80% of their own
  quota with their largest files. Sizes come from SharePoint's own storage
  figures (`SMTotalSize`), which include every version. Needs
  `Sites.Read.All`.
  A file saved once has no older versions, and where SharePoint doesn't say
  how much of a file is older versions the report says so. Microsoft's own
  sites, such as the search centre, are left out.
  *Libraries that keep few older versions* lists document libraries with
  version history off, or keeping fewer than the 100 versions Microsoft
  advises, where an overwritten or encrypted file may not come back. It needs
  the 2.2 SharePoint permission.
- *OneDrive*: the OneDrives of people who've left, what each person shares
  from their OneDrive with anyone, the whole organisation or people outside,
  and every OneDrive with its storage against its quota, files and last
  activity, with storage over time.

#### Teams, groups and phones

- *Teams channels, guests and apps*: each team's private and shared
  channels with their members, owners, guests and people from other
  organisations, the apps added to each team (custom uploads flagged), and
  teams with no activity in 90 days. Channels and apps need the 2.2
  permissions; until a client approves them the report says it's waiting.
  *What members and guests can change* shows each team's settings, whether
  it's archived, and which teams let a guest delete a channel. An archived
  team isn't counted as inactive.
- *Groups and Teams*: who can create teams and groups, whether guests are
  allowed and unused groups expire, teams and Microsoft 365 groups with no
  enabled owner or a single one, every team and group with its owners,
  members and guests, every guest in a team or group, and counts of security
  groups and distribution lists.
  *Unused Microsoft 365 groups* are the ones that aren't teams, are older than
  90 days and had no activity in the last 90 days.
- *Group membership*: who is in which team, Microsoft 365 group, security
  group and distribution list: each person's groups, each group's members,
  and every membership in one table. Members are the people added to a group
  itself, not those in a group inside it.
- *Empty, nested and dynamic groups*: groups with no members, security
  groups and distribution lists that contain other groups (and how many
  levels deep), dynamic groups with their rule, flagging paused ones, teams
  and groups about to expire (and whether an owner can renew them),
  role-assignable groups, and blocked accounts still in groups.
  Shared, room and equipment mailboxes aren't counted as blocked accounts,
  because sign-in is meant to be blocked for them.
  Dynamic groups on the old memberOf rule, which Microsoft stopped updating on
  3 November 2026, are flagged until they're moved to its replacement.
- *Teams phone numbers*: every number, what it's used for and who provides it
  (a Calling Plan, Operator Connect or Direct Routing); the ones nobody uses,
  because they aren't assigned or their user is blocked or gone; and Calling
  Plan licences whose holder has no number, with what they cost at your
  prices. Numbers show the country code and last three digits unless *Settings
  → Data retention* says to show them in full. Needs
  `TeamsTelephoneNumber.Read.All`, added in 2.10. Not offered in GCC High, the
  US DoD cloud or China.
- *Teams phone calls*: what calls to and from outside numbers cost each month,
  who made them, which countries they went to, and which numbers had no calls
  in the months kept. Microsoft only prices calls on its own Calling Plans:
  where a phone company bills the calls, the report says so rather than
  showing a cost of zero, and it can't say where Direct Routing calls went.
  The collector adds calls up as it reads them, so a call, its time and the
  outside number are never stored. The tables about people are left out of
  emailed and approved copies. It opens only with the *Phone calls* capability
  (Administrator, Team leader and Account manager to start with). Needs
  `CallRecord-PstnCalls.Read.All`, added in 2.10, never the permission that
  reads every call record. Not offered in China.

#### Mailboxes

- *Mail forwarding*: every forward (admin-set or inbox rule), and the
  outbound spam policies and remote domains that allow or block it.
- *Inbox rules*: rules that forward outside, delete or hide mail, every
  rule that sends mail elsewhere, and every rule in every mailbox.
- *Mailbox permissions*: full access, send as and send on behalf, by person
  and by mailbox, with blocked, guest and outside accounts flagged. Rarer
  rights are named too, such as changing who has access.
- *Shared mailboxes*: shared, room and equipment mailboxes whose account can
  be signed in to, their last sign-in, who has access, and their size.
- *Mailbox size*: each mailbox's size against its send quota
  (`Get-MailboxStatistics`), with mailboxes over 90% flagged. Further down the
  page, *Growth and forecast*: each mailbox's growth over one and three months
  from Office Sentry's own kept snapshots, the date each will fill at that
  rate, and the client's total month by month.
  *Months until full* gives the same forecast as a number to sort on.
- *Mailbox holds and archiving*: which mailboxes are on litigation hold or
  have an online archive, leavers' mailboxes (blocked or converted) that
  aren't on hold, and large mailboxes without an archive that are close to
  their quota.
- *Mailbox auditing*: the Exchange organisation default beside the auditing
  flag returned for each mailbox. Off and unknown values stay visible even
  when the organisation check passes.
  Mailboxes Exchange keeps for itself, such as the Discovery Search Mailbox,
  are left out.
- *Automatic replies*: mailboxes sending an out-of-office reply (Graph,
  `MailboxSettings.Read`), who outside hears it, and replies on for over 30
  days on an active account, dated from the kept snapshots.
- *Distribution lists*: members, owners and who outside can mail each list,
  with empty, ownerless and unused lists flagged. How much mail each gets is
  counted from the message trace (`Get-MessageTraceV2`, read 10 days at a
  time from where the last run stopped) and kept per day for 90 days.
  Lists hidden from the address list are marked.

#### Email security and delivery

- *What email protection stopped*: phishing, malware and spam caught each day
  for 90 days and by which kind of check, dangerous links people clicked and
  whether any may have opened, settings weaker than Microsoft's Standard and
  Strict presets, and what the Tenant Allow/Block List lets past the filter.
  Link clicks need Defender for Office 365. Microsoft lists them for only 7
  days, so Office Sentry adds each night's to its own 90-day history. Days
  Microsoft gave no figures for, and parts that couldn't be read or aren't in
  the client's licence, are named as such and never shown as 0.
- *Quarantine and threats*: mail Microsoft quarantined in the last 30 days by
  kind (phishing, malware, spam, bulk, mail flow rules), the people sent the
  most phishing and malware, messages people asked to have released that
  nobody has answered, and phishing or malware that was released
  (`Get-QuarantineMessage`; subjects are never kept).
- *Mail rules and protection*: every mail flow (transport) rule in the order
  it runs, with what it picks mail out by, what it does and its exceptions
  in plain words; inbound and outbound connectors (servers, domains,
  encryption); and the anti-spam, anti-phishing and anti-malware policies,
  with Safe Links and Safe Attachments where Defender for Office 365 is
  licensed, each with whom it applies to and whether a Standard or Strict
  preset covers them (`Get-TransportRule`, `Get-InboundConnector`,
  `Get-OutboundConnector` and the policy and rule cmdlets of each kind).
  Rules that skip spam filtering or send mail outside, sender domains allowed
  past the spam filter and protection turned off come first.
  *Mailboxes with limits of their own* are the ones only some people can
  write to, or whose size and recipient limits aren't what most here have.
- *Email domains*: SPF (with DNS lookup count), DMARC and DKIM for every
  verified domain, from public DNS. SPF checks also catch multiple records,
  +all/?all, the ptr mechanism and includes that publish no SPF record;
  DMARC checks catch multiple records, a missing p= policy, pct below 100,
  sp=none and no rua= address. Domains that receive mail are also checked
  for MTA-STS (the `_mta-sts` record and the policy file at
  `https://mta-sts.<domain>/.well-known/mta-sts.txt`: mode, mx hosts
  covering the domain's MX, max_age; fetched like sending servers do, with
  no redirects) and TLS-RPT (`_smtp._tls`). MTA-STS and TLS-RPT have their own
  checks.
- *Mail flow by domain*: for each of the tenant's domains, how much mail
  came in, went out and passed between colleagues, and how much was
  delivered, sent to Junk, quarantined or failed, counted per day from the
  message trace and kept for 30 days (only counts, never subjects or
  addresses). Domains where more than 5% of mail fails are flagged. Also
  Microsoft's top 20 spam and phishing recipients for the last 30 days
  (`Get-MailTrafficSummaryReport`).
- *Phishing simulations and training*: every phishing simulation run from
  Microsoft Defender in the last 12 months, with how many people clicked,
  fell for it and reported it; who keeps falling for them; the training
  people were given and haven't finished; and everyone tested. Its check
  names people who fell for one and still have training to do. Where it
  shows two or more simulations a year reaching most of the staff, it also
  answers the staff training question on insurance and compliance forms;
  otherwise that stays yours to write. The results of the newest 24
  simulations are read. Needs Defender for Office 365 Plan 2 and
  `AttackSimulation.Read.All`, added in 2.8; until a client approves it the
  report says it's waiting. Commercial cloud only.
- *Outlook and mail apps*: which Outlook release each person connects with
  on Windows and Mac, flagged once Microsoft's support for it ends (Outlook
  2016 and 2019 ended on 14 Oct 2025, and Outlook 2021 on 13 Oct 2026),
  with whether their licence includes the desktop apps to move to Microsoft
  365's Outlook; who uses POP, IMAP or SMTP apps (a phone's own mail app, a
  scanner sending as someone); and every mail app each person used in the
  last 30 days. From Microsoft's email apps usage report
  (`Reports.Read.All`), so it needs no Entra ID P1.

#### Computers and phones

- *Devices*: operating systems with Windows support dates, Intune devices
  that are non-compliant, unencrypted, out of support or not checking in,
  every managed device, which Windows computers joined to Entra ID have
  their BitLocker recovery key saved there (never the key itself), and
  every Entra ID device record by last activity. Tenants without Intune
  still get the Entra records and Windows versions.
  Windows versions cover every computer in use, whether it's in Intune or
  only known to Entra ID. Computers marked as personal in Intune aren't
  checked for encryption, and a device Intune calls compliant with no
  compliance policy behind it isn't counted as compliant.
  Also which computers back up their local admin password with Windows LAPS (never the password), with its own check.
  For each device that isn't compliant it says which settings it fails, such as
  BitLocker or an old system version. *Why devices aren't compliant* counts the
  devices behind each setting and says what puts it right. The findings and the
  device's page give the same reasons. It also has the day Intune's management
  certificate on each device runs out: once it has, the device can't check in
  until it's enrolled again. Where Microsoft won't say why, the report just says
  *Not compliant*.
- *Laptop protection*: whether Microsoft Defender Antivirus is on, up to date
  and scanning on every Windows laptop and desktop Intune manages, and each
  threat it found with what happened to it, the ones that still need someone
  first. A computer with no report in the last 30 days, or a report with gaps,
  is *Not known*, never *Protected*. Intune only knows about Microsoft's
  antivirus, so one that's off may have another product: the report says to
  check.
- *Software weaknesses*: which updates would close the most known weaknesses
  (CVEs) across a client's devices, which weaknesses have a published attack,
  which software is no longer supported or soon won't be, and what each
  device needs. It opens with a few plain answers a client can read, such as
  how much updating the first three programs would close. It reads Microsoft
  Defender for Endpoint, which Microsoft includes with Defender for Business
  (part of Microsoft 365 Business Premium) and Defender for Endpoint Plan 2,
  not Plan 1. One weakness is one CVE in one program on one device, so the
  tables add up; Microsoft's portal counts each CVE once. A device Defender
  has no software for is *Not known*, never clear, and a client without the
  licence, or that hasn't approved access to Defender yet, is told so.
- *Installed apps*: every app Intune has found on managed devices and how many devices have it, each app's versions newest first, and remote access tools (AnyDesk, ScreenConnect, TeamViewer and others) flagged to check they're expected.
- *Intune policies*: which platforms have enrolled devices but no
  compliance policy, what each compliance policy requires, configuration
  profiles and Windows update rings (deferrals, restart deadline, paused),
  endpoint security and settings catalog policies, and app protection for
  iPhones and Android phones (PIN, sharing, copy and paste, backups), each
  with who it's assigned to. Policies assigned to nobody and paused update
  rings are flagged.
- *Autopilot and enrolment*: every computer registered with Windows
  Autopilot by serial number, and whether it's set up, never was (still in
  its box, or set up another way), failed, or has left Intune since. Then
  who may enrol a device, for each platform and policy: whether it's
  allowed, whether people's own devices are, and which OS versions; and the
  personal devices enrolled now. Its check fails while the default policy
  lets personal devices in. Needs Intune and
  `DeviceManagementServiceConfig.Read.All`, added in 2.8; until a client
  approves it the report says it's waiting.
  It also lists Intune's Apple push certificate, app purchase tokens and
  enrolment tokens, when each runs out and the Apple account it was made with.
- *Laptop replacement plan*: which of a client's laptops to replace now,
  within 12 months and in each year after, with why, and what to budget when
  you've set a price. A laptop is due when it reaches the age you replace them
  at (4 years unless you change it) or can't run Windows 11. Microsoft gives
  no purchase date, so age counts from the day a laptop was enrolled in
  Intune: one bought earlier, or wiped and enrolled again, is older than it
  looks. Slow starts, blue screens, a nearly full drive, a hard disk and an
  unsupported Windows version are listed as problems to look at first. Those,
  and whether a laptop can run Windows 11, need Endpoint analytics; without it
  the plan goes by age and says so. Desktops, personal and virtual computers
  are left out and counted.
- *Mobile devices*: phones and tablets syncing mail (`Get-MobileDevice` and
  `Get-MobileDeviceStatistics`), with which app and when each last synced;
  leavers' devices still connected, ones waiting for approval and ones
  unused for 90 days come first.

#### Apps and Copilot

- *Apps and consents*: third-party apps with what they were granted
  (application permissions, tenant-wide and per-user consent), and app
  registration secrets or certificates expiring.
  *Single sign-on certificates* lists each app people sign in to through SAML
  and when its certificate runs out, with whether another lasts longer. Coming
  up lists them too.
  *Who can use each app* says whether everyone here can sign in to an app or
  only the people and groups it was given to, and who they are. *Owners* says
  whose name is on each app registered in the tenant.
  It also has the secrets and certificates added to each app inside the client
  (their dates and IDs, never the secrets), each app's ID, which opens every
  client that has it, and a table of the apps that hold no permissions.
- *Unused apps*: every app from outside Microsoft with when it last signed
  in (signing people in, on its own, or called as an API), from Entra ID's
  app sign-in activity (needs Entra ID P1). Apps unused for 90 days that
  still hold application permissions or consent are flagged.
  Each app also shows the delegated permissions people or an admin gave it,
  and the apps registered in the tenant have their own table: registrations
  unused for 90 days whose secret or certificate still works are flagged.
- *AI tools and agents*: the AI tools people have connected to their work
  account or have on a managed device, such as ChatGPT or Otter.ai: who has
  each, what it can reach (email, files, meetings), when it was last used
  and whether an admin approved it. Every number opens the people or devices
  behind it. Mark the ones a client is happy with as allowed and only the
  others stay flagged; one that can reach more later is flagged again.
  Only devices the company owns are named; personal ones are counted.
  That's a note in Office Sentry and changes nothing at Microsoft.
  Connected tools are recognised by their app ID and installed ones by their
  whole name (`officesentry/known_apps.py`, `officesentry/ai_tools.py`),
  never by a word in a name. A tool used in a browser without connecting an
  account can't be seen. Last used needs Entra ID P1, and devices need
  Intune. *AI agents*, below, is on the same page.
- *AI agents*: the AI agents with their own identity in Entra ID
  (Microsoft Entra Agent ID, from tools such as Copilot Studio): which app
  made each and from which blueprint, whether it's switched on, what it can
  reach on its own (application permissions) or for people (consent), and
  any admin role it holds. Agents that can read mail or files, change the
  directory or hold a powerful role, and agents Microsoft has switched off,
  are flagged. Needs `AgentIdentity.Read.All`, added in 2.6; until a client
  approves it the report says it's waiting.
- *Ready for Copilot*: what people could suddenly find if Copilot were
  switched on. Sites everyone can open (shared with everyone, or a public
  team), files and folders shared with everyone and whether Copilot finds
  them straight away or only for people who opened the link, sites with no
  owner, whether labels and data loss rules keep anything out, and how many
  people already have a Copilot licence. *Check first* is a guess from names
  ("payroll", "contract"): what's inside a file is never read. Needs no
  Copilot licence and no new permission; the labels and data loss rules come
  from *Data protection*, and say *Not known* without it.
- *Microsoft 365 Copilot*: who uses the Copilot licences you pay for (share
  of people with Copilot who used it in the last 30 days, with a trend from
  Office Sentry's own history), in which apps (Copilot Chat, Teams, Outlook,
  Word, Excel, PowerPoint, OneNote, Loop), how much each person used it in
  the last 7 days (the things Copilot did for them, and on how many days,
  from Microsoft's daily Copilot report, a preview), and a chart of how many
  used it each day over Microsoft's last 90 days. Unused Copilot licences
  (not used in 30 days, never used, or on a blocked account; licences given
  in the last 14 days aren't counted yet) with what each costs a month at
  your prices, licences bought but not assigned, and the busiest people
  without Copilot, by Teams meetings, messages and emails sent, to give an
  unused licence or a trial to. A Copilot licence is told by its service
  plan, so the add-on, Copilot Business and suites that include Copilot (E7)
  all count; a suite's Copilot has no price of its own, so it isn't costed.
  From Microsoft's Copilot usage reports (`Reports.Read.All`); not offered
  in GCC High, DoD or 21Vianet.
  For Copilot Business it also shows what Microsoft's extra charges could come
  to. Between January and March 2027 Microsoft starts switching on
  pay-as-you-go charges by default when a partner buys a new subscription. The
  table has each licence, how many are paid for, when the newest was bought and
  the most they could add in a month at Microsoft's standard limit (4,000
  credits a person, in US dollars). It's a ceiling: Office Sentry can't see the
  real spending, whether charges are on or whether someone changed the limit,
  so it links to Cost Management in Microsoft's admin center. Trials, other
  Copilot licences, and education, nonprofit and government editions that say so
  in their part number aren't counted. Compare the report across clients, or
  open the change in *Microsoft's changes*, for every client to check. A bundle
  is recognised by its part number or its Business mailbox plan, because
  Microsoft's licence list doesn't have these yet.

#### Licences and usage

- *Licence waste*: paid licences nobody uses (unassigned, or on disabled or
  inactive accounts), by subscription and in money a month and a year at
  your prices; the disabled and inactive accounts holding them, most
  expensive first; and people holding a licence whose features another
  licence they have already includes. Free and trial licences are left out.
- *Licence right-sizing*: people who could move to a cheaper licence, with
  the saving at your prices: nothing used in 30 days (remove the licence,
  or convert to a shared mailbox when it still receives mail), Copilot
  unused, only email used (Exchange Online Plan 1, or Plan 2 for big,
  archived or held mailboxes), no desktop Office apps used (Business
  Standard to Basic, Office 365 E3 to E1, apps-only plans removed), and
  Exchange Online Plan 2 on small mailboxes. Also lists services people are
  licensed for but don't use. Disabled and inactive accounts stay in
  Licence waste so nothing is counted twice. When the tenant hides names in
  usage reports, people show as short codes, licences are read from
  Microsoft's product names, and the page explains how to show names.
- *Licences and subscriptions*: for renewals and fixing licence problems.
  Every product with licences purchased, in a grace period, suspended,
  assigned and available, and its monthly cost at your prices; every
  subscription behind them (`/directory/subscriptions`) with its status and
  the date it next renews, lapses or is deleted, with trials and
  subscriptions in their grace period, suspended or locked listed first and
  bucketed into 30, 60 and 90 days; who holds which licence, directly or by
  group (filter by licence); group licensing errors (not enough licences,
  conflicting or missing base licences, usage location) in plain words with
  what to do; licensed accounts without a usage location; licences assigned
  both directly and by a group; and the groups that hand licences out.
  *Cost by department* adds up what the licences people hold cost a month by
  the department on their account, with what nobody has on a line of its own,
  so it comes to the same as the monthly cost. It shows to whoever can also
  open *All users*, and emailed copies leave it out.
- *Licence changes*: every paid licence given to or taken from an account,
  from Office Sentry's own kept collections (to the day for the last month,
  to the month before that), whether it came directly or from a group, and
  who made the change and when where the directory audit log has been read
  (Admin activity). Licences bought and assigned at the end of each month
  for the last year, with the cost at your prices and a chart of assigned
  against bought; headline figures say how bought licences and the monthly
  cost moved since a month ago. Free licences are left out.
- *Licence features*: what the client's licences actually cover. Each
  feature Office Sentry reports on (Entra ID P1 and P2, Intune, Defender for
  Office 365 P1 and P2, Exchange Online, SharePoint) with whether it's
  covered, the licences that provide it, how many active accounts hold it,
  and the reports and checks that have nothing to show without it; every
  licence with the features inside it; and the reports and checks this
  client's licences leave out, so nobody hunts for data that can't exist.
  The client's report lists say so too: a report its licences leave out keeps
  its place with a small lock on the Reports page and in the
  report menu, and is under *Nothing to show* on the Reports tab; its description starts with what it needs (*Needs Entra ID P2*,
  say), and its page says the licence is missing, with a link here.
  Features come from the service plans inside the licences, the same reading
  the collectors go by (`officesentry/capabilities.py`; collectors declare
  what they need with `needs` and `more_with`, checks with `@rule(needs=...)`).
- *Microsoft 365 usage*: who used email, Teams, OneDrive, SharePoint and
  the Office apps in the last 30 days (share of licensed people per
  service, and a trend from Office Sentry's own history), when each person
  was last active in each service, Office apps by platform (Windows, Mac,
  mobile, web), Office installs per person, and email and Teams activity
  counts. From Microsoft's usage reports (`Reports.Read.All`).
- *What people do, in the detailed reports*: what each person uses Teams on,
  how many files they open, sync and share in OneDrive and SharePoint, who
  uses Viva Engage, and how many people use each service each day. Meetings
  and hours in them are only added up by department, office, company or
  country, with groups of under five people put together with others. Also
  who sold each subscription and which services are switched off inside
  somebody's licence. No extra permission.
- *Who Microsoft writes to, in the detailed reports*: the technical, security
  and privacy contacts Microsoft has for the client, which of them have left,
  and which were never filled in. No extra permission.
- *What was behind the alerts, in the detailed reports*: the files (by hash),
  links (by domain), addresses and apps Microsoft Defender calls harmful, what
  it did about each, and which are behind several alerts. Only for staff. No
  extra permission.
- *The extra detail*: some reports name what others only count. It's on for
  every client, and can be switched off for one on the client's Settings tab,
  or for several at once in *Settings → What's collected*. Besides what's
  behind the alerts: the apps on each company computer and work apps on phones, who last
  changed the files on each site and files named like passwords, the email
  block list and who is protected from impersonation, a year of changes in
  Intune, Windows 365 and the accounts Entra creates in other apps, and, from
  the audit log, changes in Exchange and SharePoint. Staff only and
  never emailed. Switching it off can delete what was kept. No extra
  permission.
- *Windows 365 Cloud PCs*: every Cloud PC with its user, plan, state, when
  it was last used and what its licence costs at your prices; and the ones
  nobody uses, with no sign-in for 30 days or an account that's blocked or
  gone. One Microsoft has no sign-in for is counted separately, never as
  unused. Its check names each unused one. Needs `CloudPC.Read.All`, added
  in 2.8; until a client approves it the report says it's waiting. Not
  offered in the US DoD cloud or in China.

#### Settings and service health

- *Tenant settings*: what users and guests can do without an admin
  (create tenants, register apps, join by verifying an email address,
  sign up for trials, guest directory access) against the recommended
  value, and the admin consent request workflow (reviewers, emails,
  expiry).
- *Domain names*, once you turn on [domain lookups](docs/domain-names.md): when each of the client's domain names runs out,
  who it's registered with, its name servers and the day those changed, from the public registries. A name the registry
  extended by itself is flagged, because its new date doesn't show that anybody paid. Where a registry gives no date, the
  report says so and never works one out.
- *Microsoft deadlines*: the changes Microsoft has given a date for, and which
  ones affect this client: text and voice codes, security questions, email sent
  with just a password (SMTP AUTH), Exchange Web Services, SharePoint and
  OneDrive plans sold on their own, OneDrives going back to a smaller limit,
  custom controls in Conditional Access, older versions of Entra Connect Sync, the old memberOf rule and Windows 11 versions.
  For each: the date, who and what is affected, what happens and what to do,
  with a link to Microsoft's page. A change that couldn't be checked is listed
  as that, with the reason, never as fine. The dates come with each version of
  Office Sentry; the report says when they were last checked.
  It also has the extra charges Microsoft switches on with new Copilot Business
  licences.
- *Service health*: whether each Microsoft 365 service is working for the client, Microsoft's open outages and advisories and those resolved in the last 30 days, and the message centre's upcoming changes, those with a date to act by first (flagged when due within 30 days), then major changes. Further down the page, *Message centre revisions*: changes to Microsoft 365 post titles, deadlines and other metadata over the last 90 days. Post bodies are not read.
  It also lists the collections that couldn't be compared, and why.

#### Azure

- *Azure on a page*, for clients with [Azure](docs/azure.md) switched on: each subscription and what's in it, what it has
  spent this month against its budget, Azure Advisor's ways to spend less, and the services Microsoft is retiring that
  something there still uses.
- *Azure security and access*, for clients with [Azure](docs/azure.md) switched on: who can change things in Azure and
  how they got that, access left behind by deleted accounts, what the network rules let anyone on the internet reach on
  each server's public address, and Defender for Cloud's score and recommendations.
- *Azure backup and updates*, for clients with [Azure](docs/azure.md) switched on: every server in Azure with whether
  Azure Backup is really backing it up, when it last worked, the security and other updates waiting on it and whether it
  needs a restart; everything else that's backed up; and each backup vault with whether deleted backups are kept.

#### Activity

- *Admin activity*: security-relevant changes from the Entra ID directory
  audit log over the last 12 months of the activity history (Microsoft keeps
  30 days, or 7 without Entra ID P1, so the history starts when Office Sentry
  first read the tenant): admin roles granted or removed (including PIM), Conditional
  Access policies added, changed or deleted, consents and app permissions,
  secrets and certificates added to apps, domain and federation changes,
  admin password resets, deleted users, security info changed by admins or
  removed by its owner, and security defaults turned on or off. Federation
  changes, new app credentials, powerful permissions approved for an app
  across the whole organisation (Office Sentry's own aside), role grants,
  Conditional Access policies deleted or switched off and security defaults
  turned off are listed first, then every change and who made them.
  Each row is one thing somebody did, though Microsoft logs one event for each
  permission or role. Those made by the same person, to the same thing, within a
  minute are one row, such as "Admin consent for everyone: 14 permissions,
  including Mail.ReadWrite", which opens to list them. The counts are of rows.
  A row is as serious as the worst event in it, and failed attempts and other
  IP addresses stay apart.
  An app that renewed its own certificate says so, and is still listed.
  An approval that covers one person says who. It's worth a second look when
  that person is an administrator, or when it reaches mail, files or accounts.
  *We expected this*, beside each change to review, records that somebody
  checked it and why, such as "Yearly renewal, ticket 4417". Anyone who can
  accept risks can use it. The change moves to *Expected changes*, with why
  and when, and is no longer counted as one to review. It stays
  under *All admin changes* and on What changed, and findings and alerts
  don't look at it. Its details say which of your staff confirmed it, and when
  the same person made the change, where that can be told. Taking it back is recorded too, and
  nothing said is ever edited. It's kept as long as the client's audit log.
  Each confirmation is for that change alone: the next one like it is there to
  review, and says when the last was confirmed. A client who can open the
  report sees why, and that your company confirmed it (the name under Branding),
  never which of your staff. So do reviews, emails, downloads and the API. All of this stays in Office
  Sentry: nothing changes in the client's Microsoft 365. The HIPAA evidence pack
  counts how many changes there were in the last 30 days, and how many were
  confirmed.
- *Files and mailbox access*, for clients who approve reading [the audit log](docs/audit-log-addon.md): who deleted, downloaded and shared files, who opened someone else's mailbox, and the inbox rules, forwarding and mailbox permissions set up, from the client's Microsoft 365 audit log.

### Checks

*Signing in with a device code is blocked* looks for a Conditional Access policy that stops it for everyone. Attackers
send people a code and ask them to type it on Microsoft's real page, which gets past MFA. It isn't checked for clients
without Entra ID P1, or on Security Defaults, because neither can block it. It doesn't count towards a grade.

There are 85 checks.

The checks come in 16 areas: Accounts, Admins, Apps, Azure, Data protection,
Devices, Email, Groups, Guests, Hybrid identity, Identity, Licences, Sharing,
Storage, Tenant settings and Threats. Each check has two names: how things should be ("No inactive
accounts"), used where it passed or couldn't run, and the problem ("Accounts nobody uses are still
switched on"), used wherever something was found. It also has a summary of what was found ("4 accounts inactive for 90+ days"),
a recommendation that says what to do and where, and, when it fails, a
severity taken from its worst finding. A check whose data hasn't been
collected, or which the client's licences can't support (Intune checks
without an Intune licence, risky users without Entra ID P2), shows as not
checked with the reason, rather than passing or failing. [The check
catalogue](docs/checks.md) lists every check with the data it reads, what it
needs and its recommendation.

A setting can look right while the thing it should stop still happens. Where Office
Sentry also has a record of what happened, the check compares the two over the last
30 days: old sign-in methods, MFA for everyone and for admins, managed devices, device
codes, SMTP AUTH, shared mailbox sign-in, app consent, app registration, group
creation, guest invitations and personal devices. When they disagree, the check fails,
says both facts and names who it was. It isn't a pass in the grade, your standard, the
monthly review or an evidence pack. Evidence packs, answers for insurers and auditor
links say how many, not who.

- A sign-in that was stopped doesn't count, nor does anything from before the setting
  was in place, or in the 24 hours after.
- Sign-ins as a guest at another organisation don't count, since that one's rules apply.
- When there's no record to compare with, a passing check ends *from the setting alone*
  and says why, for example because the sign-in log needs Entra ID P1.
- The finding closes 30 days after the last time it happened.

Six checks look at what the newer reports read: antivirus on Windows computers
(*Laptop protection*), software with a known attack and an update waiting,
software past its support date (*Software weaknesses*), data loss policies left
in test mode (*Data protection*), Azure servers without a good backup (*Azure
backup and updates*), and Azure servers with remote control or a database open
to the internet (*Azure security and access*).

- They go out of date. When what they need wasn't read in the last two days,
  they show as not checked, not as passed, and findings already open stay open.
  The same goes for a subscription or a list that couldn't be read in full.
- They count towards a client's grade only when what they find is critical or
  high, since they need licences, an approval or a role that not every client
  has. Data loss policies and Azure backup don't count.
- Updating Office Sentry sends no alerts or tickets about problems that were
  there before. Nor does approving Defender for Endpoint or switching on Azure
  for a client: what's found the first time is listed, and only what comes after
  is news.
- When Microsoft Defender is off on at least half of the computers that
  reported, and on more than one, that's one finding rather than one for each:
  another antivirus product is probably protecting them, and Intune doesn't say.
  Computers that already had a finding of their own keep it, and it stays one
  finding until Defender is off on fewer than a tenth of them.
- A client's own people see each check only when they were given its report
  (see [what clients see](docs/client-portal.md)).

### Reviews: checking monthly reports before they go

**Reviews**, under *Planning* in the menu (`month_end.py`, for roles that review month-end
reports) is where each client's monthly report is checked before it goes out.
A **report plan** (*Reviews → Report plans*, for people who manage
settings) is one monthly recipe (which reports, the day and hour in a
timezone, the subject and message with `{client}` and `{month}`) applied to
many clients at once. It gives each client an ordinary email schedule, so it
sends like any other. A plan either sends by itself or waits for approval, and
either emails the client's contacts or only publishes to the client portal.
The To send and Report plans pages show which clients have no monthly
report, or nobody to send it to, with a fix for each.

The **queue** (`/reporting/<yyyy-mm>`) lists every client on a plan for the
month as Draft, In review, Approved or Sent, with filters for your own, those
needing review and those ready to approve. Its first line says how many still
need a look, or why nothing is due and when the next one goes. Each row names who
it goes to and when the last one was sent. It flags new critical findings
since the last report, data more than 36 hours old, a data source not collected,
checks that couldn't run and nobody to email. A client's **review** is one short page: what's changed, what the
client will read, what they won't see, who gets it and when, and the button to approve it. *Evidence and wording* is a
press away, and has every check with what it found, *What happened*, the commentary, *What we recommend next* (kept from month to month, and what the report opens
with once you've picked something), notes on failing checks
(for the client or for staff only), who is reviewing it, what's in the report
(see Report designs below) and a preview of the client's copy. **Approving**
one client, or many ticked at once, renders the files once, keeps them in the
client's report history and emails those exact files (or only publishes them,
for a portal-only plan). It runs in the background, so approving 200 clients
returns at once and the page shows progress; a month is still sent once if
the worker restarts, and emails go out at Exchange Online's 30 messages a
minute per mailbox, waiting out Microsoft's "too many messages" answers.
Approving a month again re-issues it, with a reason, as the next version.
Clients never see the queue, the reviewers or staff-only notes, and nothing
written for the month reaches them until it's approved or sent.

<!-- since 2.32.0 -->
**A client sees the last review you approved.** When a plan waits for approval, the client's home page, their monthly
review and its downloads stay on the last approved review until you approve the next one, whatever has been read since. A
scheduled email that has the review in it waits as well, and *Delivery history* says so. Your team always sees the review
as it is now, with a line saying what the client sees. More in
[When a client sees a review](docs/client-portal.md#when-a-client-sees-a-review).
<!-- /since -->

**Going through them in order.** The queue says what's new or worse for each client since its last report, or that
nothing is. *Nothing new* filters to the clients that are ready with nothing new, and a button ticks them all, so they
can be approved together. A review opens with the same list, each check with why it's there: new, back again, more
severe, no longer an accepted risk, from a new or changed check, or left out of the last report and in this one. Key
figures that moved the wrong way are there too. Everything that's the same is folded into one line. *Next client* opens
the next review in the queue's order, within the filter and client group you're using.

What's new is compared with the last report that showed the client its findings: the monthly review, or a report on its
plan. A client with no earlier report to compare with never counts as having nothing new, and a first report is approved
on its own page.

**Nothing goes out that changed after you looked.** Findings are read through the day, and a colleague may be writing in
the same review. If the client's findings, the report plan, who it goes to or your team's part of the month changed
after you opened the page, approving sends nothing and says so. The same check runs again just before the files are
kept, for an approval that waited in the background.

Under the commentary, *What happened* has the month's changes in sentences for the client: how many people were given
admin rights or set up a second step at sign-in, how many findings were fixed, and where MFA stands. They give numbers,
never names or the names of settings, and leave out the checks and figures you've left out of the client's copy. *Add*
puts one in your commentary, for you to change and save. *Copy for an email* copies them all, for when a client asks what's
been going on.

**Deciding about what the client won't see.** A critical or high problem can be missing from the client's copy because
nobody picked its report for them, or because somebody left it out. The review lists each one first, and the month can't
be approved until somebody decides: **Put it in this review**, or **Leave it out** and say why. The reason is for your
team only, and it's chosen again each month, one problem at a time: last month's reason is there to read, with how many
months running the problem has been left out. If more of it turns up, or it gets more serious,
the review asks again. Putting in a problem whose report nobody picked takes the right to approve, and shows it in that
month's review and on their Findings page, for that month only. On the queue, *Needs your eyes* counts these problems, and the client can't be ticked to approve with
others until they're decided.

**Asking an engineer.** Not sure whether something is safe to leave out? Ask a colleague from the review. You can pick
anybody who can open that client's review. The question waits on their *My work*, and the answer comes back to the
review. An open question warns whoever approves, but doesn't stop them. Clients never see either (migration 0136).

**Stopping what a client is sent.** *Planning → To send* lists everything that goes out, for every client and your team.
*Stop* holds a client's reports or alerts until somebody presses *Start*, even if its report plan is saved again
meanwhile. While a client is stopped its review can't be approved, because nothing would go.

**The client is told that something was left out.** If their copy leaves out a problem you found, whatever its severity,
it says so beside the verdict: *This copy doesn't list everything we found. Ask us, and we'll go through the rest with you.* It never says what. The
review and its PDFs, the email, the spreadsheet, custom reports, their home page and their Findings page all say it. If
what's left out is more serious than anything in the copy, the verdict is never *In good shape*. Leaving a problem out
doesn't improve their grade either. A plan that sends by itself asks nobody, but the client's copy still says it. Months
approved before this update stay as they were.

**Reading the review without tripping over it.**

- Where a check found an account that looks like an emergency, directory sync or service account, *Read this first* says so
  before *What to do*, and before what the client is asked. The account stays in the count.
- *Serious problems* says who has each check, from *What we recommend next*: you, or the client when it's waiting on them, and the
  target month if you gave one. For the rest it says *Owner to confirm*. It never makes up a name or a date.
- One line says how many things the checks that need attention found, and what that number leaves out.
- The chart of findings found and fixed goes by calendar month, and the list under it by the review's dates. The review says
  so. In the client's copy the chart leaves out the same checks as the rest of it.
- If something was fixed but its check isn't in the client's copy, your review page says how many fixes that is and which
  checks, so you can see why *What changed* and the Timeline count more. The client isn't told.
- Licence waste is split into unassigned licences, which can go when the subscription renews, and those on disabled or
  inactive accounts, which somebody should look at first. The parts add up to the total.

When nobody can say whether a month's email arrived (the server stopped, or the
mail server didn't answer, just as it was handed over), the month stays Approved
and says *Not confirmed*. Its review has two buttons: **It arrived**, which marks
it Sent, and **Send again**, which emails the same files. Approving many at once
leaves it for you to look at.

On the review screen each failing check opens its evidence and keeps your team's
discussion apart from your commentary for the client. Every note says *Staff
only* or *Visible to client* beside it, and so does the finding's own page.

**Where it's got to** on the review screen, and *Review for this client* on the client's overview, follow the month
from preparing to approving to sending, with who and when. An email that's queued never reads as sent. Both say who
the report goes to, when the next one goes (in the plan's timezone) and what became of the last one.

### Custom reports: your own client reports

**Reports → Custom reports** builds a client report from blocks, the way a website builder builds a
page. Drag a block in from the list (a status verdict, key figures, checks by severity, the Secure Score
trend, recommended next steps, failing checks, what changed, licences, a table from any detail report,
the insurance questionnaire answers, this month's commentary, headings, your own text, a contact card, a
page break), set it up in its panel (which severities, how many rows, the heading), put two blocks side
by side, and watch the preview on a real client update as you go. The preview is drawn at the printed
page's width, so it lays out as the PDF does; click a block in it to change that block, and Undo (Ctrl+Z)
takes back any change. Moving or removing a block also says so where it happened, with *Undo* beside it, and an open
block's *Position* moves it straight to a place in a long report without dragging. The cover is a page of its own, or a band on page one for a short report. Start
from an executive summary, a full security review, a licensing review, a quarterly review (three months
of Secure Score and findings, what was fixed, the projects on the table and where each stands, licence
spend, and what's coming up in the next 90 days) or a blank page.

On a tablet or a half-width window the layout and the preview take turns, with a bar at the foot of the window
to switch between them. A phone opens on the layout: press **+** between two blocks, or *Add block* at the end,
to pick a block for that place from a searchable list.

**Hide any figure.** Point at a figure in the preview and press *Hide*: the change under a number, its bar, a column of
a table, a whole tile, a row count. Or tick what to show under the block's **Show or hide**, which is how it's done on a
phone. Undo brings it back. Hiding only leaves something out: the figures that stay are the same as everywhere else.

**Pick what a table shows.** A table from a detail report takes the tables you tick, all its rows or only the flagged
ones, sorted by any column, with or without its chart and headline figures. With only the flagged rows, the count says so
("3 of 12"). *Figures from any report* puts headline numbers from different reports side by side. **Page** turns the
whole report landscape for wide tables. Your own text can have lists (start a line with `- `) and bold (`**like this**`).

**Folders, versions and Removed.** Sort reports into folders from the *…* beside each one. **Versions** keeps how a
report was: half an hour of one person's changes is one version, the last 40 are kept, and one you name (such as "Sent in
June") stays until the report is deleted. Look at any of them on a client and go back to it; the one you leave is kept
too. A report you remove waits in **Removed** for 30 days, where *Put back* restores it with its versions; tick it again in any plan that sent it. If two people
edit the same report, the second is told before anything is replaced.

The *Compared with other clients* block sets the client beside the usual range of your other clients, without
naming any of them. It's in none of the starting designs, so a client only gets it when you add it.

A custom report belongs to the MSP and works for every client: a block with nothing to show for a client
(no accepted risks, no commentary yet) is left out of that client's report. Each client's **Reports →
Custom reports** lists every one as a page and a PDF; the client's Reports tab, the menu that opens from
a report's name and the Reports page list them too (two with the same name each say when they were made), and a report plan or a client's email schedule
can send one (as a PDF) alongside or instead of the monthly review: *Send on a schedule* beside a custom
report on a client's Custom reports page starts a schedule with it ticked, and that page says which of the
client's emails already send each one. Text blocks and the cover's title
and subtitle take `{client}`, `{month}`, `{quarter}`, `{msp}` and `{date}`, and a custom report holds up to 60 blocks.
Anyone who can *Design custom reports* makes and edits them; removing
one also needs *Settings*, since it comes out of any plan or schedule that sent it.

The **Client documentation** starting point documents how a client's Microsoft 365 is set up rather than how
it's doing: a **Documentation section** block per topic (domains and DNS, admins, Conditional Access, sign-in
methods and passwords, tenant settings, trusted organisations and locations, mail rules and protection, shared
mailboxes, distribution lists, licences, what the licences cover, apps, Intune policies, devices, Teams and
groups, SharePoint sites). Each shows the tables of the detail report that describe the setup, without its
"needs attention" lists, severity flags or "what to check" columns, up to 50 rows a table; there's no verdict on
the cover, and a long contents list goes in two columns. Sent monthly by a plan or an email schedule, every copy
is kept in the client's Report history, so the newest is always current.

Setup notes written for your team (a detail report saying Microsoft is hiding people's names, and how to
sign in as a Global Admin to show them) stay out of the client's copy unless the report's **Include setup
notes in the client's copy** is ticked; the portal and the previews show them, marked "Only your team sees
this". On a client's review screen, **What's in the report** leaves any block of a custom report, any part of
the monthly review or any key figure out of one client's copy for that month, and **Leave out** does the
same for one check or recommendation. The custom report and other clients stay as they are, the preview beside
it shows the client's copy, and the sent PDFs, spreadsheet, email and portal copy never have what was left
out.

A check you leave out is also left out of that client's Findings and What changed pages, its lists of people,
mailboxes, groups and sites and the page for each one, and their downloads, for the month. Your team's pages still
list it. The same facts can still show in a page's *Needs attention* list, in detail reports and in evidence packs, which
follow the data.

Under a check that found an administrator MFA doesn't cover, an account that looks like the client's emergency account can be
confirmed as that, and the client is no longer asked to decide about it ([Client portal](docs/client-portal.md)).

Leaving a check out doesn't change *Questionnaire answers* in a custom report: those rest on every check, or they wouldn't be true.

### Exchange data

Mailbox forwarding, permissions and mail settings come from the Exchange
Online admin API (the same one the ExchangeOnlineManagement module uses),
limited in code to a fixed list of `Get-` cmdlets. It needs the app's
`Exchange.ManageAsApp` permission and, in each client tenant, the **Global
Reader** role assigned to the app (Entra admin center → Roles and admins →
Global Reader → Add assignments). Inbox rules are read through Graph, so they
work without it.

## Documentation

- [What Office Sentry reads](docs/what-office-sentry-reads.md): for clients
  asked to approve access. Every permission, what is and isn't read, where the
  data is kept and how to remove access.
- [Onboarding a client](docs/onboarding-a-client.md): for technicians. Adding
  a client, consent, Global Reader, the first collection, connection health,
  the errors on the Data collection page, new permissions to approve, pausing,
  archiving and offboarding.
- [Staff sign-in with Microsoft](docs/staff-sign-in.md): setting up the
  sign-in app, assigning roles in Entra, linking accounts, and turning
  passwords off and back on.
- [Client sign-in with Microsoft](docs/client-sign-in.md): letting your
  clients' people sign in with their own work account, adding them, and their
  administrator's approval.
- [Deploy guides](docs/deploy/README.md): Portainer and other container
  managers, Unraid, Synology and TrueNAS, Kubernetes, Azure, AWS, other clouds
  and Cloudflare.
- [Keep it off the internet](docs/deploy/private.md): three ways to let only your team open the portal, and what stops working.
- [Check catalogue](docs/checks.md): every check, data source, detail report
  and permission, generated from the code by `scripts/gen_check_catalogue.py`.
- [Troubleshooting](docs/troubleshooting.md): the common setup errors
  (`AADSTS50011`, `create-app`, Global Reader, the worker not running) and
  their fixes.
- [Getting help](docs/getting-help.md): where to look first, the support
  package (one zip of versions, settings, health, failures and logs with
  secrets and client names taken out) and how to report a problem.
- [Known problems](docs/known-problems.md): what's known to be wrong in each version, and the update that fixes it.
- [Securing the portal](docs/securing-the-portal.md): what the portal does
  by itself, what the person running it has to do, and reverse proxy setups
  for Caddy, nginx, Traefik and a CDN.
- [If someone gets in](docs/if-someone-gets-in.md): security alerts about Office Sentry itself, lockdown and the way back in, and the steps for a compromised account, client or server.
- [The audit log](docs/audit-log-addon.md): what keeps who deleted, downloaded or shared files and who opened someone else's mailbox, for the clients who approve it.
- [The Defender app](docs/defender-app.md): a second app that reads the software on devices and its known weaknesses, for the clients that have Defender for Endpoint.
- [Azure](docs/azure.md): three reports on a client's subscriptions, for the clients you switch it on for. New, and not yet tried on a real Azure.
- [Domain names and renewals](docs/domain-names.md): when each client's domain names run out, from the public registries. Off until you turn it on.
- [How often clients are read](docs/how-often-clients-are-read.md): what's read through the day and what waits for the night, and how to change it.
- [Our own standard](docs/our-standard.md): choose the checks you promise at each service level, and see which clients are below them.
- [Our own checks](docs/own-checks.md): turn a filtered report into a check of your own, for the clients you choose.
- [Autotask PSA](docs/autotask.md): a ticket in your Autotask, in the client's company, for the alerts you choose.
- [ConnectWise PSA](docs/connectwise.md) and [HaloPSA](docs/halopsa.md): the same in those.
- [Hudu and IT Glue](docs/hudu-and-it-glue.md): a record of each client's Microsoft 365 in your documentation tool. New, and not yet tried on a real account.
- [Read-only API](docs/api.md): staff tokens that read collected reports, with the owner's current role and client grants.
- [AI assistants](docs/mcp.md): connect Claude, Copilot or another assistant to the read-only MCP server.
- [Renewals to prepare](docs/renewals.md): how many licences to renew, what that costs, and a page for the client to approve.
- [Year plan](docs/year-plan.md): what each client needs to spend, by quarter, and a page for their yearly review.
- [Client portal](docs/client-portal.md): which pages, reports and evidence schemes a client's people see, and how they reply to recommendations.
- [Standard answers](docs/standard-answers.md): write what forms ask about your own service once, and choose the clients it's true for.
- [Auditor links](docs/auditor-links.md): share one evidence pack with someone who has no account.
- [Report PDFs, covers and wording](docs/report-covers.md): Summary and Detailed PDFs, the letter, legal wording and company details.
- [Defaults and overrides](docs/client-overrides.md): giving one client its own value for a setting that applies to all clients.

## Sign-in security

- **Access is denied by default.** A person has a role (a set of capabilities:
  which report areas open for them, downloads, refreshing data, accepting
  risks, emailed reports, month-end review and approval, projects, custom
  reports, managing clients, users or settings) and a scope (every client, or
  the clients and groups granted to them). There are seven built-in roles
  (Administrator, Team leader, Second line, First line, Account manager,
  Auditor, Client viewer). *Settings → Roles* changes what a built-in
  role holds (not Administrator) or puts it back to its default, and adds custom roles,
  from scratch or as a copy, with a preview of the menu and client tabs they
  open; changing a role signs out everyone holding it. On a person's page,
  **Customise** gives or takes away single capabilities for them, everywhere
  or on one client, and taking away always wins. Users and roles can be
  handed to someone who isn't an Administrator: they give out only what they
  hold, only on clients they see, and can't change their own access or anyone
  who holds more. Every page and download checks on the server; hidden
  clients return 404 and a capability taken away on one client answers 403
  there. There is always at least one Administrator.
  Pages only link to what the person can open, and only show buttons they can
  use (`access.can_open`): a name or report they can't open shows as text.
- **Sign in with Microsoft** (optional, off until an admin sets it up): staff sign
  in with their own Microsoft Entra ID account through OpenID Connect, under the
  MSP's own Conditional Access and MFA. *Settings → Microsoft sign-in* creates a
  small single-tenant app in the MSP's tenant with the same device-code wizard
  as the app connection (`sso.py`, `app_setup.py`); the read-only client app and
  its permissions are untouched. The app has an app role for each built-in role
  (Admin, TeamLeader, Analyst for Second line, FirstLine, AccountManager,
  Auditor), and a custom role can be given an app role value of its own; they're
  assigned to people or groups in Entra and read from the ID token at every
  sign-in ([docs/staff-sign-in.md](docs/staff-sign-in.md)). Which clients
  someone sees is still granted here, so tenant isolation doesn't change.
  Existing accounts link from the My account page or by a matching username; new
  staff get an account at their first sign-in. Passwords
  stay as the break-glass route until an admin signed in with Microsoft turns
  them off (`python -m officesentry staff-sign-in --passwords on` turns them
  back on from the server). An admin with no password confirms a change
  an intruder would want on the *Confirm it's you* page, by
  signing in to Microsoft again (`prompt=login`), which counts for ten minutes.
  [docs/staff-sign-in.md](docs/staff-sign-in.md) has the steps.
- **Client sign-in with Microsoft** (optional, off until an admin turns it on):
  a client's people sign in with their own work account, from their own
  company's tenant. The same sign-in app is made multi-tenant and the button
  goes to `organizations`; the ID token's issuer must be its own `tid`, and
  the `tid` decides the path: the MSP's tenant is staff, any other tenant can
  only reach a client account (never created, never staff) matched on that
  `tid` and the person's `oid`, which staff took from the client's collected
  directory when they added them, granted a client whose Directory ID is that
  `tid`, in the sign-in app's cloud and not archived. App roles in a client's
  token are ignored, and such an account only ever sees clients in its own
  organisation. The client's
  administrator can approve the sign-in scopes for their organisation from a
  link on the client's *Settings → Client sign-in* page, which is also where
  staff add the client's people and copy the message to send them
  ([docs/client-sign-in.md](docs/client-sign-in.md)).
- **Two-step sign-in** (a 6-digit code from an authenticator app) is required
  for everyone on new installs, client accounts included; accounts that sign
  in with Microsoft and have no password rely on their organisation's MFA
  instead. Installs set up
  before October 2026 keep requiring it for staff only, so
  nobody is surprised after an upgrade; *Settings → Users* shows the policy
  and recommends extending it to clients. Set it with
  `OFFICESENTRY_REQUIRE_MFA` (`all`, `staff` or `off`). Adding an
  authenticator from the account page asks for the password, and a password
  an admin set (new user or reset) has to be replaced at the next sign-in,
  before two-step setup (or right after the code, for accounts that have it). Each user gets ten
  one-time recovery codes. An admin can reset someone's two-step sign-in from
  their user page if they lose their phone. The *Confirm it's you* page asks for
  the admin's own password and code first, as for every change an intruder
  would want.
- **Sign-in limits by address, not account lockout:** wrong passwords slow
  down the address they come from (5 per username or 20 in all per 15
  minutes), and a spread-out attack on one account slows new addresses only,
  so nobody can lock a person out from elsewhere. Five wrong two-step codes
  (which need the password) lock that step for 15 minutes. Admins can clear
  both from the user page. Five wrong passwords where a signed-in browser is
  asked for it again sign that browser out, without locking the account.
  Details in [DEPLOY.md](DEPLOY.md#sign-in-protection).
- **Sessions are stored on the server.** Signing out ends the session, so a
  copied cookie stops working. People can see where they're signed in and
  sign out other browsers on their **My account** page. Sessions end after 2 hours
  without activity or 8 hours in total, and when a password, role, access or
  two-step setting changes.
- **Activity log:** Administrators and Team leaders see sign-ins and every
  change, with the address, under *Settings → Activity log* (filters, paging,
  CSV). Failed sign-ins are kept for 90 days, the rest for good unless
  *Settings → Data retention* sets a period (never under a year). A custom
  role given the activity log that only sees some clients reads only the
  entries about those clients.
- **Confirm it's you:** the changes an intruder would want (accounts, roles,
  where emails and alerts go, API tokens, sign-in settings, app connections,
  retention, updates) ask for the password and code again, or for Microsoft
  sign-in, once every ten minutes per browser (`web/confirm.confirm_first`).
  Confirming gives the browser a new cookie (`sessions.renew`), so a copy taken
  earlier stops working.
  `tests/test_confirm_first.py` lists every form that doesn't ask, and why.
- **Signs of a break-in** are emailed to every Administrator and posted to the
  alert webhook (`portal_alerts.py`), and *Settings → Something's wrong* can
  shut out an account, cut off a client or lock Office Sentry down
  (`account_review.py`, `lifecycle.cut_off`, `gate.py`). A lockdown lives in a
  file in the data folder, not the database, and
  `python -m officesentry lockdown --off` lifts it from the server
  ([docs/if-someone-gets-in.md](docs/if-someone-gets-in.md)).
- **Restoring from the portal:** the portal only writes a request
  (`restore.json` in the data folder); the worker checks the copy's signature,
  makes the changes in `carry_over.py` to a copy to one side and swaps it in
  (`restoring.py`). What's been closed since the copy stays closed, and the
  activity log is always today's. The portal never reads a backup file, and
  none can be downloaded or uploaded.
- **Watching its own app.** The `own_app` collector reads, in each client, what
  can sign in as Office Sentry's app and which sign-ins there were;
  `own_app.py` decides what isn't ours. The worker notes the ID of each token
  it gets (`token_ids.py`, the ID only), and Microsoft puts the same ID in the
  sign-in log, so our own sign-ins and address are known without asking anyone.
- **Download limits.** `web/download_limits.py` counts every file a signed-in
  person downloads before it's made, asks them to confirm past 25 clients in an
  hour and stops them past 300 files. `tests/test_download_limits.py` opens
  every route, so a new download is counted, or named there with a reason.
- **Replace every key.** `key_checklist.py` lists everything secret and how to
  tell the old one is gone. `tests/test_key_checklist.py` fails when a new
  encrypted column, token or key file has no step.
- **Cookies** are `Secure`, `HttpOnly`, `SameSite=Lax` and use the `__Host-`
  prefix. Behind a reverse proxy, set `OFFICESENTRY_TRUSTED_PROXIES=1` so the
  real client IP and scheme are used.
- **Keys:** the session key and the encryption key are separate and kept in
  `secrets.json` (mode 0600, tightened if it was looser) unless set as
  environment variables. In Docker it lives in a volume of its own, apart
  from the data and its backups. `python -m officesentry rotate-keys --new`
  replaces both and re-encrypts every stored secret.
- **Client certificates:** the private keys that sign in to your clients are encrypted to a key only the
  background worker has, in a volume the portal isn't given, so breaking into the portal doesn't give them
  away.
- **Backups:** nightly checked copies, encrypted off-site copies with restic
  to any S3-compatible storage, and a weekly drill that restores the newest
  one and checks it opens (`DEPLOY.md`, "Off-site backups").

## Quick start (Docker)

To try it from a copy of this repository, in `v2/`:

```bash
cp .env.example .env          # set OFFICESENTRY_DOMAIN and OFFICESENTRY_TIMEZONE, at the top
docker compose up -d
```

That runs the published release image. To run this folder's code instead,
add `docker-compose.build.yml` (`-f docker-compose.yml -f
docker-compose.build.yml up -d --build`). For a real install, start from the
release's own files as in [DEPLOY.md, "First start"](DEPLOY.md#first-start),
which also creates the first admin and the app connection. The rest of
[DEPLOY.md](DEPLOY.md) covers HTTPS, schedule and retention settings, backups
and updating, by hand or with the optional Update button (*Settings →
Updates*, `updates.py`, and the `updater` container, `updater.py`).

Until the first collection, the home page shows a **Get started** checklist
(`first_run.py`): the app connection, the first client, its consent and its
first collection, each read from what Office Sentry has stored, so it ticks
itself off as you go. *Settings → App connection → Sign in to Microsoft*
creates the app: Office Sentry generates the certificate, registers the
multi-tenant read-only app in your tenant and saves the connection. The
sign-in's token is used once, in memory, and never stored; the device code is
kept encrypted only while the page waits (`app_setup.py`). `create-app` does
the same from the command line, and both reuse a certificate generated
earlier rather than making a second connection. Where Conditional Access
blocks device sign-in, *Other ways to create the app* on the same page walks
through creating it by hand ([Troubleshooting](docs/troubleshooting.md#creating-the-app-fails)).
Then [Onboarding a client](docs/onboarding-a-client.md) adds the first client
and follows it through consent, Global Reader and its first collection.

### The setup guide

Creating the first admin account opens a walkthrough of those steps on that person's screen (`setup_guide.py`,
`web/setup_guide.py`): a pop-up on the home page, and a small one on each page where a step is done, which rings the
button to press. It asks how Office Sentry will be used:

- **For our own company**: one Microsoft 365. The tenant they signed in to is already filled in.
- **For clients we look after**, reached *through Microsoft partner access* (GDAP), which picks them from Partner Center,
  or *each client on its own*, by name and domain.

It signs in to nothing and approves nothing itself: its buttons open the pages that do. *Finish later* or Escape puts
it away, and *Walk me through it* on the Get started card or *Settings → Setup guide* opens it again. Someone else's
screen never shows it, and an install that was already in use never opens it by itself. Without JavaScript, the Get
started card has the same steps.

### For one company

With *For our own company* chosen and one tenant, the menu says *Your company* and opens straight on it, and leaves out
To propose. Settings leaves out onboarding, client groups, standards, the client portal, seats to
bill and the Autotask and ConnectWise connections, unless something is set there: a client sign-in, a group, a standard
or a saved connection keeps its page listed. Their pages still work from a saved link. Nothing is deleted, no
permission changes and nobody approves anything again: *Settings → Setup guide → For clients we look after* brings
everything back, and so does adding a second tenant.

Pages, PDFs and the team's emails then say *your company* where they'd say *client*, and the client portal is called the
*report portal*. A PDF or shared page says *the company*, as someone outside may read it. Only text written in Office
Sentry's own code changes: names from Microsoft 365, anything your team typed, and evidence already shared stay as they
are. Spreadsheets and other downloads, some notes on reports, the API and these docs still say *client*. The words are in
`officesentry/company_words.json`, each sentence beside its version for a company: reword one in the code and the tests
ask for it to be changed there too.

## Managing clients

- **Settings** in the menu opens on what needs somebody, such as a certificate about to expire or a backup that didn't
  run. Under that is every subject with how it's set now ("On, to Teams"). The box above finds a setting by what it does,
  including things inside a page: *change logo*, *stop emails*, *keep history longer*. The areas are *Clients* (Clients and
  onboarding, Client groups, Standards and checks, Client portal, Reading Microsoft 365), *Reports and email* (Branding
  and reports, Prices and seats, Standard answers, Email delivery, Alerts, Ticketing, Hudu and IT Glue), *Team* (Users and
  sign-in, API and AI assistants, Activity log), *System* (Setup guide, System status, Backups, Data retention, Updates
  and support, Something's wrong) and *You* (My account, Appearance, Home page). A subject with several pages has them in
  a row along the top: *Reading Microsoft 365* has App connection, Data collection, What's collected and Domain lookups.
  *Ticketing* opens on the system you use. Each page says who a change there reaches and how it's set now, then the
  choices, with what's rarely needed folded away. Once you've changed something, *Save* and *Undo changes* stay in view,
  and the browser asks before you leave with changes not saved. These docs name the page, as in *Settings → Email
  delivery*; the box finds it by that name too.
- **Switch client**, beside a client's name (staff who see more than one client): opens the page you're on for another client you see, within the client group you picked, with a box to find one by name. From an account, mailbox, group or site it opens that client's list, and a report the other client doesn't have, or that you can't open there, opens its Reports tab.
- **Recent clients**: *Switch client* lists the clients you opened last first, under *Recent*: the client
  you're on, then up to five more. They're kept in the browser for your account, so another computer starts
  its own list.
- **Client settings** (*Settings → Client settings*, or *Connection health* on
  the Clients page) lists every client with its status (*Onboarding*,
  *Healthy*, *Needs attention*, *Paused*, *Archived*), consent, missing
  permissions, Global Reader, last good collection and failing data sources,
  worst first.
  *Something left to set up* shows only the clients that were missed: a step
  left in Microsoft 365, or in the tools you've switched on (ticket company,
  documentation record, agreed seats).
- **Your own tools** (a new client's checklist, and its *Manage* page) lists
  what each client still needs in those tools, with a link to do it. Mark one
  *Not needed* for a client that doesn't have it. Staff who can't open a
  tool's page see what's left without company names, and agreed seats only
  show to people who can open them. Offboarding lists the same tools, so
  nothing carries on after a client leaves
  ([Your own tools](docs/onboarding-a-client.md#your-own-tools)).
- **Onboarding many clients** (*Settings → Onboarding*, for
  people who can manage clients): **Import from CSV** adds clients from a
  spreadsheet (name, tenant ID or domain, and optionally groups, a contact and
  the cloud), showing every row and what's wrong with any of them before
  anything is added; clients already there are skipped. The tracker then
  follows each client through consent (Not sent, Sent, Approved, Consented,
  Global Reader missing, Connected), with its consent link, an email to send,
  a consent pack PDF and a CSV of every link for a mail merge
  ([Onboarding a client](docs/onboarding-a-client.md#onboarding-many-clients)).
- **One page for whoever decides at the client** (*Send to client*): what they're approving, in plain words, to read on a phone in two minutes. It opens without an account, and the consent pack PDF starts with it. The technical list is behind it for their IT person.
- **Add from Partner Center** (*Onboarding*): for Microsoft partners with GDAP, one sign-in in your own tenant
  lists every GDAP customer with whether your roles let you approve Office Sentry for it; tick the ones to add.
  Read-only, in your own tenant only, and nothing is kept but the list, for a day
  ([Adding clients from Partner Center](docs/onboarding-a-client.md#adding-clients-from-partner-center-gdap)).
- **Approve them myself** (*Onboarding*): approve Office Sentry for the clients you can, as their Global
  Administrator or through GDAP, one after another: each comes straight back from Microsoft's page and the next
  one opens, with a link to each client's Entra admin centre for Global Reader
  ([Approving several clients yourself](docs/onboarding-a-client.md#approving-several-clients-yourself)).
- A client's **Settings → Manage** page (staff, not client accounts) shows its connection health:
  consent, sign-in, which of the app's permissions the tenant actually granted,
  whether the app holds Global Reader (or more than it needs), licences, last
  collection and failing data sources, each with the fix. It's read by the
  `connection` collector with every collection (GET only, from permissions the
  app already has); *Check connection now* queues it straight away.
- People who can manage clients can rename a client, change its tenant ID
  (until data has been collected) or app connection, keep notes, **pause** it
  (no collection, emailed reports or alert emails; data stays) and **archive**
  it (also hidden from lists, dashboards, rollups, digests and its client
  users; restorable).
- **Client groups** (*Settings → Client groups*) sort clients by tier, region,
  service level or anything else; a client can be in several. Pick a group at
  the top of the Clients page, What changed, Reviews or
  Client settings to see only those clients, with downloads to match, and give
  a digest one group instead of every client. Groups never show anyone more:
  the only way a group grants access is someone who manages users ticking it
  on a person's user page, which then covers every client in it, including
  ones added later. Client accounts are never given clients through a group.
- **What's new** (*Settings → Onboarding*): when a release
  adds permissions, the tracker lists the clients still to approve them, and
  each client's *What's new* page has the email to send, the approval link and
  a PDF saying what each new permission reads and adds. *Settings → App
  connection → Update the app* (or `python -m officesentry update-app`) adds
  them to your app registration first. Until a client approves, it stays
  *Healthy* and the reports that need them say they're waiting.
- **Offboard** walks through a final export, the client's side (remove Global
  Reader, delete the enterprise app) and what will be deleted, then deletes the
  client and everything stored for it after you type its name, optionally with
  client accounts that had no other client. `python -m officesentry
  delete-tenant <id>` does the same from the server.
  The client's side also names the client sign-in app and the audit log's app, deleted the same way, when the client may have approved them.

## National clouds (GCC High, DoD, China)

Each client has a **Microsoft cloud**, chosen when it's added (or later under
**Settings → Manage**):

| Cloud | Sign-in | Microsoft Graph | Exchange admin API |
|---|---|---|---|
| Commercial (includes GCC) | login.microsoftonline.com | graph.microsoft.com | outlook.office365.com |
| US Government GCC High | login.microsoftonline.us | graph.microsoft.us | outlook.office365.us |
| US Government DoD | login.microsoftonline.us | dod-graph.microsoft.us | webmail.apps.mil |
| China (operated by 21Vianet) | login.chinacloudapi.cn | microsoftgraph.chinacloudapi.cn | partner.outlook.cn |

GCC (moderate) tenants use the commercial endpoints, so leave them on
Commercial.

**Each national cloud needs its own app registration.** GCC High, DoD and
China are separate Entra IDs: an app registered in commercial Entra can't sign
in to them, and the other way round. For clients in one of those clouds:

1. **App connection → Create an app for another Microsoft cloud**, choose
   that cloud and **Sign in to Microsoft** with an account in your tenant *in
   that cloud*. Office Sentry creates that cloud's app and connection, with
   its own certificate. (`docker compose run --rm worker python -m
   officesentry create-app --cloud gcc_high`, or `dod`, `china`, does the
   same from the command line.)
2. Or register the app by hand in that cloud's own admin centre
   (entra.microsoft.us for GCC High and DoD, the 21Vianet Azure portal for
   China), exactly as for the commercial app, after generating a certificate
   for that cloud under *Other ways to create the app*, and save its client ID.
3. Add the client with the same cloud and that app connection. Its consent
   link opens on that cloud's sign-in page, and collection signs in to that
   cloud's Graph and Exchange.

A client in a cloud with no app connection for it is added anyway; its page
says to set up an app for that cloud, and collection doesn't start until there
is one. An app connection can only be chosen for clients in its own cloud.

Microsoft doesn't offer everything in every cloud. Where it doesn't (Secure
Score and Identity Protection's risky users in China; the Microsoft 365 Apps
and Copilot usage reports in GCC High, DoD and China), the collection is
marked *partial* with the reason, and the report or check shows it as
unavailable instead of failing. The list is `missing` in `officesentry/clouds.py`.

In China the *Risk detections* on the *Risky users* report have nothing to read
either, for the same reason.

Report emails are sent from your own mailbox through the commercial cloud,
whatever cloud the clients are in.

## Development

Developing Office Sentry: [DEVELOPING.md](../DEVELOPING.md).
