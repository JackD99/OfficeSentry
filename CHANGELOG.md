# Changelog

What changed in each Office Sentry release, written for the people who run it. Read the
**Action required**, **New Microsoft permissions** and **Database upgrade** parts before updating.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) (Added, Changed, Fixed,
Security, with the newest release first and a compare link per version) plus those three sections, and
versions follow [semantic versioning](https://semver.org). How to update: [v2/DEPLOY.md,
"Updating"](v2/DEPLOY.md#updating). How releases are made: [CONTRIBUTING.md,
"Releases"](CONTRIBUTING.md#releases).

## [2.32.1] - 2026-12-30

**Evidence packs and forms no longer say Pass about something nobody checked.** The cyber insurance form could say that computers are
managed and encrypted when nothing had looked at whether they were. Every release from 2.10.0 (24 December) to 2.32.0 can do this, so
update before you send another form.

### Action required

**Check the forms you've already sent**, for the clients in this table. Open the client's evidence pack after the update, and compare its
answers with the copy you sent.

| Client | Answers to check |
|---|---|
| Only personal computers in Intune | Cyber insurance: *Managed, encrypted and on supported systems*. HIPAA: *Encryption and decryption*. NIST: *Data security* |
| Computers in Intune, but no compliance policy asks anything of them | The answers about managed devices, in the cyber insurance, supplier, CIS, HIPAA, ISO 27001, NIST and UK GDPR packs |
| Data that was only partly read, or was over 8 days old, on the day you sent the form | Every *Pass* in it |

### New Microsoft permissions

None.

### Database upgrade

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.32.0's.

### Changed

- **Some answers that said *Pass* now say *Partly* or *Not collected*.** A pass needs data that was read in full and in the last 8 days. When some of it wasn't read, or it's older, a certification says *Not collected* and other schemes say *Partly*, with the reason. The suggested answers follow the same 8 days. That alone doesn't mean anything got worse at the client: a comparison with an earlier day is judged the same way.
- **Seats to bill can go down.** It no longer counts a server that Microsoft only calls "Windows", such as Windows Server 2022 or 2025, as a computer. *Devices* names it as the server it is.
- *People to look at first* tells service and emergency accounts apart. Each row says what suits that account, as *MFA coverage* already does.
- Office Sentry now holds the [OpenSSF Best Practices Silver badge](https://www.bestpractices.dev/en/projects/18997/silver) and Baseline Level 2. The website says so on the front page and the security page.

### Fixed

- **The cyber insurance form no longer says Pass when nobody checked that computers are encrypted.** With no company computers in Intune, "Managed, encrypted and on supported systems" said Pass because the rest was fine. It now says *Partly*, and what wasn't checked. The other schemes that ask about encryption or compliance are fixed too.
- The suggested answers on legacy sign-in, mail forwarding, guests, admin access and encryption are *Not known* when a check behind them couldn't run. They could say Yes.
- A review of guests or admin roles that couldn't be read is named as not checked, for clients with the licence for it. It was left out without a word.
- A computer Microsoft gives no encryption state for isn't counted as encrypted.

## [2.32.0] - 2026-12-30

**A deep tidy-up before 3.0: less on every page, and the answer first.** Findings opens as jobs with what to do. Planning is four tabs,
with one list of everything that gets sent. Settings shows how each thing is set, and there's one place to look for a report.

**What a client sees is what you approved.** Their review, its files and their home page stay as they were when you approved them.

**It's quicker with many clients, and carries on by itself** after a full disk, a busy database or a stop.

### Action required

- **If you approve reviews before they go out, clients now see the last review you approved, not today's.** Clients whose month you've already approved or sent keep seeing what they see now. The others see *Your next review is on its way* until you approve one, with the reports you've sent them before. Approve anything that's waiting if you'd like them to see it straight away.

### New Microsoft permissions

None. Nobody has to approve anything again.

### Database upgrade

Yes, migrations 135, 136 and 139, applied on start as usual after a copy of the database is made. There is no 137 or 138. 2.31.0 refuses the
upgraded database, so going back means restoring that copy. They add tables for the settings of client groups and their order, for what
was stopped and by whom, for questions about reviews, and for each client's last approved review. No setting you have changes.

### Added

- Office Sentry holds the [OpenSSF Best Practices Passing badge](https://www.bestpractices.dev/en/projects/18997/passing) and Baseline Level 1, for how the project is built, tested and kept secure.
- [Why you can trust Office Sentry with your clients' data](v2/docs/assurance-case.md): what it promises, who might attack it, what stops them and which test checks each one.
- [Governance](GOVERNANCE.md): who decides what, who can reach what, and what happens if the maintainer can't carry on.
- **Settings for a client group.** When several clients need the same exception, set it once for their group instead of on each client: open **Settings → Client groups**, choose the group, then **Settings for this group**. A client's own value comes first, then its group's, then the setting for all clients. Each client's **Defaults and overrides** page names the group a value comes from.
- **Which group comes first.** When a client is in two groups that set the same thing, it follows the group higher in an order you keep under **Settings → Client groups**. A group joins that order at the bottom, so giving a new group settings never overrules one you already use.
- **See what would change before it saves.** Adding a client to a group with settings, taking one out, deleting the group or changing the order lists each setting that would change, for which clients, and any history that would be deleted.
- **A row's details say who, where and when.** Open a row on *Conditional Access in practice* or *Sign-in activity* and it lists the newest sign-ins it counts, with the person, app, place, device, address and whose network it is. For people who can open *Activity history*.
- **Who or what a row is about.** When a row names a person, device, mailbox, group or site, its details show the top of that page, with what needs attention first.
- **What a policy is set to.** Rows that count what a Conditional Access policy did now show who it applies to, who it leaves out, what it asks for and how long it has been that way. A report-only policy also says what to do before you switch it on.
- **The other rows about the same thing**, such as each person a policy would stop, are listed in the details, not only counted. Select one to open it there.
- **Copy for a ticket** on every row's details copies the whole row as text with a link.
- **Previous and next.** Arrows in the details, or `j` and `k`, go from row to row without closing them.
- **Open in Microsoft** is on the details of more reports, and goes to the closest admin centre page.
- **For clients** on the Reports page lists only the reports worth sending to a client.
- **The search finds people first.** A surname opens the person, not the computer named after them, and short names work: "Liz" finds Elizabeth. Type a computer's whole name to open the computer.
- **Clients by the kind of business in their name**, such as "dentist" or "solicitors".
- **Everything that gets sent is on one list**, *Planning → To send*: who gets what and when, for every client and your team. *Stop* holds a client's reports or alerts until somebody starts them again, even if its report plan is saved meanwhile. A client's *Emails* tab has the same list for that client.
- **Ask an engineer** from a client's review. The question waits on a colleague's *My work*, and the answer comes back to the review. Only somebody who can open that review can be asked, and clients never see it.
- **Change several projects at once.** Tick them on *To propose → By project* and pick what to mark them as.
- *Hand to* lists the colleagues who can't be picked, and why. *Work by person* says what somebody can be handed when it isn't everything.
- **Settings shows how everything is set.** The first page lists what needs attention, then each subject with its current state, so you can check a setting without opening it.
- **Find a setting by what it does.** Type "lost phone", "stop alert emails" or "who can sign in" in the box on **Settings**, and it opens the right part of the right page.
- **A warning before you lose changes.** Every settings form counts what you've changed but not saved, and asks before you leave.
- **Settings → Ticketing** opens the ticketing system you use, or lets you choose one.
- **Who does it, what we need from you, and the cost** are beside every suggestion in the monthly review, the client's home page and the report email. No price is ever guessed: it reads *Ask us about the cost*.
- **A review page that says which one the client sees**, at the top of your team's copy.
- Clients who have nothing to open yet get a page that says so and who to ask, instead of an empty review.
- **An account that may be stolen says so first.** When the signs point to it, a person's page opens with a warning, the signs, and what to do in Microsoft, in order. If your role can't open a report the signs come from, the page says which. Office Sentry still only reads: the steps are yours to take. A client who can open the page is told to get in touch with you instead, with your support contact or their own.
- The public demo has three longer tours that each follow a real job: an engineer's Monday morning, getting ready for a client meeting, and a month end from the reviews to the seats to bill. They replace two of the short ones. The one for checking that Office Sentry is safe stays.
- In the demo, a visitor can see what a client's own people see when they sign in, at the end of the client meeting tour. It's read-only, like the rest of the demo.

### Changed

- Updated urllib3 to 2.8.1.
- Client groups, standards and your own checks need *Manage clients* on every client.
- On *MFA coverage*, the card for the person you pick has **More details**, which opens the full details. Columns with nothing in them are left out.
- **Distributors' bills has been removed.** Checking a supplier's invoice is billing work, and Office Sentry is for reports. *Seats to bill*, licence costs, renewals and the year plan work as before and show the same figures. A bookmark to the old page opens *Seats to bill*.
- **Bills you'd saved are kept.** If you have any, an Administrator can download them all as a spreadsheet under **Settings → Data retention**, in **Saved distributors' bills**. The spreadsheet has the lines of each bill, not the comparison with your clients' licences. The bills go after the period set there, 25 months unless you changed it, and you can now set it as short as 1 month. Deleting a client still deletes its lines.
- The *Distributor's bills* permission is gone from **Settings → Roles**. A role that had it keeps everything else it could do.
- **One Reports page and one search.** The report library is now part of *Reports*: the main reports first, each group with a way to its detailed ones. The Reports page, a client's *Reports* tab and the box at the top of every page use the same search over the same reports.
- **What are you doing?** starts from a job, such as *Someone is leaving*, with the reports to open first and then the detailed ones to go through. It replaces *By question* and the library's own list of jobs. A client's own people still see *By question*.
- **107 detailed reports are now a filter on a wider one**, which leaves about 1,400. Old links, favourites and scheduled emails open the same rows as before.
- **The number of reports is the same everywhere.** *Everything* on a client's *Reports* tab is now *All reports*, and it no longer counts the planning pages.
- *Pin* on a detailed report is now *Favourite*, and what you pinned is with your other favourites.
- The website's front page is shorter and shows more of the app: every client, one client, a report search and two of the PDFs. The pages comparing Office Sentry with AdminDroid and CIPP were checked again on 29 December.
- The website shows the OpenSSF Best Practices badge, on the front page and the security page, with a link to the answers.
- **The *Not encrypted* figure on *Devices* counts company computers only**, as the encryption check always has. Personal ones are in the table as *Personal computer, not encrypted*, at low importance. Its trend starts again from the first night after the update.
- Pages have about a quarter less to download before they first draw: the style files a browser keeps went from 84 KB to 60 KB as they're sent.
- In Compact on a phone, buttons are as tall as in Modern, so they're easier to press.
- Updated Caddy, restic to 0.20.0 (the optional off-site backups) and cloudflared to 2026.12.2. An existing off-site backup carries on as it is.
- **Planning is four tabs:** *Coming up*, *To propose*, *To send* and *Seats to bill*. *Coming up* shows everything, only renewals, or only Microsoft's changes. *To propose* shows what to raise with each client, or every project. Old links, shortcuts and chosen home pages still work, and search finds each page by the name it used to have.
- **The *More* menu is gone.** What was in it is under Planning, and Settings stays in the menu.
- **A review is approved from one short page:** what's changed, what the client will read, what they won't see, and who gets it. *Evidence and wording* is a press away. It also says what the client sees until it's approved.
- **Leaving a serious problem out of a review takes a reason each month, one problem at a time.** Last month's reason is no longer filled in. The review shows it, with how many months running the problem has been left out.
- **Changes save as you choose them**, with *Undo*: a project's status, who a job is handed to, and a review's reviewer.
- *Old findings* counts the decisions to make, one for each check, instead of every finding.
- Long lists on a phone take two lines a row, so the first one is on the first screen.
- **Settings is grouped into 21 subjects** instead of a list of 40 pages. Nothing was removed, no value changes, and old links and bookmarks open the same pages.
- **Shorter pages, above all on a phone.** Everyday choices come first. Rarely used ones are folded away, with a line that says what's inside. *Alerts* went from ten phone screens to four, and *Data retention* from eight to two.
- **A client's Settings tab has four subjects**: Collection, Manage, Portal and sign-in, and Own settings.
- *Confirm with Microsoft* and signing in with a code now say to use Edge or Chrome if your organisation asks for a passkey.
- **A review a client opens is one you've approved.** Their home page, the review, its PDFs, spreadsheet and CSV stay as you approved them until you approve the next. A scheduled email with the review in it waits for the approval too, and goes by itself afterwards. That includes a custom report.
- **The monthly review on the web reads like the Summary PDF.** The answer, what was put right and what to decide fit on a page or two. Everything else is underneath, to open when it's wanted.
- **A client's home page answers "are we all right?" first**, then shows what you've put right, even in a month when the grade didn't move.
- **Report emails open with the one thing that matters**, in the subject as well: "Contoso: 2 things for you to decide". A subject you wrote yourself stays. A plan still using the old standard subject gets the new one. They also say how many serious problems are open in all.
- **"Critical or high" always counts findings, and "Serious problems" always counts checks.** The Findings page says both.
- **Evidence packs for the client's country come first.** HIPAA and the Essential Eight are behind a link for a client in the UK, for example. If you've picked which packs a client sees, they see exactly those.
- Plainer words where clients read them: MFA is explained the first time it's mentioned, and no advice tells a client to accept a risk.
- A copy that leaves something out now says "This copy doesn't list everything we found. Ask us, and we'll go through the rest with you."
- **Findings opens as jobs.** One line for each problem, worst first, with how many it affects and who has it. Open one for what to do, where in Microsoft to do it, and the people or devices. *Full list* is the table you had before, and saved views still open it.
- **One page for what happened at a client.** What changed, the timeline (now *Day by day*) and the activity history (now *Sign-in and admin logs*) share one set of dates and one row of choices. Old links still work.
- The admin changes to review on *Sign-in and admin logs* now cover the dates you chose, as the figures above them do. They always covered 90 days before, so the list can be shorter or longer than it was.
- **Checks starts with the most common problems**, and which clients have each. The grid of squares is one click away.
- **Reports, Data collection, Year plan and Recommended projects start with the list.** When the data was read, graphs and connection details are below it. Each project is one line until you open it.
- On a phone, people, mailboxes, groups, sites and collection runs are mostly two lines each. Ordinary values are left for the page behind the row. Anything marked, or that couldn't be read, always shows.
- Matching a client to your own tools ("Agreed seats: to do") moved below the client's problems.
- **The guides are shorter and easier to find.** `v2/README.md` is now one page that lists every guide by what you want to do. What it used to hold is in the guide it belongs to.
- **One guide per subject.** Fourteen guides are now part of six, named like the Settings pages: [Ticketing](v2/docs/ticketing.md), [Prices, seats, renewals and the year plan](v2/docs/seats-and-renewals.md), [Checks and our own standard](v2/docs/standards-and-checks.md), [Evidence](v2/docs/evidence.md), [Finding and reading reports](v2/docs/reports.md) and [Reading Microsoft 365](v2/docs/reading-microsoft-365.md). Old links to them still work.
- **The install guide covers what was missing**: what *Confirm it's you* asks for, the three apps Office Sentry makes at Microsoft, and setting your company's name before you send the first review.
- **Quicker with many clients.** With 250 clients and 83,000 accounts, *To propose* (*Costs by client* until now) opens in 2 seconds instead of 5.4, *What changed* in 1 instead of 3.3, and *Reviews* and *Old findings* in about half the time. While the night's reading runs, half the pages open in under 0.7 seconds instead of 1.2, and the slowest took 22 seconds instead of 83.
- **A very large client's *Groups* report opens in a few seconds** instead of several minutes. Its nightly figures no longer keep every other client's waiting: clients of over 500 accounts are worked out last, and a page that covers every client leaves them to the worker.
- **A client that hasn't been read for a day and a half says so in every list of clients**, with the day it was last read under its name. *Checks* names those clients at the end of the page.
- **[What size server?](v2/docs/server-size.md)** has new measurements at 32 and 250 clients. It plans more disk than before: 30 GB for 32 clients and 180 GB for 250.

### Security

- The files attached to a release, `install.sh` included, are signed. Check one with `gh attestation verify install.sh --repo JackD99/OfficeSentry` ([Checking a release](SECURITY.md#checking-a-release)).

### Fixed

- A webhook that answers slowly or at length no longer holds up other alerts.
- A long value no longer splits a label in the middle of a word in the card beside *MFA coverage*.
- "New in" on the Reports page no longer shows when none of the new reports are there to open.
- **The most urgent finding names the right account.** When an administrator got in with only a password, that now comes first, ahead of an emergency account that isn't covered by MFA. The heading and the text count the same accounts, and accounts you've accepted the risk for are left out of both.
- **MFA coverage's Summary PDF counts who has no second step correctly.** People who have MFA of a kind their policy doesn't accept are counted by themselves, and told to use a passkey, a security key or Windows Hello. Service accounts are no longer told to set up MFA.
- **A check that couldn't look at everything again says so.** When earlier findings are still open, the headline counts them, and says if one is more serious.
- *Email policies* no longer says *Partial* for a client that has no app access policies.
- *Exchange admin groups* no longer lists the Helpdesk Administrator group that Microsoft puts inside View-Only Organization Management.
- A suspended subscription has the same importance in *Coming up* as in *Subscriptions*: high only when somebody has lost a licence.
- *Coming up* counts "since" in calendar days.
- *What they run* lists a Windows computer whose version isn't known as *Windows, version not known*, and says how many of the devices aren't enrolled in Intune.
- Client PDFs no longer say "accept the risk if so" about an emergency account, or "the rest" about a table they show no rows of.
- The "…" menu on Checks and the other all-client pages opened off the edge of a phone's screen in Modern. In Compact its links ran together on one line.
- A long figure at the top of a page wraps in Compact rather than run out of its place, as it already did in Modern.
- When a Conditional Access policy blocks signing in with a code, the message no longer assumes the code itself is what's blocked. It says to look up which policy it was, and what else can cause it.
- Something put right no longer reads as still open when a file or folder of the same name is found again.
- Evidence packs count how many company computers are encrypted, without people's own, as the check does.
- The Summary PDF's cover says when Microsoft didn't say whether more administrators have a second sign-in step.
- *Retry* on a failed email or alert no longer sends it when somebody has stopped it.
- Messages about testing a restore point to a *Restore drill* part of `v2/DEPLOY.md`, which was missing.
- Emails sent through a mail server no longer show a `>` in front of a line that starts with "From".
- On Helpdesk, pressing Enter on a name nobody has searches everything instead of opening a report.
- My work, when it's empty, only points to pages you can open.
- A client's Recommended projects counts the projects still to propose, the same number as Planning.
- In a review, the list under What changed tells something put right from a later one of the same name.
- A long address under What was fixed in a custom report wraps on a phone instead of running off the page.
- **A full disk no longer takes Office Sentry down with it.** With less than 200 MB left it stops reading clients, says so under *System status* and by email, keeps its pages open, and carries on by itself once there's room.
- **Findings and alerts are no longer lost when the worker stops, or the database is busy, between reading a client and updating its findings.** The work is picked up again when it can be, and an alert email that couldn't go is tried again.
- Background work that met a busy database is tried again, instead of failing with a technical message.
- A client whose last reading failed no longer looks up to date in its header, or in the summary email, which now counts it with the clients whose data is old and never lists it under *Nothing new*.
- A client's page opens while the database is busy, instead of asking you to try again.
- *Clients* and *What changed* no longer fail for a client whose new kind of data is being read for the first time.
- *People by department and more* no longer fails when Microsoft gives no sign-in dates.

## [2.31.0] - 2026-12-29

**One product instead of a set of add-ons.** Nothing waits to be switched on: from the first night after updating, Office Sentry keeps
the names behind the figures for every client. One page, *What's collected*, shows how each client stands. One sign-in sets up every
Microsoft app, and one link takes a client through what's left to approve.

**Every PDF is new.** Each client report comes as a *Summary* for the client's owner or a *Detailed* PDF for whoever does the work, with
your own cover letter and legal wording if you want them.

### Action required

- **Know what's now read and kept.** From the first night after updating, Office Sentry keeps more for every client, including those who approved it before 2.31, with the permissions they've already approved:
  - email: the block list, who is protected from impersonation, who sends with a faked address, and priority accounts;
  - security: what was behind each harmful alert;
  - devices: the apps on each company computer, and work apps on phones;
  - files: who last changed the files on each site, files named like passwords or keys, and the largest files and longest paths;
  - admin changes: who changed what in Intune, Windows 365 and the accounts Entra creates in other systems, going back up to a year the first time. For clients whose audit log is read, changes in SharePoint and Exchange too.

  [What Office Sentry reads](v2/docs/what-office-sentry-reads.md#the-extra-detail) has the full list, how long each is kept and what's never kept, in words for your clients.
- **To switch it off for a client**, open the client's *Settings* tab, *What's collected*, and press *Switch off*. *Also delete what was kept* is ticked for you. For several clients at once, use *Settings → What's collected*. A client you had switched off before updating stays off.
- **Sign in to Microsoft once**, under *Settings → What's collected*, if it asks you to. It creates the audit log and Defender apps you don't have yet. Then send each client the one link on their *What's collected* page. Until they approve, everything they have today carries on.
- **Check your disk before asking every client to approve the audit log.** Allow 1 GB a year for every 1,000 accounts. The rest of what's new takes very little.
- **Look at a PDF before the next one goes to a client.** Every client report has a new design, and now ends with two short notices, confidentiality and accuracy. Change or untick them under *Settings → Report covers and wording*. If you already have a note of your own under *Branding*, check that the two don't repeat each other.

### New Microsoft permissions

None. Nobody has to approve the main app again.

### Database upgrade

Yes, migrations 133 and 134, applied on start as usual after a copy of the database is made. 2.30.0 refuses the upgraded database, so going back means restoring that copy. It takes a moment. It starts reading the audit log for any client who had approved it and was still waiting for somebody to switch it on. It leaves alone any client you switched off.

It also adds a place for the PDF choices on schedules and report plans, and for what each person last chose.

### Added

- **One page for what's collected**, for all clients in *Settings* and for each on its *Settings* tab: the main reports, the extra detail, the audit log and Defender for Endpoint, with how each stands.
- **One link for a client to approve everything.** After each approval, *Continue* takes them to the next.
- **One sign-in creates every Microsoft app** Office Sentry uses to read clients.
- **One client can have its own value for many more settings**, under the client's *Settings → Defaults and overrides*:
  - alerts when its data can't be read, when that works again and when its report is ready, when its files and mailbox alerts go out, and whether changes are emailed to your team contacts too;
  - in Autotask, ConnectWise and HaloPSA: which alerts make a ticket, its priority, where it goes, when it's due and what it says;
  - the price of a new laptop, and how old one is when it's replaced;
  - whether phone numbers show in full;
  - what its record in Hudu or IT Glue says;
  - whether auditor links can be used. Leaving a client out stops the links it already has.
- **Every client has a *Standard answers* page.** It shows which answers on its insurance and supplier forms are its own, which are your standard ones and which nobody has written yet. You can change any of them there, without opening a form.
- **Make an exception for a client from the page for all clients.** Choose the client, press *Open*, and you're at that setting for it. The same pages list the clients that already differ.
- **Every client report comes as a Summary or a Detailed PDF.** *Summary* is for the client's owner: a cover that says what you found, the story in plain words and what you suggest. *Detailed* is for whoever does the work: a job at a time, worst first, with what to do about each. Both have the same figures as the page.
- **Names in a Detailed PDF open in Microsoft's admin pages**: people, computers, sites, files, groups, apps and policies. Whoever clicks signs in as themselves. Copies that go to the client have no links.
- **Download, Schedule, report plans and Email this ask the same question**: Summary or Detailed, with or without the cover letter and the legal wording. Your ticks are remembered.
- **Two more looks for a Summary**, under *More styles*: *One number* on a single page, and *Board paper* with each decision to agree and sign. Pick the usual one for everybody or for one client.
- **Report covers and wording**, a new page under *Settings*:
  - a cover letter with your signature, off until you turn it on, with a sentence on what each report covers;
  - legal wording for confidentiality, accuracy, prices and liability, each with words to start from. Have your own legal adviser check what you use;
  - your registered name, company number, address and VAT number;
  - A4 or US Letter, and a logo for coloured covers.
- **A client can have its own** look, letter, logo, person to write to, signer and legal wording, from its *Defaults and overrides* page.
- **A sample PDF** on both pages shows what you've saved.

### Changed

- **The 119 reports that waited for you to tick that a client had been told are on for every client.** They show the names behind the figures, such as the apps on each computer and who changed what in Intune. To switch them off for a client, and delete what was kept, use *What's collected*.
- **The audit log and Defender for Endpoint are no longer add-ons.** Each new client is asked for them along with everything else, Defender only if they have a licence for it. Reading starts once they've approved, with nothing to switch on.
- New audit log apps are called "Office Sentry audit log". One you already have keeps its name, and clients don't approve it again.
- The consent email and pack list everything the client will be asked to approve, and the names that are kept.
- After restoring a backup, a client that was switched off stays off.
- **Defender's permissions on the main app are no longer a warning at each client.** They only read, and a client has nothing to do.
  *Settings → App connection* offers to take them off the app in your own tenant with one sign-in, because a client that has never
  had Defender for Endpoint can't approve the app while it asks for them. Updating the app for a new release takes them off too.
- After restoring a backup, a client whose phone numbers are part-hidden today, or that is left out of auditor links today, stays that way.
- **A shorter menu: Today, Planning, Clients, Reports and More**, then Search and Settings. *Planning* has what was under *Coming up*
  and *Plans and reviews*. The *Report library* is beside *Reports*, at the top of the page. Every page keeps its address and its shortcut.
- **The *Users with MFA* percentage may move once after this update, though nobody changed anything.** It now counts only the client's own enabled accounts. Before, it also counted guests, blocked accounts and people Microsoft still listed after they left. It can go up or down. If you've sent a client the old number, the next report can show a different one for the same people. Reports you've already sent stay as they were.
- **Earlier nights are counted again the same way.** It runs once in the background, usually within a few minutes of updating, so the monthly review and trends don't show the new way of counting as a change. A night whose MFA data is no longer kept can't be counted again. Trends and comparisons for that client start at the first night that can, and the old figures are kept but not shown.
- **Every PDF is redesigned**, including projects, evidence packs, renewals, year plans, custom reports, consent packs and checklists.
- A PDF downloaded by your team is the Detailed one unless you choose. Schedules you already have stay on Detailed.
- The monthly review's *Summary PDF* is now its Summary, written for the client's owner.
- The monthly review's PDFs show what you did this month and which promises are still open. The Detailed one also has the full list of work and the month and Secure Score charts. Anything you leave out of the review stays out.
- When something serious is open, the monthly review's PDFs start with what to fix first. Your own recommendations follow under their own heading.
- A Summary names the client's own people instead of showing their addresses. People from outside keep their address.
- Coming up, What changed, the timeline and the pages for one person, computer, mailbox, group or site have PDFs that start with what needs doing.
- A long table in a PDF stops sooner than before and says how many rows are left. The spreadsheet has every row.

### Fixed

- **Tables on a tablet.** With a finding open beside the list, the table slid under its own fixed columns, its headings were cut off
  and a dark bar ran down the rows. Tables now close up to fit, there and wherever else there's little room. In one that still
  has to scroll sideways, each group's heading stays in view.
- **Date boxes on an iPad or iPhone** are the size of the boxes beside them, so the Activity log's *Filter* button no longer sits on
  top of one. Every other form with a date is fixed too.
- **Reports on a tablet.** A report's title no longer breaks into pieces beside the report list, *What changed* shows each client's
  changes under its figures instead of off the side, and a long client name no longer pushes the Report library past the screen.
- In Compact, a finding opens above the list instead of beside it when the window is narrower than about 1,100 pixels.
- **The findings, MFA coverage, monthly review, trends and API now agree on how many people have no MFA.** The findings could count somebody who had already been deleted, because Microsoft's MFA list can be a day or two behind.
- An account without MFA that's in Microsoft's list but not in the client's directory is now mentioned beside the figure, and *MFA coverage* names it. If the directory was only read in part, or more than a day before the list, the check says it can't tell instead of passing.
- Grey squares appeared beside chart labels in some PDFs.
- In Cyber Essentials and insurance PDFs, the strips showing whether a policy was on all year were solid black.
- Some reports left half a page empty, or ended on a page with only small print.
- Conditional Access coverage now counts people who are asked for MFA but haven't set it up, instead of showing them as covered.
- Teams with recent activity in their files were listed as unused.
- A shared mailbox that people still sign in to was listed as a likely leaver's.
- PDFs showed guests by Microsoft's long internal address, and countries by code.

## [2.30.0] - 2026-12-28

**A new look on every page: the answer first, one list, and less in the way.** Clients is one row for each client with every figure
in it, a client's Reports page says what each report found, and custom reports can show exactly what you want them to. No client has
to approve anything again.

### Action required

None. The first time you open a client's Reports page after the update, some reports may have only their names. The sentences fill in
within a few minutes.

### New Microsoft permissions

None. Office Sentry reads nothing new from your clients.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.29.0 refuses the upgraded database, so going back means
restoring that copy. Migration 131 adds each person's row height. Migration 132 adds folders, versions and *Removed* to custom
reports, and what each one has shown. Your custom reports stay as they are. Both take a moment, whatever the size of the database.

### Added

- **Hide any figure in a custom report.** Point at it in the preview and press *Hide*: the change under a number, its bar, a column of
  a table, a whole tile, a row count. On a phone, tick what to show under the block's *Show or hide*. Undo brings it back, and the
  figures that stay are the same as everywhere else.
- **Figures from any report.** A new block for custom reports puts headline numbers from different reports side by side.
- **More choice in a table block.** Pick which of a report's tables to show, all rows or only the flagged ones, the column to sort by,
  and whether to include its chart and headline figures.
- **Landscape custom reports,** for wide tables, and lists and bold in your own text.
- **Folders for custom reports,** and a small picture of each one's first page in the list.
- **Versions of a custom report.** Look at how it was, on any client, and go back to it. The last 40 are kept, and any you give a name
  stay until the report is deleted.
- **Filters on Clients.** *Critical or high*, *Score fell*, *MFA under 75%* and *Not up to date* each say how many clients they'd leave,
  and **Columns** hides the figures you don't use. Your browser remembers the columns.
- **Choose how tall rows are.** Your account's **Appearance** has *Tight*, *Standard* and *Roomy* rows beside the two layouts, light or
  dark, and the colour. It's *Standard* until you change it, and phones keep rows a thumb can hit.
- **Ready to send to a client**, above the results when you search the report library: the finished reports on that subject.
- **Team only** marks the library reports that can't be emailed or scheduled, in search results and on the report.
- **Answering support calls**, a list of library reports for a helpdesk, under *By job*.

### Changed

Pages:

- **Clients is one row for each client with every figure in it:** grade, findings by how serious they are, new and fixed, Secure Score,
  MFA, admins, users, inactive accounts and licence waste. Each figure opens what it counts. The first row adds them up. In Modern this
  replaces the panel that opened beside the list. Comparisons under Reports keep theirs.
- **A client's pages start with one line instead of a block:** the client's name, which opens the list of clients, the grade, the tabs
  and the monthly review. It stays in view as you scroll. On a phone the bar at the top does this.
- **A client's overview leads with what to fix,** worst first, beside its figures and what changed in the last 30 days. The list of
  reports that was under it is on the **Reports** tab.
- **Today is one list with a line for each thing:** how serious it is, whose it is, what happened and when. Things you've seen, and
  things fixed or snoozed, are folded under it. Trouble at Microsoft that touches many clients is one line.
- **The other pages follow the same rules.** The figures above a list are now its filters, in the list's own head: Findings, Coming
  up, Projects, Renewals, Seats to bill, Old findings, People, Mailboxes, Groups and Sites. *Coming up* has the kind of item as one
  choice, **Type**, in place of two rows of links. Long text in a row is two lines until you open it.
- **Evidence and certifications is one table:** each pack with its verdict, what it found and its controls.
- **Search lists everything it finds in clients' data in one table,** with the client beside each, instead of a box for each client.
- **Downloads are one *Download* button everywhere.** It says what each format holds.
- **On a phone,** each row of filters or tabs is one line that moves sideways, and a row of a list is its name and a line or two.

Reports:

- **A client's Reports page says what every report found.** Each report is a line with its answer in a sentence and its main figure, in the
  same groups as the report library, with a menu of subjects beside it. *Needs somebody* leaves only the reports whose figure is a problem
  and that list something serious. The search narrows the list as you type. Reports with nothing to show for that client are together at
  the end and say why. The menu also has your favourites, recently viewed and custom reports. No report's address changed. People who
  sign in for a client see what each report is about, with its figure.
- **What a report shows no longer covers the list.** It's said above the list, on Reports. *Show descriptions* puts it beside every name,
  which also works on a phone or tablet, and your browser remembers it.
- **A report shows one table at a time.** The row above it has a choice for each table and each figure that counts part of one, with how
  many there are. *Chart* and *Notes* show or hide the chart and what each row means, and your browser remembers which you use. Clients
  who sign in start with both on. Printing and downloads have every table, as before.
- **A report's name opens the list of reports,** for one client or across all of them, in place of the *Change report* button, which
  Clients still has. *Recently viewed* in the list says which reports are from the library.
- **Searching the report library finds the right report first far more often.** Ask a whole question, use another form of a word, or
  misspell it. Reports about who changed something come lower unless that's what you asked.
- **226 library reports that repeated part of another are now a filter on that one**, which leaves about 1,500. Old links, pins, recent
  reports and schedules open the wider report with the filter on, so they show the same rows.

Custom reports:

- **A custom report you remove waits in *Removed* for 30 days.** *Put back* restores it with its versions. It still comes out of the
  plans and schedules that sent it, so tick it there again.
- **Files sent from a custom report ask for the access of every report it has shown.** For one deleted before this version, that's every
  report area on that client.
- **Starting a custom report shows what each starting point looks like,** and asks for a name and folder there.
- **Two people editing the same custom report no longer replace each other's work without knowing.** The second is told, and picks
  which to keep. The other one stays in *Versions*.

### Removed

- **Start here** on a client's Reports page. *Needs somebody* replaces it, for every report instead of a few.

### Fixed

- Unticking every figure in a custom report's *Key figures* block now shows none. It used to bring all six back.
- **Everybody with admin rights** says how many people, groups and apps with rights in Exchange or Intune it couldn't list, and names them.
- **Exchange's own admin groups no longer counts people who only hold a role in Entra ID,** such as Security Administrator, Compliance
  Administrator or Global Reader. A group that somebody put inside another one in Exchange is listed, because it gives everyone with
  that role more than Entra ID says. The figure is right from the next nightly read.
- **Sign-ins without MFA lists only the apps and countries of those sign-ins,** and when the last one was. It listed everything the
  account had used. In the same report, unusual countries lists only the apps, addresses and cities of the sign-ins that got in, not of
  failed tries. Both are right once the client's sign-ins are next read. On earlier days the first table says *Not known* where the
  sign-ins without MFA weren't kept apart.
- **What changed no longer reports a list that Microsoft gave in another order,** such as somebody's MFA methods, a group's owners or
  the words in an inbox rule. The overnight changes, and comparing a person with an earlier day, had the same fault.

## [2.29.0] - 2026-12-28

**Over 1,700 reports in the library, and more about each client once you've told them.** 457 are new. 338 of them work straight
away: email, devices, files, Teams, phones, alerts, licences, and what changed from one night to the next. The other 119 keep more
than clients were told when they approved Office Sentry, so each client's are off until you tick that you've told them. No client
has to approve anything again. This release also holds everything planned for 2.28, which wasn't released by itself.

### Action required

- **To use the new reports,** tell each client, then tick that you have: on the client's Settings tab, **Extra data**, or for many
  clients at once in **Settings**, **Extra data**. Both have a message ready to send. Until then nothing more is read or kept.
- **If you use the audit log add-on,** the first night after the update changes records it stored before 2.27. **That can't be
  undone.** See *Changed*.

Most of the other new reports fill in after the first nightly collection.

### New Microsoft permissions

None. Office Sentry reads more with the permissions clients have already given, including 28 more read-only Exchange commands. Two
of those, and everything else under **Extra data**, are only for clients who have been told.
[What Office Sentry reads](v2/docs/what-office-sentry-reads.md) lists what is kept, for how long, and what never is.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.27.0 refuses the upgraded database, so going back means
restoring that copy. Migration 130 adds a table for who said a client had been told, and when. It takes a moment, whatever the
size of the database.

### Added

For clients who have been told:

- **Extra data, once a client has been told.** Off for every client until you tick it. Switching it off can also delete what was
  kept, from every collection and every log. A client switched off since a backup was made stays off when you restore it.
- **These 119 reports are for your own team.** They're in the report library, a client login can't open them, and they're never
  emailed. They fill in after the next nightly collection.
- **Apps on each company computer.** Which computers have an app, which have an older version than the others, and which are
  missing what the others have. Remote access tools, file sharing, AI tools, games, VPNs, old Java and more. Also each one's memory
  and Windows edition. Only computers Intune marks as the company's are read, never a phone, a personal device or one whose owner
  isn't known. At least 50 are read each night, so a large client takes up to a week the first time.
- **Work apps on phones.** Who uses Outlook, Teams and others under a protection policy, whose phone is jailbroken or hasn't
  checked in for 90 days, who still has them after leaving, and who reads work mail with nothing protecting it.
- **Changes in Intune, other apps and Cloud PCs.** Who wiped, locked or retired a device, and whether somebody did it to many at
  once. Who changed a compliance rule, an app, a script or an Intune role. Which starters got an account in the client's other
  apps, which leavers lost theirs, and why some failed. Who rebuilt a Cloud PC. Changes are kept for a year, and the first reading
  goes back as far as Microsoft has them, up to a year.
- **Changes in Exchange and SharePoint**, with the audit log add-on. Who deleted a site, changed what members can share, made a
  mailbox shared, took off a hold, set somebody else's automatic reply, allowed a sender, changed a spam policy or added an
  Exchange admin. They start from the day you tick that the client has been told, and are kept as long as the rest of the add-on's
  records.
- **What was behind Defender's alerts.** The harmful files, links, addresses and apps, what Defender did about each, which are
  behind several alerts and which nobody has dealt with. A file is kept by its hash and a link by its domain: never file names,
  whole links or emails.
- **Who last changed the files on each site**, and which sites rest on people who have left.
- **Files named like passwords or keys**, anywhere in SharePoint, by the name alone. It never opens a file. Also the largest
  programs, mail archives, backups and databases, and files whose paths are too long. Each list has a limit, and the page says when
  there are more.
- **Email.** Everything on the block list, who is protected from impersonation and whether that works, who sends with the client's
  own address or somebody else's, and who is marked as a priority account.

For every client, straight away:

- **What changed overnight.** Mailboxes, forwarding, inbox rules, shared files, sites, Teams, devices, mail protection, email
  records and sharing rules, each compared with the night before. Microsoft's directory log doesn't have these.
- **Who makes the changes.** Each admin, app and IT partner, with changes made out of hours, from a new address, from an
  unusual country, or many at once. Also access packages, access reviews, joiner and leaver workflows, and risky accounts
  somebody dismissed.
- **Email protection, setting by setting.** What each spam, phishing, malware, Safe Links and Safe Attachments policy does,
  which do nothing, who is left out, and which senders and servers are let past the filter. Where each domain's mail goes, who
  can send as it, and the size and age of each signing key.
- **Mailboxes and lists.** Every email address and what it belongs to, who can write to each mailbox and list, approvers who
  have left, and which apps can get into mailboxes by themselves. How long deleted mail can be got back, which archives are
  nearly full, and what still depends on a mailbox before you delete it.
- **Signs of a break-in, legal holds and calls** are for your own team, and can't be emailed: mailboxes with a risky rule or a
  dangerous link clicked, who placed each hold and when, and phone calls by person and by number.
- **Phishing tests.** Who fell for or reported each one, results by month and department, and people never tested.
- **What Intune sends out.** Who each app is installed for, offered to or removed from, which nobody gets and which are still
  sent in an old version. What each group gets, how each device was enrolled, and work apps on phones that nothing protects.
- **How Defender rates each device**, its risk and exposure, for your own team only. Also the Defender version on each
  computer, and every known weakness by its CVE number.
- **How people sign in to each app**, with apps that keep a shared password, apps Microsoft has blocked, permissions nobody
  agreed to, unsafe sign-in addresses, and who hears before a certificate ends.
- **What's in the files.** Kinds of file on each site, such as video, old Office files, backups and databases, with how old and
  how large they are. Paths too long for SharePoint, empty files, and the day each leaver's OneDrive is due to go.
- **Shared files with telling names**, such as pay, health or identity papers. It goes by the name alone and never opens a
  file. Names that suggest passwords or keys are for your own team only.
- **Teams and phones.** Channels, guests and other companies that are active, channels with an email address, phone numbers
  with no emergency address, and numbers on their way from another provider.
- **More about alerts and Secure Score.** What Defender did by itself, which fixes wait for approval or failed, how long an
  attack had been going on, incidents in Microsoft's order of priority, and Secure Score beside organisations of the same size.
- **More about licences and use.** Who sold each subscription, services switched off inside a licence, what each person uses
  Teams on, and Teams meetings by department, office or country. Meetings are never shown for one person: groups of under five
  people are put together.
- **Who Microsoft writes to about each client**: the technical, security and privacy contacts it has, which have left, and
  which were never filled in.

### Changed

- **Records the audit log add-on stored before 2.27 are brought in line with what it stores now**, once, the first night after the
  update. No event is deleted, and who did what and when stay as they were. **This can't be undone.** Backups made before that night
  keep the older records until they expire, and so do alerts from the last 30 days. The activity log says how many records there are
  before it starts, and again when it's done.
- *AI tools and agents* names only devices the company owns. Personal devices, and any whose owner Intune doesn't know, are counted
  and never named.
- **Long lists take less room, and less is kept about people.** Lists nobody needs by date are never put in the daily history,
  and some, such as each known weakness on a client's devices, are only kept in that client's latest collection.
  [DEPLOY.md](v2/DEPLOY.md), "What each kind of history is", explains it. There's nothing to set.
- A report opened for an earlier day whose list is no longer kept says there's no data for it, not that there was nothing.
- A collection's own page shows the stored rows to people who can open the reports made from them.
- The storage scan counts the files in each library by kind, age and size, the next time it runs. It keeps counts, not names.
- In the activity reports, an IT partner's staff are shown by their company's name instead of a long ID.
- *Configuration profiles with custom settings* in the report library is now *Custom settings written by hand*, with a row for
  each setting. Pins and schedules keep working.
- *Email security and delivery* in the report library has a heading for what's allowed and blocked, and its long lists are
  grouped into fewer lines.

### Fixed

- An anti-malware policy that blocks more than 50 file types showed 50. It now shows how many there are.
- Defender incidents that wait for the client's own answer were left out. They're now listed and counted as open.
- Alerts from Microsoft Purview's insider risk management, Microsoft Sentinel and Defender for Cloud now say where they came
  from. The names fill in after the next nightly collection. Insider risk alerts show less here: open them in Defender for the
  detail.

## [2.27.0] - 2026-12-26

**Over 1,200 specific reports, and an install that takes minutes.** The new report library answers one question at a time, for
one client or all of them. One command, or one form in Azure, takes a new server to the link for your admin account. No client
has to approve anything again.

### Action required

None.

### New Microsoft permissions

None. No client has to approve anything again. Office Sentry reads a little more with the permissions they've already given: see
[What Office Sentry reads](v2/docs/what-office-sentry-reads.md).

### Database upgrade

No.

### Added

- **A report library, with over 1,200 specific reports.** *Report library* in the menu is a second section beside
  *Reports*, for your team. *Reports* still has the pages you'd send to a client. The library answers one question at
  a time: who can search everybody's mail, which leavers still have a licence, which app secrets end this month.
  Search it in your own words, browse 15 categories, or start from a job such as *Someone is leaving* or *A renewal is
  coming*. Nothing new is read from Microsoft. [How it works](v2/docs/report-library.md)
- **Every report in the library has its number**, for one client or all of them, and can be filtered, pinned and
  downloaded. Most can also be emailed or scheduled. If something it needs couldn't be read, or the client doesn't
  have the licence for it, the page says so and never says "none".
- **What's in the library.** People, sign-ins and admin rights, including everybody with admin rights in Entra ID,
  Exchange and Intune listed once each. Security alerts, sharing, sites, Teams and phone numbers. Mailboxes, who can
  open them, forwarding and mail protection. Computers and phones, apps and Copilot. Licences, use and cost by
  department, with the ones that show money kept to your team. Azure. And who changed what: accounts, passwords, admin
  roles, policies, apps and groups, from the directory audit log Office Sentry already keeps.
- **Install with one command.** `install.sh`, attached to every release, takes a new Ubuntu 24.04 server, or any Linux
  server that already has Docker, to the link that creates your admin account. It asks for the address, the timezone
  and whether administrators may install updates from inside the portal, and says which DNS record to add if it's
  missing.
- **Deploy to Azure from one form.** It makes the server, its firewall and a fixed address, and installs Office Sentry
  on it. With no domain of your own, it can use a free name from Azure.
- `setup-link --wait 180` waits for the portal's certificate before it prints the link.
- **Who's in security groups and distribution lists.** *Group membership*, each person's page, a security group's own
  page and *Compare people* now have them beside teams and Microsoft 365 groups. Members are the people added to a
  group itself: someone who's only in a group inside it isn't listed.
- **Single sign-on certificates.** *Apps and consents* lists every app people sign in to through SAML and when its
  certificate runs out, and *Coming up* warns you 90 days before.
- **Cost by department.** *Licences and subscriptions* adds up what the licences people hold cost a month by
  department, with what nobody has on a line of its own. It shows to people who can also open *All users*, and isn't
  in emailed copies.
- **When each password runs out**, in *Authentication methods*, by the policy of the account's domain.
- **More about each account in *All users***: email address, company, office, city, country, employee ID and employee
  type. Choose them under *Columns*. Downloads and emailed copies always have them, including emails you've already
  scheduled. To leave them out, save a view without those columns and send that.
- **Ways into each mailbox.** *Legacy sign-ins* can also show whether a mailbox opens in Outlook, on the web, in phone
  mail apps and through EWS.
- **Exchange's own admin groups.** *Admins and roles* lists who was added to a group such as Discovery Management or
  Recipient Management in Exchange itself. They can do what the group allows, such as search everyone's mailbox,
  without holding any role in Entra ID. Anyone there without MFA, or from outside, is flagged.
- **Sign-ins from unmanaged devices.** *Sign-in activity* lists who signed in on a phone or computer that Intune
  doesn't manage, on what and to which apps. Computers joined to an on-premises domain aren't counted, and clients
  without Intune don't have it.
- **Who can use each app.** *Apps and consents* says whether everyone can sign in to an app or only the people and
  groups it was given to, and who they are.
- **App owners.** *Apps and consents* names the owners of each app registered in the tenant and counts the ones with
  none.
- **Unused Microsoft 365 groups.** *Groups and Teams* lists groups older than 90 days with no activity in the last 90
  days. Where a client hides names in Microsoft's usage reports, it says it can't tell.
- **What members and guests can change in each team.** *Teams channels, guests and apps* shows each team's settings,
  which teams are archived, and which let a guest delete a channel.
- **Mailboxes with limits of their own.** *Mail rules and protection* lists mailboxes that only some people can write
  to, or whose size and recipient limits aren't what most at the client have.
- **Libraries that keep few older versions.** *SharePoint storage* lists document libraries with version history off
  or keeping fewer than 100 versions, where an overwritten or encrypted file may not come back. It needs the
  SharePoint permission from 2.2.

### Changed

- The start-up file for AWS, DigitalOcean, Hetzner and other clouds runs the same installer, and can turn on the
  Update button. Servers already running aren't affected.
- *Group membership* counts security groups and distribution lists too, so its figures go up. "Guests in teams" is now
  "Guests in groups".
- A blocked account in a group that a rule fills is no longer flagged in *Group membership*, since nobody can take it
  out by hand.
- An archived team is no longer counted under *Inactive teams*.
- **The audit log add-on stores less of each event.** It keeps the details its reports use, and only the names of any
  other settings that changed. Its alerts work as before. In *Files and mailbox access*, a change to audit settings
  now shows those other settings as "changed", without their values.

### Fixed

- **SharePoint and OneDrive counts that Microsoft leaves blank.** Files, storage and sharing links showed as 0 when
  Microsoft's usage report left them out. They now say *Not known*, a total says *At least*, and the checks for anyone
  links and full OneDrives no longer pass on a blank. This starts with each client's next collection. A figure already
  stored as 0 can't be told apart.
- **Site storage, recycle bins and Teams activity that Microsoft doesn't give.** When SharePoint didn't say what a
  site or OneDrive uses, it showed as 0, and its recycle bin as empty. It now says *Not known*, and totals say *At
  least*. A team's active people say *Not known* when Microsoft's activity report leaves them blank.
- **Usage that Microsoft doesn't report.** Emails, Teams messages, calls, meetings, Office apps, installs and Copilot
  use showed as 0 when Microsoft's usage reports left the number blank or left the person out. They now say *Not
  known*. No licence is suggested for removal or a cheaper plan because of something the reports don't say, and one
  given in the last 14 days isn't judged yet. Somebody missing from Microsoft's Copilot report isn't counted as an
  unused Copilot licence. Blank numbers show this way from each client's next collection.
- **Mailbox permissions no longer calls every right "Full access".** Exchange can also let somebody change who has
  access, change who owns a mailbox, delete it, or only see who has access. Each now has its own words, on every page
  that shows who can use a mailbox. Somebody who can change access is flagged like somebody who has it, because they
  can give it to themselves.
- **Inbox rules no longer say "All messages" for a rule that only acts on some.** Conditions such as "sent only to
  this mailbox" or "has an attachment" are now described, and so are a rule's exceptions. Anything Office Sentry can't
  describe says so. Findings and risk levels were right and don't change. After the update, a rule with an exception
  shows once in What changed.
- **"Your other clients" no longer matches two different inbox rules** that only looked the same.

### Security

- Office Sentry runs two more read-only Exchange commands, `Get-RoleGroup` and `Get-RoleGroupMember`. They need no new
  permission.

## [2.26.0] - 2026-12-26

**From a new install to the first reports, with a guide beside you.** A pop-up walkthrough takes a new install through setup, for
your own company or for clients you look after. Used for one company, Office Sentry leaves out what's only for several clients.

### Action required

None. Installs already in use see no difference: the guide never opens by itself on them, and the menu stays as it is unless an
administrator changes the new setting.

### New Microsoft permissions

None. No client has to approve anything again.

### Database upgrade

No.

### Added

- **A setup guide for new installs.** Creating the first admin account opens a walkthrough that goes from nothing to the
  first reports. It asks whether Office Sentry is for your own company or for clients you look after, and whether you reach
  those clients through Microsoft partner access (GDAP) or one by one. Then it goes with you to each page and points at
  the button to press. *Finish later* puts it away, and *Walk me through it* on **Get started** opens it again.
- **Office Sentry for one company.** Choose *For our own company* in *Settings → Setup guide*, and with one tenant the menu
  says *Your company*, opens straight on it, and leaves out Costs by client and Projects. Settings leaves out onboarding,
  client groups, standards, the client portal, seats to bill, Autotask and ConnectWise. One that still has something set, such
  as a client who can sign in or a saved connection, stays listed. Pages, PDFs and your team's
  emails then say *your company* (a PDF or shared page says *the company*, as someone outside may read it), and the client
  portal is called the *report portal*. Names from Microsoft 365, notes your team typed and shared evidence never change.
  Spreadsheets and other downloads, some notes on reports, the API and the docs still say *client*. On an install for
  clients, every word stays as it was.
- Nothing is deleted and nobody approves anything again: change the answer back, or add a second tenant, and everything
  is in the menu again.
- **How old each source is, in the API.** A client's summary has a `last_read_at` for each data source: when it was last read
  with success, by night or through the day. `finished_at` hasn't changed: it's when the last full collection ended.

### Changed

- The **Get started** steps follow how you said you'll use Office Sentry: for a partner they open Partner Center's customer
  list.

### Fixed

- AI assistants no longer take data that was read this afternoon for last night's. The client summary they read only gave the
  last full collection.
- On a phone, a finding that names a long email address no longer makes the page scroll sideways.

## [2.25.0] - 2026-12-25

**Decide once for every client, and see what's coming before it arrives.** The lists of work are now three places in the menu,
each saying how much is waiting. *Year plan* and *Microsoft's changes* turn dates into work you can hand on, you can make checks
of your own, and a person's page opens with the answer. This release also holds everything planned for 2.19 to 2.24, which
weren't released by themselves.

### Action required

- **Grades.** Open *See which clients' grades will change* on Today, Clients or Reviews, look at who drops and why, and tell
  those clients first if you like. Then press *Start for every client*. It can't be switched back. Until you do, grades stay as
  they were.
- **Read the next reviews before you approve them.** A client's copy now says when something was left out of it, somebody has to
  decide about each critical or high problem it doesn't show, and some checks look at what really happened. Months you've
  already approved stay as they are.
- **Microsoft's security baseline** shows to clients whose portal has every evidence scheme. To look at it first, open
  *Settings*, *Client portal* before you update, choose *Only those selected* under *Evidence schemes*, and tick the ones they see
  now. The new one stays hidden until you tick it. Clients and groups with a choice of their own have the same setting.
- **Ready for real clients.** Administrators see one line about it on their home page. Open it once and answer the steps it
  can't check, even if you did all of this long ago.
- **Saved answers.** Answers to insurance and supplier forms from more than a year ago are marked until somebody confirms them.
- **Saved views** that filter accepted risks by the person who accepted them need that filter taken off, as said under
  *Changed*.

MFA, managed device and device code checks compare sign-ins read after the update. Until each client's next collection they say
the answer comes from the setting alone, and the new readings for Microsoft's baseline and AI tools show as not read.

### New Microsoft permissions

None. No client has to approve anything again. Permissions they've already approved read a little more: app password policies,
old SharePoint sign-ins, and from Intune its approvals, enrolment notices and the devices with an AI tool. *What Office Sentry
reads* lists it.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.18.0 refuses the upgraded database, so going back means
restoring that copy. All of these are quick, and what you have is kept:

- 104 adds what's planned for Microsoft's changes, 106 the numbers you save for a renewal, and 125 the year plan.
- 105 adds the date a finding last became more severe. Findings that became more severe before the update have no date, so they
  aren't shown as worse.
- 107 adds standard answers, and who last confirmed each saved answer.
- 108 adds reports waiting to be sent once, 109 the backup products you add, and 110 the AI tools you allow.
- 111 adds two columns and an index to the collection runs, for telling Microsoft's faults from one client's.
- 112 adds who looks after an accepted risk, and how each earlier acceptance ended. Risks already accepted stay accepted.
- 118 adds leaving dates, 119 the decisions about what a client's copy leaves out, and 124 those about old findings.
- 121 adds who has a finding in hand. Where *Coming up* and a finding named different people for one job, whoever was handed it
  last keeps it. Both see that on *My work*, and the activity log records it.
- 122 adds one setting, which keeps grades as they are until you start the new rules, and 123 the grades that went out.
- 126 adds the rows kept ready for *Every row*, about 50 MB for 150 clients and left out of backups. The worker fills them after
  the update.
- 127 adds the checks you make and what they find.

113 to 117 and 120 aren't used.

### Added

**Your work and what's coming**

- **How much is waiting, beside each list of work.** The pages of a place in the menu are linked at the top of each, with how
  many are waiting: *My work 28*, *Old findings 40*, *Renewals to prepare 5*, *Projects 12*, *Reviews 9*. The number is the one
  the page gives itself. There's none while some client's figures are being worked out. On a phone the links stay on one line
  that scrolls sideways.
- *My work* says when this month's reviews are given to you, with a link to them.
- *Today* says how many of the jobs handed to you it shows, such as *7 of 28*.
- Each client on *Costs by client* links to its year plan.
- **One job, one owner.** Something on *Coming up* and the finding about the same thing are now one job: a lapsing subscription,
  a nearly full mailbox, an app's last secret, or a domain whose DMARC isn't enforced. Hand it on, set a date, snooze it or mark
  it as in hand on any page, and every page says the same. It's counted once on *My work* and once in Today's total.
- *Costs by client*, *Renewals to prepare*, a client's Findings and the client's own report now say who has a renewal and
  whether it's in hand. Only your team sees it. It's never in a download of a client's report, a client's portal or a client's
  email.
- Whoever owns an accepted risk has its review on *Coming up* and *My work*. Hand the review on and they own the risk.
- A finding can be marked as in hand and given a date from its sheet, as things on *Coming up* already could.
- **Old findings**, under Clients, puts everything that's been open for over 90 days together by check, across every client you
  see, worst and oldest first. Decide once for as many clients as you like: hand them to someone with a date, plan them as a
  project, accept the risk with a reason and a review date, or say they aren't part of your service. A page says how many
  findings at which clients it covers before anything is saved, and you can undo it.
- **Not part of our service** is also on each finding. The finding stays open and counts everywhere as before, such as in the
  grade, Our standard, reviews and insurance answers. Clients aren't told.
- **Microsoft's changes.** One page for everything Microsoft is switching off, by date, across every client you see: the clients
  each change affects, how many people or devices, who on your team has it, and how many clients are planned or finished. A
  client that couldn't be checked is shown as not checked, with why. It's under *Coming up*, with XLSX and CSV downloads.
- **One change, every client.** Open a change to mark each client as planned or finished, and hand it to a colleague. It's then
  on their *My work* until it's finished, however far ahead the date is.
- **A note for each client.** Each change comes with a short, plain note saying what happens, when and what you'll do, with that
  client's own number in it. Edit it, copy it and send it yourself. You can change the wording for every client.
- **Five changes Office Sentry can't look for** are on the plan so nobody forgets to ask: Targeted release, Windows Server 2016,
  Microsoft To Do, SharePoint remote event receivers and Dataverse for Teams.
- **Renewals to prepare.** Each licence renewal in the next 90 days has a page of its own: what's renewing and when, how many
  licences aren't used, who could move to a cheaper one, who was given or lost one lately, how many to renew, and what that
  costs now and would cost at your prices. Change the number, say why, and download a one-page PDF for the client to approve.
  The PDF has no prices. When a price, a date or a count isn't known, the page says so. It's under *Coming up*. It's for people
  who can open *Seats to bill*, and needs no new permission from your clients.
- **Year plan** for each client: laptops to replace, licences that renew, Microsoft's changes, recommended projects and your own
  lines on one page, by quarter. Move a line, type the client's price, and mark what they've agreed. Every line opens the report
  it came from.
- A one-page PDF of the plan for the client, with only the lines and prices you tick. A cost worked out from your own prices
  never reaches it.
- A line with no price says *Not priced*, never £0, and each total says how many lines it leaves out.
- It needs *Seats to bill* and *Tenant and licence reports*, and *Agree seats and record months* to change. Roles that already
  have them get it when you update. No client role can.
- **Copilot Business extra charges.** Between January and March 2027 Microsoft starts switching on pay-as-you-go charges by
  default when a partner buys a new Copilot Business subscription. The Microsoft 365 Copilot report now shows each Copilot
  Business licence, when the newest was bought, and the most the charges could add in a month at Microsoft's standard limit, in
  US dollars. Choose *All clients*, then *Every row*, to see every client to check on one page.
- It's a ceiling, not a bill. Office Sentry can't see the real spending, whether charges are on or whether someone changed the
  limit, so the report links to Cost Management in Microsoft's admin center, where you can.
- The change is also in *Microsoft's changes*, each client's *Microsoft deadlines* report and *Coming up*, with a note to send
  to clients.

**People**

- **Somebody is leaving on Friday.** *Set a leaving date* on a person's page takes their last day, a note for your team and who
  looks after it. They go on Coming up with what they'd leave behind: licences, other mailboxes they can open, devices, teams
  and groups only they own, and people who report to them. They're on that colleague's My work too.
- **A leaver whose account is still open shows up by itself.** The first time the client's accounts are read after the last day,
  Office Sentry checks whether they can still sign in. If they can, they go to *Act now* on Coming up and Today, and
  whoever looks after it gets one email. If the accounts couldn't be read, it says it isn't known.
- Only staff who can open that client's people see who is leaving. Leavers are left out of the weekly emails, reports for
  clients, the office board, the API and AI assistants. Nothing changes in the client's Microsoft 365.
- **Helpdesk**, a home page made for answering the phone. First line starts on it, and so does anyone else whose role has
  nothing on Today. *Who's calling?* finds people as you type, by a first name and part of the client's name, and Enter opens
  the first match. Under it are Microsoft's outages open now, and the people and devices you looked up last. It shows only what
  your role can already open, and works on a phone.
- **Looked up recently.** Helpdesk keeps the last people and devices whose pages you opened, on any computer. Only you see the
  list, it doesn't say when you looked, and *Clear* empties it.
- **One report for everyone at a client.** *Download* on a client's *People* tab gives a PDF with the overall picture, who needs
  attention and why, what to do about each reason, and a line for each person. Above 150 accounts it lists the 100 to look at
  first and says how many it left out. The XLSX always has everybody.
- **Copy a person or a device into a ticket.** *Copy for a ticket*, already on findings, is now on the page of every person,
  device, mailbox, group and site. It copies a short summary: who or what it is, the client, what needs attention, the open
  findings with how to fix them, and when the data was read.
- **Copy a leaver's whole checklist.** *Copy checklist for a ticket* copies every step as a list to tick off. Many ticket
  systems turn it into tick boxes.

  What's copied only has what the person copying can open, and it says so when something was left out.

**Reviews and grades**

- **What's new comes first.** Each review opens with what's new or worse since the client's last report, and says why: new, back
  again, more severe, no longer an accepted risk, or left out of the last report and in this one. Everything that's the same is
  folded into one line you can open.
- **Next client.** Go through your reviews in order without returning to the list. It keeps to the filter and client group
  you're using, and says how many are left.
- **See the quiet ones in the list.** *Reviews* says what's new for each client. *Nothing new* shows the clients that are ready
  and have nothing new, and one button ticks them all so you can approve them together.
- **Decide about what a client won't see.** Before a month's review can be approved, somebody decides about each critical or
  high problem that's missing from the client's copy: put it in, or leave it out and say why. The reason is for your team only.
  Last month's answer is filled in to check and save, and the review asks again if there's more of a problem or it gets more
  serious. Approving many reviews at once leaves out the clients that still need a decision.
- **The client's copy says when something was left out.** The review and its PDFs, the email, the spreadsheet, custom reports,
  and the client's home and Findings pages say "This report leaves out some of what we found. Ask us about it.", without saying
  what. Plans that send by themselves say it too.
- **See whose grade will change before it does.** *See which clients' grades will change* on Today, Clients and Reviews lists
  each client with its grade now, the one it will get and why. Nothing changes for you or your clients until an admin presses
  *Start for every client*.
- **What was done, beside the letter.** One problem can hold a grade where it is all year. So the client's Overview and Grade
  page, their home page, the monthly and quarterly reviews and the email now say how many problems were fixed, which parts of
  the grade got better or worse, and what stands between the client and the next letter. If nothing improved, they say that. A
  client's copy that leaves a problem out says nothing here that gives it away.
- **One sentence for every client.** The Overview, the Grade page, Our standard and the review page open with the same line: the
  grade, what holds it there, and how the client stands against your standard. The Grade page's new *What stands behind it*
  shows how the review, your standard and Secure Score fit with it.
- **What changed at each client, in a sentence.** *What changed* and a client's Overview now say what matters first, such as
  "Sam became a Global Administrator. One account added, one device removed.", with everything else counted at the end. Each
  part opens the changes it counts. PDF, XLSX and CSV downloads have the sentences too.
- **One entry for each person, device or setting.** On a client's *Changes* tab, a new starter's account, licence and laptop are
  one entry with everything that changed under it. *By day* lists the same changes by when they came. Where Microsoft gives no
  exact time, it says which two reads they came between.
- **New or fixed, and why.** New findings about an account, device, group, site or domain that wasn't there before are marked.
  Fixed findings say how: put right, removed, or no longer relevant. *Our work this quarter* adds those up.
- **Every report for all clients says where to look first.** A line names the few clients with most of what's to review, then
  says how many clients have more, fewer or the same number to review as 30 days ago. Each count opens those clients. A new
  *Since* column has every client's own difference, on the page and in downloads.
- **Sentences for the monthly review.** Under the commentary, *What happened* has the month's changes in words for the client,
  with counts and never names. *Add* puts one in your commentary, and *Copy for an email* copies them all.
- **Setting up MFA is a key change**, and so is no longer having it. They're in the monthly review too. Leave out the MFA check
  to leave them out.
- API: `/clients/{client_id}/changes` has `summary`, `on_something_new` for new findings and `how` for fixed ones. A detail
  report's comparison across clients has `to_review_change_30_days`. The assistant connection has them too.
- When a fix covers a group of accounts and one of them looks like an emergency account, the review says so before the
  instruction, not after it: "1 of these looks like an emergency account. Decide about it separately first."
- The review names who has each thing to fix first, and by when, from your Actions. Something nobody has planned says its owner
  is still to be confirmed.
- One line in the review joins its checks to its findings, and says which accepted risks and older findings aren't in either
  count.
- Licence waste is split by reason: unassigned, on disabled accounts and on inactive accounts. It also says when a reason
  couldn't be checked or a licence has no price.
- A month keeps the grade its reports went out with. The history marks it "sent", and shows what the grade would be if it were
  worked out today.
- Before you approve a month, the review screen lists the fixes the client's copy won't mention, because their check was left
  out. Only your team sees it.

**Checks, risks and evidence**

- **Checks of your own.** Filter any report down to the rows that shouldn't be there, choose **Views**, then **Make a check of
  this**. Give it a name, how serious it is, what to do about it and which clients it's for. After every collection each of
  those clients passes, fails or couldn't run, with findings, accepted risks, alerts and a place in your standard.
  - They're marked as your own everywhere, and never change a grade.
  - One never passes on missing data. If the report couldn't be read, or a column it uses has gone, it says it couldn't run.
  - People only see a check if they can open its report at that client. Clients see one only if you share it.
  - They aren't in the monthly review, My work or the API yet.
  - [How they work](v2/docs/own-checks.md)
- **Microsoft's security baseline.** Microsoft now recommends its own list of security settings for every Microsoft 365 plan,
  called Baseline Security Mode. Each client's Evidence page compares them with it, beside Cyber Essentials and CIS. Office
  Sentry reads 16 of the 46 settings and shows each as Met, Partly met or Not met. The other 30 are listed under *Settings not
  read*, with why and where to check them, and never count as met. Download it as PDF, Word, text, XLSX or CSV.
- **Who would be affected.** For each setting that isn't fully on, see who would notice if you switched it on, where the data
  shows it: accounts still using old sign-ins, admins without a passkey, apps that sign in with a password. Names show only to
  people who can open the report they come from.
- **Microsoft's baseline for every client.** Under *Clients*, *Summaries*: how many settings each client meets, and which
  clients meet each setting, with an XLSX download.
- **API:** the evidence scheme `microsoft-baseline`. Every scheme's answer now has `not_read` and `not_applicable`, which are
  empty for the others.
- **Standard answers.** Write what insurance and supplier forms ask about your own service, such as backups, once, and tick the
  clients it's true for. Their forms open with it in place, marked as your standard answer. Tick *Use it for them too* and new
  clients' forms do as well. Nobody is ticked for you. A client's own answer and what Microsoft 365 shows always come first.
  Find it under *Settings → Standard answers*, if you see every client and may work on findings and open security reports.
- **Answers over a year old ask to be checked.** A standard answer isn't used again until somebody confirms it. An answer saved
  for one client stays on the form, marked on the page and in downloads, with a button to confirm it.
- Accepting a critical or high risk now needs someone on your team to look after it and a review date. Only your team sees who
  it is. Risks accepted before this stay accepted, and the client's Findings tab lists those that still need either.
- A finding's history shows every time its risk was accepted: by whom, why, and how it ended. *Change what was agreed* changes
  the reason, owner or review date without undoing it first.
- The Grade page says how many critical and high risks were accepted and set aside. The client's Overview says how many checks
  the grade is from.
- A row in Mailbox auditing says what the organisation's setting and the mailbox's own flag mean together, and opens the mailbox
  before the person.
- In SharePoint storage, *Older versions of files* opens the files with the most.
- A fixed finding says when another with the same name is still open, and links to it.

**Reports**

- **How long it's been like this.** Open a row and it says since when, such as "Not compliant since 3 December 2026 (22 days)",
  from what was read each night. People's, devices', mailboxes' and groups' pages say it too. When it began before your records
  did, it says that and gives no exact day.
- **The 3 days before and after.** A row about something that happened to a person lists what else happened to that account
  around it, in order, and names what couldn't be checked.
- **While it was off.** On Admin activity, turning off a Conditional Access policy or security defaults says for how long, who
  did it, and who signed in meanwhile without MFA or with an old protocol.
- **A year of each Conditional Access policy.** Conditional Access coverage has a strip of the last 12 months beside each
  policy: on, report-only, off, and days that weren't read. Evidence packs have the same for the policies they rest on, so you
  can show an assessor that they were on all year. It's in the PDF, Word, text and XLSX too.
- **What else happened that day.** Select a day on a graph and it lists what stood out in the client's other reports.
- **Whose network an address is on**, such as "a hosting company", beside a sign-in's address and on a person's timeline. The
  list comes with Office Sentry, so no address is sent anywhere.
- All of this shows only what the person reading can open. Clients don't see it, apart from the year in evidence packs they can
  open.
- **Count any table by any of its columns.** The title over a table's chart is now a menu: pick *Operating system* on Managed
  devices and the bars are the systems, with every build of a Windows version in one bar. A table without a chart has *Count by*
  in its *Columns* menu. Each bar opens exactly the rows it counts, and saved views, PDFs and the team default keep the choice.
- **Add a column from another report.** *Columns → Add a column from another report* lists what your other reports know about
  the same people, devices, groups or sites: devices with their owner's department, or people without MFA with their last
  sign-in. It filters, sorts, moves, counts, saves and downloads like the table's own columns, and works in every client's rows,
  scheduled emails and the API (`with=`). Rows are matched on Microsoft's id, never on a name.
- You only see a column from a report you can open on that client. Without that access it's left out and the page says why, and
  an email or a file kept in Report history that has one needs access to both reports.
- **Email this**, on every report and on Findings, sends it once to the client's contacts or your own team, as PDF, Excel or
  both, with the filters and columns you have on the page and a note if you want one.
- **You see it before it goes.** The page shows the email and lets you open the files, and exactly those are sent. If who gets
  it changes meanwhile, you're shown it again. It warns you when it names people, and when the report isn't one that client sees
  in the portal. What the client was sent is in their Report history.
- **AI tools and agents.** A client's page now answers "which AI tools can reach our data?" It lists the AI tools people have
  connected to their work account or have on a managed device, such as ChatGPT, Claude or Otter.ai: who has each, what it can
  reach (email, files, meetings), when it was last used and whether an admin approved it. Every number opens the people or
  devices behind it. Mark a tool as allowed for a client and only the others stay flagged; one that can reach more later is
  flagged again. Marking a tool changes nothing at Microsoft. Tools used in a browser without connecting an account can't be
  seen, and the page says so.
- Compare AI tools across every client, as with any other report.
- **Backup products.** See which backup product each client has connected to Microsoft 365, whether its app is still switched on
  and when it last signed in. Clients with none, or whose product has gone quiet for over 7 days, come first. Download it as a
  PDF, spreadsheet or CSV. Find it under *Clients*, *Summaries*. It shows a product is connected, not that a backup worked or
  can be restored.
- **Add a backup product Office Sentry doesn't know.** AvePoint, Barracuda, ConnectWise (SkyKick), IBM, NetBackup and Alcion are
  recognised. Most other makers don't publish their app's ID, so an app that's named like a backup product is suggested, and one
  click adds it for every client. You can also paste an app ID. Adding needs someone who manages every client.
- **The backup question in the insurance evidence** now says which product is connected and when it last signed in, and fills
  its name into the wording. If the product was switched off or has gone quiet, it says that instead. The answer is still yours
  to give.

**Running Office Sentry**

- **Is it Microsoft, or is it us?** When the same thing stops at most of your clients at once, Office Sentry now says so in one
  message: it's probably Microsoft, not your setup, there's nothing to fix, and which reports still work. It's on Today, the
  office board, System status and the client's own pages. One failing client is still shown as that client's problem.
- **Known problems**: a public list of what's known to be wrong in each version, linked from that message.
- **A report ready to post**: *Settings → Support* writes it for you. It has no client in it and doesn't say how many you have.
  Nothing is sent until you post it yourself.
- **Ready for real clients.** *Settings → System status → Ready for real clients* lists seven steps that keep you safe once your
  clients' data is in Office Sentry: the keys are saved somewhere else, a backup is kept somewhere else, a backup has been
  tried, the server's disk is encrypted, a second person can get in, someone gets the warnings, and something watches the
  server. It starts by saying whether you'd lose anything if the server went today.

  Office Sentry ticks what it can see and takes the tick away when that stops being true. It asks you about the rest. It never
  shows a key, only the command that prints it on the server. You can leave out a step that isn't for you.
- **Keep it off the internet.** A guide with three ways to let only your team open the portal: Tailscale, your own network or
  VPN, or a public server that only answers your addresses. It says exactly what stops working, and what must still be reachable
  for approvals, email and updates ([Keep it off the internet](v2/docs/deploy/private.md)).
- **Settings → Who can reach it** lists what won't work with your setup. It checks where the portal's name points, whether it
  opens, and whether each service Office Sentry needs answers.
- `OFFICESENTRY_REACH` in `.env` says who can open the portal: `internet`, `approvals` or `private`. It's optional, and leaving
  it out changes nothing. With `private`, the message asking a client to approve says their browser won't open the last page and
  that this is expected. With `private` or `approvals`, report emails to clients leave out links they couldn't open.
- **One plain page for the person who decides at a client.** The message you send a new client now starts with a link to a page
  they can read on a phone in two minutes: what Office Sentry is, what it can and can't do, where the information is kept, who
  sees it, how to switch it off and who to ring. It opens without an account and shows nothing collected from the client. The
  steps and every permission are folded away underneath, for their IT person. *See the page they read* on **Send to client**
  shows it to you first.
- *Send to client* says so when the page has nobody for the client to ring. Add a contact under *Settings → Branding*.
- **Consent links (CSV)** has the address of each client's page, for a mail merge.
- **Short tours in the public demo.** The demo's first page offers three: *I own an MSP*, *I fix things* and *I'm checking it's
  safe*. Each is four pages with a few words about each one, and a bar to go on, go back or leave. Only the public demo has
  them.

**The API and assistants**

- The API, the assistant tools and the alert webhook have a new `problem` field: the check's name for when it finds something.
  `title` and `check_title` are unchanged.
- Each headline figure in the API's report answers has a `key`. It stays the same when the words on the page change, so match on
  it rather than on `label`.

### Changed

**The menu and your work**

- **Fewer lists of work in the menu.** The lists of what there is to do are now three places, and every page keeps its address:
  - *Today*: Today, My work, Old findings and What changed. For First line it's *Helpdesk*, with My work and What changed.
  - *Coming up*: Coming up, Renewals to prepare and Microsoft's changes.
  - *Plans and reviews*: Costs by client, Projects and Reviews.
- *Renewals and costs* is now called *Costs by client*. Searching for the old name still finds it.
- The menu keeps the same order for everyone. Your home page's place is marked *Home*, rather than moved to the top.
- New account managers start on *Costs by client*. Nobody's home page changes when you update.
- **"Act now" means now.** It's only for what has stopped working, or stops by tomorrow. Everything else is *This week*, *This
  month* or *Later*, by the days it has left. A mailbox that fills up in 84 days is under *Later*, no longer next to one that's
  full. *Coming up*, Today, the office board and the emails all use these words.
- Today only lists what's to act on now or this week. Nearly full mailboxes are one line there and in the emails, however many
  clients they're at.
- When findings of one check are with different people, Today has a line for each person, so a line never names someone for a
  finding they don't have.
- Something whose finding you accepted as a risk is no longer on *Coming up*. Its review date is.
- *Coming up*'s "8 to 30 days", "31 to 60 days" and "61 to 90 days" are gone from the page, its downloads and the rows of the
  API's `/upcoming`. Links and saved views that used them still open. The API's counts keep their names and still go by the day.
- First line starts on Helpdesk instead of Clients. For someone with nothing on Today, its address now opens Helpdesk instead of
  an empty page.
- *Clear* on the Reports page also forgets the people and devices you looked up.

**Grades and checks**

- **Every critical or high security problem counts in the grade.** Software under known attack or past its support date,
  antivirus switched off, directory sync that stopped, hidden routes to admin and Azure servers open to the internet now count
  when they're critical or high. A client with software under known attack is a D, never an A. A high problem also counts in a
  part that couldn't be graded. If you had clients before this update, this starts when you say so.
- When software or antivirus couldn't be looked at, the grade says so. Something urgent that isn't about security, such as a
  subscription about to lapse, is named beside the letter as not being in it.
- The words on a review come from the letter: E is *Action needed*, D *Needs attention*, C *Some gaps to close*, A and B *In
  good shape*. Accepted risks are named under *In good shape* rather than being a verdict of their own.
- **Checks look at what happened, not only at settings.** If a policy blocks old sign-ins and somebody still signed in that way
  in the last 30 days, the check fails, says both and names who it was. Evidence packs, answers for insurers and auditor links
  say how many, not who. It no longer counts as a pass in your standard, the monthly review or an evidence pack, nor in
  Microsoft's security baseline, and it counts in the grade once you start the new rules for grades. The same goes for MFA for
  everyone and for admins, managed devices, device codes, SMTP AUTH, shared mailbox sign-in, app consent, app registration,
  group creation, guest invitations and personal devices. Sign-ins that were stopped don't count, nor does anything from before
  the setting was in place. When there's no record to compare with, the check says its answer comes from the setting alone, and
  why.
- On a person's page, the OneDrive date now says *Last activity, by anyone*. Microsoft counts other people opening a shared
  file, so it could be later than the day the person last used OneDrive themselves.
- Problems are named as problems. Every check now has a second name for when it finds something, so "Legacy authentication is
  blocked" reads "Old ways of signing in that skip MFA still work" when it isn't. Findings, Today, My work, Our standard,
  reviews, the client portal, tickets, emails, alerts and downloads all use it. Lists of what passed keep the good name.
- Links, saved views and scheduled emails that use a check's old name keep working. Nothing is reported or sent again because of
  the new names.
- A risk that was accepted, then fixed, and comes back is open again until somebody accepts it again. It's handed to whoever
  looked after it. Before, it came back already accepted.
- On a phone, comparisons across clients keep the figures that need attention in view, not only the first two.

**Reviews and what clients read**

- **Nothing goes out that changed after you looked.** If a client's findings, its report plan, who the report goes to, or your
  team's commentary, recommendations or notes changed after you opened the page, approving sends nothing and tells you. Look
  again, then approve.
- What counts as new since the last report is now compared with the last report that showed the client its findings. Before, any
  other scheduled email, such as a weekly licence list, moved that date forward and could hide a new problem.
- The number of new critical and high findings in *Reviews* is replaced by what they are.
- A client's copy is never called *In good shape*, and never says that nothing needs attention, when something more serious than
  anything it shows was left out.
- Leaving a problem out of a client's copy no longer improves the grade on their home page.
- Months that are already approved stay as they were.
- **Clients no longer read which of your staff did something.** The monthly review, custom reports, findings, evidence packs,
  Coming up, and their downloads and emails say your company accepted a risk, wrote a note or gave an answer. The name is the
  one under Branding, or "your IT provider" until you set one. Reviews you've already approved or sent, and links already
  shared, stay as they are.
- Your team still sees who: in a finding's details, beside the answers on an evidence page, and in the activity log.
- *Accepted by* on the Findings page's list, Coming up and evidence downloads have your company's name for your team too,
  because the same copy is what you send. A saved view that filters accepted risks by one person needs that filter taken off.
- Dates you choose on What changed stay chosen when you open Activity history or Timeline from it, and in their downloads.
- The month chart says that its columns are calendar months, while the list of what was fixed starts from the last review, so
  the two can differ.
- Forms and downloads say who last confirmed an answer, as well as who wrote it and when.
- If somebody else changed a client's answer while you had it open, yours no longer replaces it. The page shows you theirs.
- The consent pack PDF opens with the plain page for whoever decides at the client. The steps and permissions follow, starting on page two.
- Clients are told before they approve that your certificate is one key, usually for all your clients, and what someone who
  stole it could open.
- A long company name no longer squeezes the title of a short PDF such as the consent pack or a project proposal.

**Pages about one person or thing**

- **The answer first on a person's page.** The first screen says whether they can sign in and how many things need attention,
  then their last sign-in, MFA and failed sign-ins, what they use, and what changed lately. It fits a phone. The rest is folded
  to a line each that says what's inside, with *Open all* for everything. A device's page works the same way, and says first
  what Intune makes of it.
- **Each problem is listed once** on those two pages. An open finding is on the line that says the same thing, with the day it
  was first seen, instead of in a second list. Risks you've accepted are counted apart. *Copy for a ticket* lists each problem
  once too, with how to fix it.
- Everything on those pages that has nothing in it is one line at the end. Anything that couldn't be read, or only in part, is
  never in that line.
- Links to a part of the page open it, and printing the page prints every part.
- *Open in Microsoft*, *Compare with someone else* and *Leaving?* are under *More* on a person's page.
- **A mailbox's, a group's and a site's page open with the answer**, as a person's and a device's do. A mailbox says how full it
  is, a group whether anyone active owns it, and a site whether anyone with a link, or people outside, can open something on it.
  What's wrong comes next, each problem once with its open finding on the same line. The rest is folded to lines that say what's
  inside, so the pages are less than half as long on a laptop. A link to a part opens it, *Open all* opens everything, and
  printing prints all of it.
- A finding about one shared file names the file on the site's page.
- **A person's PDF is much shorter.** What needs attention, what to do about it and what happened lately come first. Repeated
  admin changes are joined into one line with a count, and a table that's cut says how many rows there were. The XLSX still has
  every row.
- **Everything that needs attention on a person's page says what to do about it.**
- **MFA that isn't asked for everywhere is explained.** Someone can be protected by MFA and still sign in with only a password.
  Their page now says at how many sign-ins Microsoft didn't ask for it.
- **Costs follow access to the licence reports.** What licences cost shows on a person's page, its downloads, the leaver
  checklist and a finding for people who can open *Licences* or *Subscriptions* on that client.

**Reports**

- **Pages open quickly with 150 clients.** Today, Coming up, Checks, Projects, Clients, a report for every client, Client
  settings and long report tables open with their first rows and say how many there are, with *Show more* and *Show all* under
  them. Counts, filters, sorting and downloads still cover every row, and the search box looks through all of them.
- *Copy* on a table takes every row, not only the ones on the page.
- **Every row opens in about a second with 150 clients.** The worker keeps each client's rows ready, for every report but file
  and mailbox activity. If a client's rows are older than its last collection, the page says so and when they're from. After an
  update it says how many clients are still being worked out. Downloads always have the latest.
- **The same name now means the same number.** Figures that shared a name and counted different things have names of their own.
  For example, "Storage used" is now "SharePoint storage used", "OneDrive storage used" or "Storage limit used", and "Without an
  owner" is now "Teams and groups without an owner" or "Lists without an owner". Links to graphs, saved views, history and the
  API's column names carry on as before.
- "MFA not required" in Conditional Access coverage is now "No policy requires MFA", because it doesn't count per-user MFA. MFA
  coverage keeps "MFA not required".
- Secure Score and Users with MFA show one decimal place on every page and PDF. Clients, the office screen and Our work used to
  round them.
- Mail forwarding counts mailboxes, not forwards. A mailbox with two forwards counts once, and the note under the figure says
  how many forwards there are.
- **The weekly digest email puts each client's new findings and changes together,** the most pressing client first. Clients with
  only other changes, and those with nothing new, share a line each.
- In the XLSX and CSV of *What changed* for all clients, the *What changed* column is now the sentence. The areas it used to
  list are in a new column, *Areas*.
- **A client's reports with nothing to show are out of the way.** They're in one closed line at the end of *Change report*, the
  client's Reports tab and the Reports page, which says how many there are and why: the client has no licence for them, or none
  of what they list, such as administrative units or Cloud PCs. Search, links, favourites and saved views still open them. One
  that gets something to show goes back to its place, marked *New* for two weeks.
- A report that couldn't be read, or that waits for the client's approval, keeps its place in those lists and now says *Not
  read* beside its name.
- People at a client see the same line for the reports you show them, without the reasons.
- **A bar in a table's chart opens only its own rows.** With several values chosen, or a limit such as *First 10*, a bar could
  open a different set from the one it counted. Selecting it again goes back to every row.
- **AI agents** is now on the *AI tools and agents* page. Old links, saved views and emailed reports keep working, and the API
  still answers to `agents`; for anything new, use `ai-tools` with `parts=all`.
- For clients with Intune, Installed apps now also reads which devices have an AI tool, and who uses them. It doesn't ask for
  any other app. Devices show as "Not known" until the first collection after the update.

**Running Office Sentry**

- You get one alert when a data source stops at most clients, a reminder once a week and one when it works again, instead of an
  alert for each client. It's part of the system alerts, on *Settings → Alerts*. With those off, you're still told client by
  client.
- An alert that one client's data source failed can come up to three hours later than before, while Office Sentry sees whether
  the same happens to the others.
- *Settings → Backups* no longer says all is well when every copy is on the one server. If you copy the backups somewhere else
  yourself, say so under *Ready for real clients* and the warning goes.
- **The website's front page always matches the demo.** It shows the same clients with the same figures, and says how long ago
  something happened instead of giving a date, because the demo's dates move every night.

### Fixed

- A person's page could suggest a cheaper licence that *Licence right-sizing* deliberately doesn't: for admins, people with a
  device Intune manages, guests, inactive and new accounts, and moves that save nothing. The two now agree.
- A cheaper licence suggestion could read as if it described the licence someone already has.
- A person's page and the *People* list said *Protected* for someone whose MFA isn't the kind a policy asks for. They now say
  *Not the kind required*, as MFA coverage does.
- The monthly review's summary keeps to two pages for more clients. It leaves the names of accounts and items to the full
  review.
- A finding about a guest with a long address keeps its Close button in view, and fits a phone.
- "Can be read again in 5 minutes" becomes *Refresh now* when the time comes, without loading the page again.
- A wide table in a client report can be scrolled with the keyboard on a small screen.
- Checks for every client fits a laptop in the Compact layout.
- Links to the clients part of Microsoft sign-in and AI assistants settings work while those are off.
- An accepted or fixed finding no longer links to a project that isn't on the page.
- On a phone, a line under a report's name no longer starts with a dot.
- Legacy sign-ins says who signed in the old way in the last 30 days, not that they still do: a policy may have blocked it
  since.
- A renewal handed to somebody on *Coming up* still said nobody had it on the client's Findings, so a second person could pick
  it up.
- The grade guide said an E always means an admin without MFA. Directory sync that has stopped is critical too, so it's an E as
  well, and the guide says so. Before, such a client's review said *a critical security gap* beside a D.
- A person's page said "No OneDrive found" when OneDrive hadn't been read, or when the client hides names in its usage reports.
  It now says it isn't known.
- Searching a table under headings, such as Findings, shows the rows that match. It used to show every row under a heading when
  one of them matched.
- *Start here* on a client's Reports tab no longer opens *Laptop protection* or *Laptop replacement plan* for a client without
  Intune, where they're empty. It opens *Devices*, which lists the same computers.
- A mailbox's, a group's and a site's page, and their downloads, no longer say "Nothing needs attention" to a client when a
  check was left out for them. They say nothing stands out in the reports they can open.
- These pages no longer say "Nothing needs attention" on screen when something they look at couldn't be read. What couldn't be
  read, or only in part, is never listed under *Nothing to show*.
- A site with a file found shared outside no longer reads "Inside only" when Microsoft's own count hadn't caught up.
- The list of mailboxes left out people whose inbox rule sends mail outside the organisation. It now counts them, as Mail
  forwarding does, and so does the badge on the mailbox's page.
- MFA coverage and a person's page now flag a guest who holds an admin role and isn't asked for MFA as high. They were listed as
  low, like any other guest.
- The small graph under "Using Copilot" ended on a number of people while the figure was a percentage. Both are percentages now.
- *Coming up*, *Projects* and *My work* now show only the client group you picked, as the pages beside them do, and so do the
  downloads of Coming up and Projects. *My work* says how many of your jobs are at clients outside the group.
- *Software weaknesses* no longer names some software twice, such as "Notepad Plus Plus Notepad++" or "Git-scm Git". A finding
  about one of them carries on under the new name, with its accepted risk, note, owner and ticket.
- *What to do* no longer says to install a weakness's own number, such as "Install CVE-2026-1001", when Microsoft gives that
  instead of an update's name.
- *Site permissions* lists subsites with permissions of their own, including those below another subsite. SharePoint refuses a
  read-only app its own list of them, so every site's were shown as not read. They now come from Microsoft Graph, with the
  permission Office Sentry already has.

## [2.18.0] - 2026-12-25

**One list of your work, reports that open with their answer, and one place to check what you promise and what you pay for.**
*My work* holds everything handed to you, *Our standard* measures every client against the checks you promise, and
*Distributors' bills* compares a bill with the licences your clients really have. Graphs say what moved a figure. This release
also holds everything planned for 2.16 and 2.17, which weren't released by themselves.

### Action required

- If you've saved your own choice of alerts, tick the two new ones under *Settings*, *Alerts*. Clients with their own choice
  need the same.
- Secrets and certificates show after each client's next collection.
- Look at *Admin activity* after updating. A client may have more *Changes to review*, because more approvals that let an app
  act for one person are now listed. No alerts are sent for them.

Some clients' insurance and supplier questionnaire results will change after you update, as said under *Changed*.

### New Microsoft permissions

None. No client has to approve anything again.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.15.0 refuses the upgraded database, so going back means
restoring that copy. All of these are quick, and what you have is kept:

- 94 adds a table for confirmed emergency accounts, and 95 rebuilds the table of client replies so that it can hold a yes or a
  no.
- 97 adds a table for the admin changes you've confirmed, and 98 makes one small change for reading sign-ins through the day.
- 99 adds the day a job should be done by, and what's in hand.
- 100 adds the standards, and 101 the tables for distributors' bills.
- 103 adds one table for first reports, and marks clients that have had a report, or may have had one, so none of them gets a
  starting point.

96 and 102 aren't used.

### Added

**Your work**

- **My work.** Everything handed to you, at every client, on one page until it's done, however old it is and however minor. It
  lists findings, renewals and the rest of *Coming up*, collections that failed, access not granted yet and clients' replies.
  Give a job a day to do it by, and what's past its day comes first. It's in the menu after *Today*.
- **Work by person.** Team leaders, and anyone else who can hand work on, see the same list for each person: how many jobs, at
  how many clients, and how many are past their day. Tick several and hand them to a colleague together to cover someone who's
  off. Work whose holder has left, or can't open the client any more, is listed first, so it isn't forgotten. Everyone sees only
  the clients and reports they can open.
- **Hand things on from Coming up.** Hand a renewal, a full mailbox or anything else there to a colleague, set a day to do it
  by, or mark it as in hand. A new *With* column says who has each one, in the downloads too.

**What you promise and what you pay for**

- **Our standard.** Choose the checks you promise your clients, with a version for each service level, under *Settings → Our
  standards*, and give each one to client groups. A suggestion of 16 checks gets you started. *Clients → Change report → Our
  standard* then shows every client against its own: what's met, what's missing, what slipped in the last 30 days, and where you
  agreed an exception, with who agreed it, why, and when to look at it again. An exception is a risk you accepted on the
  finding, so there's nothing new to fill in. A check that couldn't be read says so and never counts as met. Grades, findings
  and alerts stay as they were ([Our own standard](v2/docs/our-standard.md)).
- **What we promised, in the monthly review.** Switch it on for a standard, or for one client, and the client's review, PDF and
  workbook say which checks you promised and which are met, missing, agreed as exceptions or couldn't be read. It's off until
  you choose it, and doesn't say who agreed an exception or why. You can leave it out of any one month.
- **Check your distributor's bill.** Upload the bill as a CSV, and *Distributors' bills* compares it with the licences each
  client really has. It shows only the differences: licences you pay for that aren't at the client, licences at the client that
  aren't on the bill, and prices that aren't the ones you entered. Each difference has its lines from the bill beside the
  client's own figure. You say once what a name on the bill means, and it's remembered. When two clients or products could fit,
  it asks. It understands part-month charges, credits, a year paid ahead, different currencies and clients who buy from two
  distributors, and it refuses the same bill twice. Only administrators have it until you give it to another role, and clients
  never see it. Bills are kept for 25 months, and you can delete one at any time ([Distributors'
  bills](https://github.com/JackD99/OfficeSentry/blob/v2.31.0/v2/docs/distributor-bills.md)).

**What reports say**

- **The identity and access reports open with the answer**, as Devices, MFA coverage and Secure Score trend do: a sentence or
  two on what matters now and what changed in the last 30 days. "Vikram (Spain) and Mia (France) signed in from a country that's
  new for them." "Dylan still has a licence, access to other people's mailboxes and a device." Every number and name opens
  exactly the rows it's about, and a report with nothing worth saying keeps its description. It covers Sign-in activity, Admins
  and roles, Conditional Access coverage and Conditional Access in practice, Inactive accounts, Risky users, Passwords and
  sign-in methods, Routes to admin, Intune admins, Administrative units, PIM role activations, Trusted organisations and
  locations, New starters, Leavers, Guests and sharing, Outside organisations, Deleted users and groups, Access reviews, Hybrid
  identity, Legacy sign-ins, All users, People to look at first and Azure security and access.
- *MFA coverage* also says how many of the accounts a password alone gets into were really signed in to that way last week, for
  staff who can open *Sign-in activity* too.
- **The device, app, tenant and licence reports open with the answer**, as Devices, MFA coverage and Secure Score trend do.
  - *Licences and subscriptions* says what comes up for renewal next and why the bill moved in the last 90 days: "£27.10 a month
    more than 90 days ago: one more Business Premium and one more Domestic Calling Plan." It uses today's prices for both dates,
    so correcting a price never looks like growth.
  - *Software weaknesses* names the update that closes the most, and says when a device open to a known attack belongs to a
    Global Administrator or somebody who has left.
  - *Security alerts* says when an open alert is about one of them, or how long one has waited for somebody to pick it up.
  - Also Laptop protection, Installed apps, Autopilot and enrolment, Intune policies, Laptop replacement plan, Apps and
    consents, Unused apps, AI agents, Azure backup and updates, Licence waste, Licence right-sizing, Licence features, Microsoft
    365 usage, Copilot, Cloud PCs, Teams phone numbers and calls, Tenant settings, Service health, Data protection, Microsoft
    deadlines and Domain names.
  - A report with nothing worth saying keeps its description. An emailed copy names no person, computer, app, policy or server,
    and clients still see the description.
- **The email, files and Teams reports open with the answer** too: a sentence or two on what matters now and what changed in the
  last 30 days. "Karen has a rule that hides mail about invoices and payments." "Anyone who has the link can change the folder
  Event photos, without signing in." Every number and name opens exactly the rows it's about, a report with nothing worth saying
  keeps its description, and the copies you email name nobody. It covers What email protection stopped, Mail forwarding, Inbox
  rules, mailbox access, shared mailboxes, mailbox size and holds, mail apps, quarantine, automatic replies, distribution lists,
  phones that sync mail, email domains, phishing training, mail protection, mailbox auditing, Shared files, Teams, groups and
  their structure, SharePoint, its sites, permissions and storage, OneDrive, file permissions, and files and mailboxes.

**Graphs**

- **Graphs that say what moved a figure.** Select the small line beside a figure on a report and it opens as a graph. Each
  change names what joined the count and what left it, and why, and opens exactly those rows. If the rows kept for a day don't
  add up to the figure, it says so instead of guessing.
- **What's left to do.** Devices, MFA coverage, Microsoft 365 Copilot, Software weaknesses and SharePoint storage show how much
  is still to do and how that has moved, such as "9 devices still to make compliant, up from 8 on 1 October". The graph is in
  the PDF your team downloads too.
- **Day by day.** Sign-in activity, Admin activity, Mail flow, and Files and mailbox access show their last 30 days. Select a
  day to see what stood out, such as a first sign-in from a new country, and open its rows. A day with no data doesn't look like
  a quiet one.
- **Secure Score** marks the days Microsoft changed how many points there are to get.
- **A date column can be filtered to one day.**
- Clients don't see the graphs, and emailed reports don't have them.

**Following one thing**

- **Follow a person, device, group or site through the reports.** For your team, *Needs attention* on their page now has what
  every report flags about them, each line with the report it comes from. Under it are the reports that were checked and don't
  name them, and those that couldn't be checked. That's what the reports held when they were last read, not an all-clear.
- **Only the one you're following.** A report opened from there shows only that person or thing, with links to the next report
  that names them, back to their page, or to show everyone. PDF, XLSX and CSV downloads hold the same rows.
- **Do your other clients have this too?** The details of an app, a guest, an inbox rule or an outside forwarding address show
  which of your other clients have the same one. A guest's page shows where else they're a guest. Only exact matches count, and
  only at clients and in reports you can open. Client accounts don't see it.
- The lists appear after each client's next collection. At a client with more than 500 accounts, a page says so until then.

**Findings**

- **Group findings by person, device or item.** On a client's Findings page, *Group by* puts everything about one account,
  computer, team, site or domain under one heading, so six findings on one account read as one job. Totals don't change, and
  saved views, the PDF, the workbook and the CSV keep the grouping.
- **One ticket for all of it.** *One ticket* on a heading gives a single text to copy, with every finding and each step of the
  fix once.
- **What one fix closes.** A heading says when one piece of work answers several findings, such as "A security key on this
  account answers 3 of the 6" or "4 loose ends from one person leaving".
- **Also on this computer.** A finding on a device, group, site or domain lists what else is open on it, as one on an account
  already did.
- **Who would notice.** Findings about SMTP AUTH, old sign-in methods, Anyone links, app consent and personal devices say who
  turning the setting off would reach, from the client's own data and with the date it was read. The same line is in the ticket.

**People and devices**

- **Compare two people, for "it works for them but not for me".** On a person's page, *Compare with someone else, or an earlier
  day* shows only what's different between two people at the same client: teams and groups, licences and what they include,
  admin roles, MFA, Conditional Access policies, the mailbox, other mailboxes they can open, devices and apps. People with the
  same job title are listed first.
- **Compare someone with an earlier day, for "it worked last week".** Pick a day to see what's different about them since.
- Both say what's the same and what couldn't be compared. Something that wasn't read is never shown as "No". The page's address
  can be sent to a colleague, and *Copy* puts the comparison in a ticket. It's for your team only, and an earlier day shows only
  what comes from reports they can open.
- *Devices* says why each device isn't compliant: which settings of the compliance policies it fails, such as BitLocker, Secure
  Boot or an old system version. A new table, *Why devices aren't compliant*, counts the devices behind each setting, says what
  puts it right and opens exactly those devices. The *Managed devices meet compliance policies* finding and the device's page
  give the same reasons, and say when a grace period ends.
- *Devices* has the day Intune's management certificate on each device runs out (under Columns). When a device stopped checking
  in and its certificate has run out, the finding and the device's page say it has to be enrolled again.
- *Hybrid identity* lists sync clashes: accounts, groups and contacts whose address Microsoft left out because something else
  already has it.

None of this needs a new permission. Office Sentry makes no extra requests at a client whose devices are all compliant and whose
accounts aren't synced, one for each failing setting plus one otherwise, and three where accounts are synced.

**Admin activity and leavers**

- **"We expected this" on Admin activity.** Record that somebody checked a change, and why. It moves to *Expected changes* with
  why and when, and is no longer counted as one to review. It stays under *All admin changes* and on What changed, and alerts
  and findings are the same as before. Anyone who can accept risks can use it, and taking it back is recorded too. It's kept as
  long as the client's audit log. Nothing changes in the client's Microsoft 365. Your team sees who confirmed it, in the
  change's details. Clients see why, and your company's name rather than a person's, wherever they read it.
- **What was done for a leaver, and when.** A blocked account's page and its sign-off PDF list each step with its date: sign-in
  blocked, password reset, signed out everywhere, licences, admin roles, sign-in methods, computers and phones removed, and the
  mailbox made a shared one. Who did it comes from the client's audit log, for whoever can open Admin activity. It also says how
  long things have been left open.
- The HIPAA evidence pack counts the admin changes worth a second look in the last 30 days, and how many were confirmed.

**Apps and outages**

- **One app, every client.** Type an app's name or paste its app ID and see every client that has it: what it can reach there,
  who it's approved for, when it last signed in, when Office Sentry first saw it, and any secrets and certificates added to it.
  Clients that couldn't be read are listed separately. Download it as a PDF, spreadsheet or CSV. You only see the clients you
  have access to. It's as up to date as each client's last collection. Find it under *Clients*, *Summaries*, or from an app's
  row in *Apps and consents*.
- **Two more alerts about apps.** One when a secret or certificate is added to an app, and one when an app is given an admin
  role or powerful access across the whole organisation. Each change is sent once, with the client, who did it and when. Office
  Sentry replacing its own certificate is left out. Like the other alerts about changes, they usually arrive within the half
  hour where Office Sentry reads through the day, and otherwise after the next collection.
- **More in Apps and consents.** Each app's ID, the dates of secrets and certificates added to it inside the client, and a
  folded list of every other app. Office Sentry keeps the dates and IDs, never the secret itself.
- **Say when it's Microsoft's fault.** An open Microsoft 365 incident now shows as one plain line, such as "Microsoft is having
  trouble delivering mail, since 23 December". It's at the top of Today and the office board, on each affected client's
  Overview, and on a person's page when it's about something they use. One incident at 30 clients is one line that says how many
  and opens to their names. First line see it without opening a report, at the top of Clients, for the clients they're granted.

**Through the day**

- **Sign-ins through the day.** For clients with Entra ID P1, new sign-ins are read about every 15 minutes, not only at night.
  They show in **Activity history** and in *Sign-in history* on a person's page, usually within half an hour. **Sign-in
  activity**, **Conditional Access in practice** and the check on risky sign-ins, with its alert, are worked out again every 4
  hours, or when you press **Refresh now**. Clients set to **Nightly only** stay that way.
- **It slows down by itself.** When Microsoft asks for fewer requests, sign-ins are read every 30 minutes, then every hour, two
  and four, and more often again once it stops. *Settings → Data collection* shows how often they're read, and how many clients
  are read less often.

**A client's first report**

- **A client's first report is a starting point.** It says where things stand today, the three things to do first, and what you
  plan to do about each and by when. Every finding and figure is still in it. The second report shows what has improved: which
  checks now pass, how the first three things went, and each figure then and now.
- **Plan the first three things before it goes.** Pick a month beside each one on the email's preview or on the client's review,
  and the report shows your plan next to the problem.
- **First report** on a client's *Emails* tab. If a client already gets reports another way, or you sent the first one yourself,
  say so there.

**Your clients**

- **Fewer questions for your clients.** The monthly review, its PDF and email and the client's home page now use what the
  client's own reports already say. An app is named with when it was last used. Only devices with no check-in for more than 30
  days are asked about, and only the Global Administrators with no change on record. The app and Global Administrator wording
  only shows for clients whose portal includes *Unused apps* and *Admin activity*, which aren't in the suggested set. Without
  the report, or when something is missing, the request reads as it did before.
- **Confirm an emergency account.** On a client's month-end review, an administrator MFA doesn't cover who looks like the
  emergency account can be confirmed, once. The client then reads that it's left out on purpose, without its name, and isn't
  asked to decide. You can take it back at any time, and the finding stays open.
- **Yes or no from the client's own page.** When all you need is a go-ahead, the client sees **Yes, go ahead** and **No, leave
  it as it is**, with room for a reason. You see who said it, when and what they were asked. After a no, **Accept risk** starts
  with their reason. An answer changes nothing in Microsoft 365, closes no finding and accepts no risk.

**Finding things**

- **Open in Microsoft.** A person's, device's, mailbox's, group's and site's page, a finding and a Conditional Access policy's
  details now link to the same thing in Microsoft's admin centres, in the right client. Where Microsoft has no address for one
  thing, the link opens the nearest page and says what to search for there. It's only a link: you sign in to Microsoft with your
  own access, and Office Sentry still changes nothing. Only your team sees the links, never clients, auditors, PDFs or emails.
- **Search for a person and their client together.** "Alfie Contoso", or "it's Alfie from Contoso", finds the Alfies at Contoso.
- **"Did you mean".** When nothing matches, search offers names spelt almost the same: "Alfie Novak" suggests Alfie Nowak.
  They're kept apart from real matches, and only come from what you can open.
- **Find who has a phone number**, however it's spaced and with or without its country code. This needs *Teams phone numbers* on
  that client and numbers shown in full (*Settings → Data retention*). While numbers are part-hidden, search doesn't look for
  them.

### Changed

**Your work and reports**

- **A renewal you're handed stays yours when its title or date changes,** for example when it isn't renewed in time. Before, it
  went back to nobody. Once it renews, the next renewal starts with nobody.
- **Today keeps things from Coming up apart by who has them.** Two trials with two people are now two lines.
- **Accepting a risk** now says, on the form, that the client can read the reason and your username in their monthly review.
- **Microsoft's outages are read through the day**, about every 15 minutes, instead of only at night. It needs no new
  permission. Clients read at night only stay that way ([How often clients are read](v2/docs/how-often-clients-are-read.md)).
- **Send now on a client's email shows it first.** You see who it goes to, the email and each attached file, which you can open.
  Nothing goes until you press Send now on that page.
- **A first report waits until it's ready.** It isn't emailed, approved or downloaded until your company name is set (*Settings
  › Branding*) and the client's first collection has finished. The client's *Emails* tab says what it's waiting for, and so does
  Today once it should have gone. A scheduled one then goes by itself, once. Reports to clients who have already had one aren't
  held.
- Approving many clients at once leaves out first reports, for you to look at one by one.
- The Reports page says what its total is made of: detail reports, summaries, and the reports that come with optional extras
  such as the audit log add-on or Azure.
- The full search page finds reports, pages and settings too, and gives the same answers as the quick search box, on a phone as
  well.
- Words can be typed in any order, so "Nowak Alfie" works, and accents don't matter.
- AI assistants connected to Office Sentry search the same way.

**Admin activity and sign-ins**

- **Admin activity has one row for each action.** Approving an app used to fill a row for every permission. Now it's one row
  that opens to list them, so the counts are lower for the same changes.
- An app approval that covers one person says who, and more of them are listed under *Changes to review*. A client may have more
  to review after the update. No alerts are sent for them.
- **Sign-ins are brought up to date.** Microsoft fills in some details later, such as how risky a sign-in was. They're now
  filled in on the stored sign-in when it's read again, in the days' totals too. It isn't counted twice.
- **A risky sign-in finding that goes and comes back within 20 hours**, no worse than before, keeps its owner and isn't alerted
  again, as risky users and Defender alerts already do.
- A finding that closes because a link or access reached its end date says so on the finding, in Resolved findings, on the
  timeline and in What changed. It isn't counted as fixed or sent in the "fixed" messages.

**Evidence and reviews**

- **On the cyber insurance form and the supplier questionnaire, a control no longer says Partly when its own answer says No.**
  It says Fail, the stricter of the two, and so does *Insurance evidence* across clients. Some clients' results will change
  after you update. Answers your team saved stay as they are and still decide the result.
- **"Due this week" on Today, the office board and Today by email is only used for what is due this week.** It also counted
  mailboxes that are nearly full and subscriptions that have lapsed, whose dates can be weeks away. Those are now under *Needs
  attention now*, as on *Coming up*, or *Due or needs attention* when there are some of each.
- The *Fixed findings* sheet in the XLSX of *What changed* has a new column, *What was found*, before *Fixed on*.
- **The monthly review no longer lists everything a collection stopped finding as work your team did.** Actions you marked done
  are under *What we did*. What is no longer found in Microsoft 365 is listed separately, with how many the same check still
  finds.
- *MFA coverage* starts with *Users with MFA*, the same figure the monthly review and the client list show.
- A grade of A says when it rests on accepted risks or on checks that couldn't run. A change of grade names both letters:
  "Dropped from D to E in November".
- The monthly review says apart which checks don't apply to a client and which are missing data.

**Client portal and support**

- Five more requests in the client portal are written for the client instead of your team: ways to become an administrator,
  passkeys for administrators, account syncing that has stopped, sign-ins from unmanaged devices, and rules for each kind of
  device.
- A support package made without client identifiers leaves out the details of more activity log entries. Tick the box to include
  them.

### Fixed

- The preview of a client's email, and their review page, now say when your company name is missing, with a link to add it.
  Before, reports went out as "Prepared by Office Sentry" without a word.
- A monthly review opened during a client's first collection says it's still being read, instead of looking finished.
- Search finds *Over time* and *Our work this quarter*, and a settings page when you add the word "settings" ("backup
  settings").
- Press ? on *Something's wrong* to see the keyboard shortcuts, as on every other page.
- The sentence at the top of *MFA coverage* counted an account that isn't asked for MFA among those that are. "12 of the 54
  accounts haven't set it up" now says "12 of the other 53".
- *Shared files*, its checks and the other pages that count shared files (OneDrive, a site's page, Copilot readiness, outside
  organisations, leavers) stop listing a link, or somebody's access, once its end date has passed. Before, it stayed until the
  file changed or the library was walked again, up to 30 days later.
- *People outside can only view shared files* no longer flags somebody whose access has already ended.
- The month charts in the monthly review and the quarterly report add up to the lists beside them when a check is left out of a
  client's copy.
- **Laptop health no longer fails with "No OData route exists".** Microsoft documents two addresses that Intune refuses. The
  threats Defender found are now read for each computer, and Windows 11 readiness from the address Intune answers.
- When Microsoft doesn't offer one of them, *Laptop protection* and *Laptop replacement plan* say it isn't known and where to
  look, and the collection isn't marked as partial every night.
- *Laptop protection* says when threats couldn't be read for some computers, instead of leaving out the ones it did find.
- *Data collection* explains this error in a plain sentence, with Microsoft's own message under it.
- **Shared files no longer reads as clean when the scan covered little or nothing.** It says how many libraries and OneDrives it
  asked, and how many weren't read. On a night when nothing changed it said "0 files".
- **A leaver's mailbox on litigation hold or with an archive is no longer said to need no licence.**
- When Microsoft returns no mailbox sizes, the mailbox reports say so, instead of "no mailboxes" or "no mailbox grew".
- A client nothing has been collected for no longer reads as one whose collection has started.
- The sheet, ticket and email for an accepted or resolved finding say so, and an old finding that couldn't be checked again says
  when it was last seen.
- *To review* and *in 30 days* counts now match the rows they open, with a filter on too.
- *SharePoint storage* as it was on a past day no longer draws the days after it.
- **On a phone, *Renewals and expiry* now shows the renewal date.** It was folded away behind *More details*, under a note
  saying "Renew it before this date".
- **On a phone, a finding opened from Today now opens at the finding**, not at the top of the client's Findings page. So do
  links in Today by email.
- *Reviews* said "Nothing flagged" beside a client with a new high finding. It now says "Nothing else".
- *What changed* and *Today* now say what a fixed finding had found, rather than the check's name. A closed route to admin
  rights says so, instead of only giving its reference.
- *What changed* names one start date throughout, and says so when some of the data for that day was collected earlier.
- A person's page said "Last successful sign-in: None recorded" when Microsoft hadn't sent that date. It now says it isn't
  known.
- **File and folder permissions: *People outside with access* and the line showing its history now agree.** The history went on
  counting people whose link had ended. It starts again with this release, so the line comes back after a few nights.
- The month-end review says when a client is still asked about an emergency account you've confirmed, and why.
- Closing a ticket for a person, device or item goes back to where it was opened, whatever the findings are grouped by.

### Security

- Without Docker on Linux (`officesentry serve`), the portal only goes by the address that was asked for, not by headers a proxy
  passes on.

## [2.15.0] - 2026-12-25

**Alerts and tickets can now arrive during the day**, because Office Sentry reads security data about every 15 minutes as well
as every night. Three reports also open with their answer, and every report says when it was last read, with a button to read it
again.

### Action required

- **Security data is now read through the day as well as every night, for every client.** Admin changes, risky users, risk
  detections and Defender alerts are read about every 15 minutes, with the permissions Office Sentry already has. Your clients
  don't need to approve anything. Expect alerts and tickets during the day that used to arrive the next morning. **To go back to
  nightly only**, open *Settings → Data collection*, choose **Nightly only** and save. For one client, use its *Settings →
  Defaults and overrides*.

### New Microsoft permissions

None. No client has to approve anything again.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.14.0 refuses the upgraded database, so going back means
restoring that copy. Migration 92 adds four columns to the findings and four small tables, and 93 adds four small tables and two
columns. Both take a moment, whatever the size of the database. Sign-in history takes more room from now on, as said under
*Changed*.

### Added

**Through the day**

- **Security data through the day.** A new risky user, Defender alert or risky admin change shows and alerts usually within half
  an hour, instead of the next morning. *Settings → Data collection* shows how often your clients are read and how many requests
  that takes. Each problem alerts once, whether the day or the night finds it, and a read that fails or is cut short changes
  nothing. History, trends and What changed still compare one night with another ([How often clients are
  read](v2/docs/how-often-clients-are-read.md)).
- **Last read, on every report.** Under its name, each report says how long ago its data was last read, by night or by day, and
  how old the oldest part is when some of it is older.
- **Refresh now, beside it.** It reads that report's data again and shows the new report when it's done. People with *Refresh
  data* see it, on the clients and reports they can open. Each kind of data can be read again after 5 minutes, or after an hour
  when it takes many requests ([How often clients are
  read](v2/docs/how-often-clients-are-read.md#see-when-a-report-was-last-read-and-read-it-again)).

**What reports say**

- **Three reports open with their answer.** *Devices*, *MFA coverage* and *Secure Score trend* say what matters now and what
  changed in the last 30 days, in a sentence or two where their description was. Every number opens exactly the rows it counts.
  The PDF, workbook, emails, API and assistants have it too. A file with rows filtered out or a column hidden has the
  description instead. An emailed copy names nobody, and clients still see the description.
- **Why Secure Score moved.** The answer gives the reason when the controls add up to it: points gained or lost, more computers
  to count, or controls Microsoft started or stopped counting. *Changes in the last 30 days* says which happened to each
  control, with its points then and now, and how many computers have it in place.
- **Who and Since, in each table's Filter.** On those three reports, a table can keep to Global Administrators or people who
  have left, and to rows that are new, fixed or changed in the last 30 days. What a cell said then is struck out beside what it
  says now. *Who* shows only to people who can open *Admins and roles* or *Leavers* on that client.
- **Sign-in activity says whether anyone had been there before.** Beside each sign-in from an unusual country, *Seen before*
  says that it's the first time for anyone at the client, the first time for that person, or when they were last there. First
  times come first. It says how far back the record goes, and is blank in a client's first month.
- **A person's Timeline has five more kinds of event**: risk detections, dangerous links clicked, phishing and malware
  quarantined, security alerts and phishing tests. Each shows only to someone who can open its report.

**Checks and deadlines**

- *Microsoft deadlines* and *Coming up* warn about OneDrives that Microsoft gave 1 TB by mistake. During January 2027 it puts
  them back to what each person's plan allows, between 2 GB and 100 GB, and a OneDrive over its limit becomes read-only. The
  report says how many people are over or close to the new limit, and what to do. Anyone who can open the file reports also sees
  who they are and by how much. Emails only say how many. Frontline staff who also have Copilot or Clipchamp are the likeliest.
- **A check for device code sign-in.** *Signing in with a device code is blocked* looks for a Conditional Access policy that
  stops it for everyone. Attackers send people a code and ask them to type it on Microsoft's real page, which gets past MFA.
  Clients without the policy get one medium finding the first night after you update. Nobody is alerted about it then, and it
  doesn't count towards a grade. Clients without Entra ID P1, or on Security Defaults, aren't checked, because neither can block
  it. Office Sentry's own set-up uses a device code in your own tenant, and the check's advice says what to leave out.
- **People to look at first gives three more reasons:** an inbox rule that hides mail, signing in with only a password through
  an old mail app, and owning a group or app that leads to admin rights. The last one shows only to somebody who can open
  *Routes to admin* and the reports it draws on, and it's never in an emailed copy.
- **Tenant settings says whether people can approve apps Microsoft thinks are risky.** If they can, *Users can't consent to apps
  on their own* fails.
- **Passwords and sign-in methods says when the prompt to set up MFA can be skipped for ever.**
- **Laptop protection has a *Full scan overdue* column,** under *Columns*. It isn't counted as a problem: Microsoft recommends
  quick scans.

**History**

- **More is kept about each sign-in.** Microsoft deletes it after 30 days: the session it belongs to, the device and whether
  it's managed and compliant, the browser, the network provider, and how the person signed in. It's kept as long as the sign-in
  is. Sign-ins already stored are read again over the first nights, as far back as Microsoft still has them. No page shows it
  yet.
- **Admin changes keep Microsoft's ID** for the person who made the change and for what was changed, so a renamed account can
  still be recognised.
- **Every time a finding opens and closes is kept**, not only the last, with whether it was put right, went away with the
  account or device, or no longer applies. Times from before this version aren't known. The *Resolved findings* period in *Data
  retention* covers the earlier times too.
- **Which Secure Score controls changed on each day is kept.** The first collection goes back 90 days, which is all Microsoft
  has. It's kept as long as the daily history.
- **Each device keeps who set it up in Entra ID** (up to 20 people): their ID, sign-in name and nothing else. No page shows it
  yet.

**Website**

- Website guides to where every Microsoft 365 report is, finding inactive users, who has access to every mailbox, and what's
  shared outside in SharePoint and OneDrive. Each has the free way by hand first.

### Changed

**Figures and dates**

- **One period everywhere: 30 days.** A client's Overview, the Clients page, the monthly review and emails counted back 4 weeks,
  and What changed 30 days. All now count 30 days, so figures from those pages can differ a little from last month's. API fields
  named `_4_weeks` keep their names and cover 30 days.
- Office Sentry also keeps Microsoft's ID for the person who uses each Intune device, so a renamed person keeps their devices.
  No new permission.
- **A person's Timeline is oldest first**, so it reads as what happened. It lists what it looked at and what hasn't been read
  for that client.
- **A change that only a nightly read noticed is dated between two reads**, such as "Between 22 and 23 Dec 2026", instead of by
  the day it was noticed.
- **A person's page opens faster at a large client**: their sign-ins and admin changes are found without reading everyone's.
- A report no longer says "Data from" beside the client's name, because its own time is under the report's name. Findings,
  evidence and PDFs give the time of the latest read by day, where there was one.
- **Insurance evidence across clients now says what each client's own insurance form says.** The two judged some questions
  differently. MFA for everyone, for example, was "Not in place" on one and "Pass" on the other when it was required of everyone
  but some people hadn't set it up. The question is whether MFA is required, so both now go by that. Anyone who still has to set
  it up is listed on the form as evidence. Answers your team saved on a client's form now count on the page across clients too.
  Some clients' totals will change after you update.
- **Seats to bill:** when what's agreed is changed after a month was recorded, the client's page says so and compares the
  recorded count with what's agreed now. The recorded month itself stays as it was.

**Emails and alerts**

- **The weekly email to your team names each new finding first,** then the check it's from. It used to show only the check's
  name, which says how things should be, so a sync that had stopped read "Directory sync is running".
- **A new client's first read isn't counted as new** in the weekly email, on Today, or in the month-end list. The client has one
  line instead, such as "First read on 18 Dec 2026, 9 high findings". The email's spreadsheet has a *First read* column.
- On the *Office board*, a client whose first data arrived less than a day ago says "New client", because nothing it has is new
  yet.
- Office Sentry now keeps to Microsoft's limit on directory requests across all your clients together, and to its lower limit on
  Conditional Access.
- A risky user, a Defender alert or a changed domain sign-in setting that clears and comes back within 20 hours, no worse than
  before, stays the same finding. It keeps its owner and snooze, and isn't alerted again.

**What's kept**

- **Sign-in history takes about twice the room**, about 110 bytes more for each sign-in. A client with 2,000 people who each
  sign in five times a day takes about 200 MB more at the default 180 days.
- The activity log records a report as downloaded once its file has been made. Before, a PDF that was still waiting its turn, or
  that couldn't be made, was recorded too.
- In a support package, prospects read `[prospect]`, as clients read `[client 3]`.

**What clients read before they approve**

- What clients read before they approve now says plainly what Microsoft's permissions would allow. `Sites.Read.All` would let an
  app open every file in SharePoint and OneDrive, and the Global Reader role would let it open email held in quarantine. Office
  Sentry needs them to list files and read mailbox settings, and never opens either. The approval PDFs and messages, *What
  Office Sentry reads*, the security page and the website all say so. No permission has changed, and clients don't need to
  approve anything again.
- The approval PDF and message explain that two permissions are called "Manage Exchange As Application", and that Office Sentry
  only reads with them.
- The audit log add-on's list of what isn't kept now says that Microsoft's log includes people's own reading and some email
  subjects, and that Office Sentry throws them away.
- The website's example client, the example reports and the pictures beside them now come from the public demo, so the figures
  are the same in all of them.

**Website**

- The website's comparisons with CIPP, AdminDroid and Microsoft's admin centres were checked again and brought up to date,
  including CIPP's newer reports and history.
- The website says which Microsoft 365 reporting tools are free, and its pages have clearer titles in search results.

### Fixed

- **Permissions given to an app without the consent page.** Admin activity named Microsoft Graph instead of the app when a
  script gave it a delegated permission, and didn't put a powerful one for the whole organisation under *Changes to review*. It
  does now.
- **Secrets and certificates added as an app is made** weren't listed. They're now under *Changes to review*, like those added
  later.
- Both also apply to changes Office Sentry already keeps, so a client may have more to review after the update. No alerts are
  sent for them.
- Admin activity recognises Office Sentry's own app by its ID.
- **Emails to a client's contact and tickets had a title that said nothing was wrong.** *Email the contact*, *Copy for a ticket*
  and the tickets Office Sentry makes in your PSA led with the check's name, such as "No accounts are at risk", about an account
  that was at risk. They now lead with what was found, and name the check after it. So do *What changed*, the timeline, accepted
  risks on *Coming up*, *Today* by email, and the open findings on the pages for people, mailboxes, groups and sites.
- **Critical and high findings handed to you dropped off Today after a week or so.** They now stay under *Handed to you* until
  they're fixed, accepted as a risk or handed to someone else.
- An alert for a new finding that every destination refused, such as a webhook that was down for a moment, is now tried again
  for three days. Until now it was tried once.
- Alerts that came up during a lockdown, or while alerts are paused after a restore, were lost. Now they wait, and go once when
  you lift it: new findings, a data source that stopped or started working, and a certificate about to expire. What's been put
  right in the meantime isn't sent.
- A new-findings alert that waits when you restore a backup is kept.
- After restoring a backup, a risky change you were already alerted to isn't alerted again.
- **Azure on a page said "None set" for a budget Azure had only just been given.** It now says Azure hasn't worked out the
  spending yet. Yearly and quarterly budgets are named as what they are.
- **A person's page said Microsoft doesn't record who uses each device** at clients without Intune. It's Office Sentry that
  doesn't read it, and the page now says so.
- *What Office Sentry reads* said the app had no permission to read the contents of files, and that it couldn't open a
  quarantined message. Microsoft's permissions allow both, although Office Sentry has never done either.
- Without a company name under *Settings → Branding*, approval PDFs said "Office Sentry uses Office Sentry" and report emails
  ended "Sent by Office Sentry with Office Sentry". They now say "Your IT provider" and "Sent by Office Sentry".
- Downloading a prospect check's PDF is now recorded in the activity log, with the domain it's about.
- Opened from its own address, a long PDF that had to wait still said it was waiting after the download had started. The page
  now says the PDF is ready, and it no longer shows a large "503".
- The status text for a PDF fits on one line on a phone, and stays until every PDF asked for on the page has started
  downloading.
- Tables in half-width cards, such as **What's agreed** on Seats to bill, no longer run over the edge of the card.
- A long sign-in name no longer makes the account button wider than the Compact menu, or run over **Settings** in Modern. It's
  shortened, with the full name on hover.

### Security

- The nightly check on Office Sentry's own Microsoft app now reads each certificate on the app to tell which are Office
  Sentry's, and says so when Microsoft doesn't give one.

## [2.14.0] - 2026-12-24

**Some scheduled emails stop going to some people when you update**, because Office Sentry now checks who may still get each
one. This release also makes reports easier to find, opens what you select, and tells you when something new turns up on a list.

### Action required

1. **Look at who is left out of emails, soon after updating.** Open *Email reports* or *Today*: they list who no longer gets
   which email, and why. For each you can give them access, remove the address, or keep sending. An email that has already gone
   isn't sent to them later.
2. **Check your contacts for leavers by hand too.** An account you deleted before updating is only found when its username was
   the email address. Somebody who signed in as `sam` still gets emails at `sam@example.com` until you remove the address.
3. **If you send evidence packs**, look at them after updating. Antivirus and supported software are now answered from the data,
   so an answer that showed *Your evidence* can show *Fail*. For clients to have the full pack, choose *Laptop protection* and
   *Software weaknesses* for them in *Client portal*.

### New Microsoft permissions

None. No client has to approve anything again.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.13.0 refuses the upgraded database, so going back means
restoring that copy. Migrations 90 and 91 add what the new emails and the emptied Hudu and IT Glue records need. Both are
instant, and nothing you've collected changes. 89 isn't used.

### Added

**Emails**

- **Saved views by email only when there's something new.** Filter a list, such as guests or files shared outside, save the
  view, and choose *Only when there's something new* when you schedule it. You hear when a row is added, with its name in the
  email and the whole list attached, new rows first. It can check every weekday.
  - The first email only says how many rows there are now. After that a quiet list sends nothing, and *Email reports* shows when
    it was last checked.
  - When Microsoft doesn't answer, nothing is called new and nothing is lost. Your team is told once if a list can't be checked
    for over 3 days.
  - It works for one client, or for every client or one group in one email to your team.
  - It isn't offered for tables of settings, totals or events, views of the first few rows, or lists of over 10,000 rows for one
    client. A list of findings goes to a client's contacts or to your team, not both. Your team's isn't kept in *Report
    history*, which the client can open.

**Pages**

- A page for each device, opened from its name anywhere in Office Sentry: who uses it, whether it's compliant and encrypted,
  whether its recovery key and local admin password are saved, its updates, antivirus and known weaknesses, its open findings
  and what changed. It downloads as PDF and XLSX.
- Selecting a row of a report opens what the row is about. A person, device, mailbox, group or site opens its page. Anything
  else, such as a dangerous link somebody clicked, opens its own details, with what it means, related rows and a button to the
  person or device it names.
- An account's page has what the newer reports say about that person: why they're one of the people to look at first, what a new
  starter still needs, a route to admin rights, the protection and known weaknesses on their computers, and what a report-only
  policy would do to them. Each part is only there for people who can open its report.
- A new starter's page has a one-page PDF of what's left to set up.

**Finding a report**

- **Search for a report with a whole question.** "who hasn't used their licence" finds *Licence waste*, and "which computers
  need replacing" finds *Laptop replacement plan*. When no report has every word you typed, the Reports page and a client's
  Reports tab show the closest ones and say so.
- The Reports page has *By question* beside *All reports*: what you want to know, such as *Has a leaver lost all access?*, with
  the reports that answer it, best first.
- Two questions on the Reports page: *Who has admin rights?* and *Is it Microsoft, or is it us?*

**Checks and deadlines**

- **Six new checks**, from data Office Sentry already collects. What they find is on Today, Findings, the monthly review, alerts
  and tickets, like any other finding:
  - Antivirus is on, up to date and scanning on Windows computers.
  - No software has a known attack and an update waiting.
  - No software is past its support date.
  - No data loss policy is left in test mode.
  - Every Azure server is backed up.
  - No Azure server has remote control or a database open to the internet.
- **Microsoft's dates are in *Coming up***, such as the end of sending email with only a password, for the clients each one
  affects. Before, only the end of text and voice codes was.

**Setup, backups and recovery**

- A new client's checklist goes on past Microsoft's approval, with what's left in your own tools: its ticket company, its Hudu
  or IT Glue record, agreed seats and domain lookups. Only the tools you use are listed, and each can be marked as not needed
  for a client.
- *Client settings* can show only the clients with something left to set up.
- Offboarding lists what to stop in your own tools.
- **Back up now asks where to** once cloud storage is connected: the server and the cloud, the server only, or just sending the
  newest backup that isn't in the cloud yet. A backup made for the server only stays there until somebody sends it, and the list
  of copies says so. Scheduled backups always go to the cloud. Without cloud storage it's still one plain button.
- **Test the newest cloud copy** whenever you like, with a button on Settings > Backups. It's the same test that runs every
  week.
- **A key code for each recovery key**, in the note you save and on Settings > Backups, so you can see that your note is for the
  key in use. Notes saved before 2.14 don't have it: check those with *Check I still have it*.
- While the first cloud copy waits its day, the Backups page shows the command that sends it now, with a copy button.
- After a break-in, an account's *Still in place* list (*Settings › Something's wrong*) includes the clients whose company it
  changed in Autotask, ConnectWise PSA or HaloPSA, since that decides where their tickets go.

### Changed

**Who gets an email**

- **Some scheduled emails stop going to some people when you update.** Each time an email goes, Office Sentry now checks who may
  still get it. An address is left out when its account is disabled or deleted, or can't open everything the email sends. An
  email across all your clients needs an account that can see all of them, so somebody with 40 of your 200 clients who gets the
  weekly digest no longer will. This covers client reports, report plans, the digest, *Coming up*, *Today's ledger*, saved
  views, new findings and changes.
  - After updating, open *Email reports* or *Today*: they list who is left out of which emails, and why. For each you can give
    them access, remove the address, or keep sending. *Keep sending* needs *Settings* and your password, and goes in the
    activity log.
  - **Look at that list soon after updating.** An email that has already gone isn't sent later to somebody you give access or
    keep on. They get the next one.
  - **Check your contacts for leavers by hand too.** An account you deleted before updating is only found when its username was
    the email address. A leaver who signed in as `sam` still gets emails at `sam@example.com` until you remove the address.
  - An address with no account, such as a shared mailbox, still gets everything. So do your clients' own contacts, unless their
    account was disabled or deleted, or had that client and lost it. A client's person whose portal account you deleted earlier
    is on the list too, and *Keep sending* puts that right.
  - An address somebody set for their own alerts never decides this. Only a username or Microsoft sign-in name does.
  - The delivery history says who was left out each time. If nobody is left, the email shows as failed.
- **Deleting a client group pauses the emails that cover it**, until you choose who they cover. Before, they went on to cover
  every client.
- Disabling or deleting an account offers to remove its address from the contacts.

**Reports**

- **Reports are in 14 short groups with plain names**, such as *Sign-in and MFA*, *Admin rights*, *Mailboxes* and *Licences and
  usage*, instead of five long ones. They're the same on the Reports page, a client's Reports tab, the *Change report* menu,
  *What changed*, the email and report plan forms and the client portal's settings.
- **The Reports page is a compact list** that fits about one screen, instead of a block for each report. Point at a report, or
  move to it with the keyboard, to see what it shows. On a phone each group opens and closes.
- Favourites, recently viewed reports, custom reports and saved views take a line each at the top of the Reports page.
- A report the client's licences don't cover keeps its place in the list, with a small lock. Its description says which licence
  it needs.
- Who can open which report hasn't changed. Roles still go by the same five areas, and each one now says which reports it
  covers. Report addresses, favourites, saved views, client portal choices and the API are as they were.
- **Five reports are now on the page of the report they belong to**, so there are fewer to choose between. *Conditional Access
  session controls* and *Conditional Access change history* are on *Conditional Access coverage*, *Risk detections* is on *Risky
  users*, *Mailbox size trend* is on *Mailbox size*, and *Message centre revision history* is on *Service health*. Every table
  and figure is still there, further down the page, and the page's download buttons have them too.
- Old links, bookmarks, saved views, favourites, team defaults, scheduled emails, report plans, custom reports and API names
  keep working. An email, and a file link you kept, gives the same tables it did. A client who could see only one of two joined
  reports still sees only that one.
- Comparing clients keeps a view for each part, with buttons to switch between them.
- **The questions on the Reports page list their reports best first**, in one list. *Has a leaver lost all access?* starts with
  *Leavers, fully closed*, and *Was this account compromised?* with *People to look at first*. Every report now answers at least
  one question.
- The activity log names the parts that were in a downloaded file.
- In the API, a report's answer is the same as before, and lists its parts under `parts`. Add `parts=all` to have them in the
  same answer. The five old names still answer on their own and stay in the lists of reports, where `part_of` names the report
  each is part of. 3.0 doesn't promise the old names. See `docs/api.md`.

**Evidence packs**

- **Evidence packs answer from the data on antivirus, supported software and updates**, instead of leaving a blank to fill in.
  This is in Cyber Essentials, the insurance and supplier packs, UK GDPR, ISO 27001, SOC 2, HIPAA and the Essential Eight.
  - Microsoft Defender Antivirus off or out of date on a Windows computer in Intune is a gap, with how many computers and what
    to do.
  - So is an application past its support date, by name.
  - Updates waiting for a critical or high-risk weakness are listed beside the question about 14 days. Office Sentry still can't
    see when an update was installed, so it doesn't answer that one for you.
  - When all is well on the devices it can see, the text says so with the numbers, and leaves phones, Macs, servers and licences
    for you to complete. It's only a Yes when there is nothing else to ask about.
- **Look at your packs after updating**: a certification that showed *Your evidence* for antivirus or supported software can now
  show *Fail*. An answer you wrote yourself stays, and says so if the data disagrees. Packs already sent and auditor links don't
  change.
- **For clients to have the full pack, choose *Laptop protection* and *Software weaknesses* for them** in Client portal. Both
  are off on the list a new install starts with. Clients set to **All** reports already have them.
  - Without them, the client's own copy of a pack, and one you email them, leaves those answers out. It says so whether or not
    there's a problem, and never says that everything passes.
  - An auditor link always has the full pack. The Share page tells you when the client's own copy leaves something out.
  - While it does, the client's people don't see files made for an auditor in Report history, including those from before 2.14.
    Nothing is deleted, and your team still sees them.

**Selecting things**

- On the page of a person, device, mailbox, group or site, each key figure and each line under *Needs attention* goes to the
  part of the page it's about, and each open finding opens that finding.
- Rows only light up under the pointer when selecting them opens something.
- Searching for a device opens its own page.
- Selecting a figure above *People*, *Mailboxes*, *Groups and teams* or *Sites* shows only the ones it counts. Selecting it
  again shows them all.
- On a client's *What changed*, a change opens its row in the report it came from, as it was at the start of the period if it
  has gone since. Each finding opens that finding, and each key figure its report.
- What pulls a client's grade down opens the finding behind it.
- A computer on *Seats to bill* opens its page.
- *Operating systems* on the Devices report opens the devices each line counts.
- The figures at the top of a client's grade, *Email reports*, a client's emails, *Our work* and *Over time* go to the part of
  the page they sum up.

**Checks and collections**

- **Updating doesn't send alerts or make tickets for problems a client already had.** The first look at each client is quiet.
  The software and Azure checks also start quietly at a client you add, or approve access for, later. Anything new after that
  alerts as usual.
- The new checks don't count towards a client's grade. A check that has nothing recent to go on says it isn't checked, never
  that all is well.
- A client's own people only see one of the new checks if you've chosen the report behind it for them. The monthly review and
  the alert email tell your team what was left out.
- The check list in the docs names more of the data each check reads.
- **Some collections will show *Partial* where they used to show *Succeeded*.** Nothing new is wrong. When Microsoft didn't
  answer for a few groups, teams, sites or apps, the collection used to say it had succeeded although they were missing. It now
  says *Partial*, with how many are missing, so the status is more accurate. You needn't do anything: the next collection asks
  for them again.
- Alerts about Office Sentry itself, such as a failed backup, and reminders about certificates that expire no longer go to team
  contacts whose account is disabled or deleted. The delivery history says who was left out, and System status says so when
  nobody is left to get them.
- *Software weaknesses* says how many different weaknesses have a known attack, next to the count for every device: "107 of
  them, 4 different ones".
- When Microsoft Defender is off on most of a client's computers, they stay one finding until it's off on fewer than a tenth of
  them. Before, falling just under half gave every one of them a finding, and an alert, of its own.
- **Copilot's *Unused licences* counts the people in the list below it.** Licences nobody has been given are named beside it
  instead of being added in. *Unused cost / month* still covers both, and now opens the *Copilot licences* table, which has a
  new column that adds up to it. When Microsoft's Copilot report couldn't be read, *Unused licences* says *Not known* instead of
  0.
- **Office Sentry says where Defender for Endpoint's permissions belong.** If they're on the main app, the client's Settings tab
  says that the main app never uses them, that they belong only on the separate Defender app, whether that app is set up, and
  what to do first.
- **One app registration can't be saved as both the main app and the Defender app, or the audit log add-on's.** Each needs its
  own.

**Speed, memory and backups**

- **Licence changes for every client opens about five times faster.** At 250 clients it took nearly a minute and a half.
- **Admin activity for every client opens faster on Changes to review**, as it now reads only the changes that can need a look.
- **The portal gives memory back** after long pages, PDFs and spreadsheets, and the worker does after large jobs. Until now they
  kept what they had needed at their busiest until they restarted.
- **Long PDFs are made one after another**, which is quicker than several at once and leaves room for everyone else's pages. If
  yours has to wait, it says so and starts by itself.
- Backups to Azure Blob Storage have been tried on a real account: connecting, locking, sending a copy and opening it again.
  Restoring a whole server from there hasn't been yet.

### Fixed

- **A night when Microsoft doesn't answer for some of the data no longer looks like news.** Findings about what wasn't answered
  for used to close as fixed, and come back the next night as new, with alerts, tickets and emails. They now stay open. If
  Microsoft doesn't answer for more than 3 days, what was read is used as it is.
  - *What changed* compares the last data that was read in full, and says so. Before, it could list access, members or apps as
    removed one night and added the next.
  - Shared files and SharePoint storage keep what was last read of a site, library or OneDrive that didn't answer.
- Emails that go only when there's something new no longer list clients without the licence as ones that couldn't be checked.
  The first email says how many there are.
- Devices on a person's page looked as if they could be opened, but couldn't.
- Selecting a dangerous link in *What email protection stopped* opened the person instead of the details of the click.
- A device's page and a person's page name only the software that makes a computer urgent. "3 known weaknesses with a published
  attack. Update…" also listed software that has none.
- On the Reports page, a screen reader read the wrong description for one of the questions.
- **Confirming with Microsoft no longer empties the form.** If you sign in only with Microsoft, Microsoft now opens in a new tab
  and your change waits in the first one. Only passwords and keys are typed again.
- Connecting cloud storage and making a new recovery key ask you to confirm before they show the form, so you never save a
  recovery key and then get a different one. If a new recovery key can't be saved because something else on the form was
  missing, the same key is kept.
- Two custom reports with the same name now say when each was made, and a new one that isn't given a name gets a number.
- The Reports page and a client's Reports tab give the same number of reports.
- The email and report plan forms count only the reports they offer.
- What changed no longer lists Secure Score controls as removed and added because Microsoft's names for them weren't read on one
  of the two days. Points that really moved are still listed.
- What changed no longer lists everybody from outside as added in a group with over 5,000 members the first time that group is
  read after the update to 2.13.
- Taking a client away from somebody through a client group, or by removing the group, now says when their address is still a
  contact of that client, with a link to remove it.
- A client that's matched back to an earlier company in Hudu or IT Glue gets its own emptied record back instead of a second
  one. A record that somebody changed, archived or moved is left alone, and so is one that was another client's.
- On a phone, a link to a row further down a long table opens the table and goes to that row.

### Security

- Names in alert, change, ledger and *Coming up* emails can no longer turn into links in a mail program. Somebody outside could
  choose a name such as a web address.

## [2.13.0] - 2026-12-24

Five new reports, a page that counts the seats you bill, tickets in ConnectWise PSA and HaloPSA, and a record of each client in
Hudu or IT Glue. Everything that talks to a service outside Microsoft is off until you turn it on.

### Action required

1. **If you use Autotask tickets**, open *Settings → Autotask* after updating and look at each client's match. The page used to
   fill in companies with a similar name, and saving it for one client saved them all. Matches where the names differ are now
   marked *Not the same name*: tick the ones that are right, and change the others. A client whose company was renamed or made
   inactive in Autotask gets no tickets until you confirm its match, so do this soon after updating.
2. **Expect guest counts to go up at some clients.** People who sign in with another organisation's account but are set up as
   members now count with the guests. Nothing about the accounts has changed. A client can fail a check about guests for the
   first time, without an alert or a ticket.

If you don't use Autotask, there's nothing you have to do.

### New Microsoft permissions

None. No client has to approve anything again.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.12.0 refuses the upgraded database, so going back means
restoring that copy. Migrations 80 and 84 to 88 add tables for Seats to bill, tickets and documentation records, and a quicker way
to find each client's latest collection. Nothing you've collected changes.

### Added

**Reports**

- **Outside organisations.** Which other companies can still reach something here, and through what: guest accounts, shared files
  and folders, teams and groups, private and shared channels, sites, email lists, mail forwarding, inbox rules and admin roles,
  put together by the domain of their address. Organisations that get mail automatically or hold a privileged role come first,
  then those with accounts nobody has used for 90 days. Personal addresses, such as Gmail, are listed apart, and so are people
  Microsoft gives no address for.
- **Routes to admin.** Who could end up with admin rights they don't hold all the time, by which route, and how to close it:
  owning a group that holds an admin role, owning an app that can hand out admin rights, holding a role that can do more than its
  name says, or being able to switch a role on. It also lists the apps that could do so with nobody signed in, and who owns each.
  Anything that couldn't be looked at says so, and the page names what it doesn't cover. It fills in after each client's next
  collection. Clients' own people see it only when you select it by name for their portal, even where they're shown every report.
- **An alert when a new route to admin appears**, from the new check *Nobody can give themselves admin rights*. Each client's first
  complete collection is its starting point: what's there is listed as findings, and nobody is alerted. If something can never be
  read, the starting point is what could be read after two weeks, and the check says what's missing. The finding, alert and ticket
  carry only a reference, and the report shows who it is and how, for people who can open it. A client's own people don't see the
  check unless you selected the report for them. An alert for them and for your team then goes as two emails, and your team's has
  everything.
- **Conditional Access in practice.** What each policy did over the last 30 days, and who a report-only policy would stop if you
  switched it on: who got in and wouldn't have, on which apps and devices, and who would be asked for MFA without having set it
  up. It also shows which policies stopped somebody, and which applied to nobody. It needs Entra ID P1. Clients you already have
  fill in over the first nights, as the last 30 days of sign-ins are read again.
- **New starters, fully set up.** Everyone whose account was added in the last 90 days, with what's still missing: a licence, a
  second factor, the teams and groups most of their department is in, a manager or department, a device, or a first sign-in.
  Accounts made ready for somebody who hasn't started are listed apart. A new account that already holds an admin role comes
  first. *Is a new starter ready to work?* is a job on the Reports page.
- **Domain names.** When each of a client's domain names runs out, who it's registered with and whether its name servers changed.
  Names that run out in the next 90 days are in *Coming up* too. Some registries extend a name by themselves on the day it runs
  out, whether or not anybody paid: those are flagged, because the new date only looks fine. A date is never worked out, so where
  a registry gives none, the report says so. It's **off until you turn it on** in *Settings → Domain lookups*, because it tells
  each registry which names your server asks about. The page says what they learn, lists the names that would be asked about, and
  lets you leave clients out first. If your server's outgoing traffic is limited, allow HTTPS to the addresses that page lists.
  [Domain names](v2/docs/domain-names.md)

**Seats to bill**

- **Seats to bill**, in the menu and on each client's Overview, is for MSPs that charge by the person or the computer. It counts
  both at each client beside the number agreed with them, with who was added and who has gone since last month, and names everyone
  counted and everyone left out, with the reason. You choose the rules, for all clients or one, and can decide about one account by
  hand. [Seats to bill](v2/docs/seats-to-bill.md)
- A count that rests on a failed, partial or old collection says *Not known* and what it last was, never a lower number.
- Recording a month keeps its figures and names as you billed them. Recording it again keeps the first version and asks why.
  *Settings → Data retention* says how long the names stay, 25 months to start with.
- Two new permissions for your team: *Seats to bill* to see it, and *Agree seats and record months* to change it. Administrator,
  Team leader and Account manager have both. A role you had changed doesn't get them by itself, and client users can't be given
  either. What you agreed and its price are never in the client portal, a client's file, the API or a support package.

**Tickets and documentation**

- **Tickets in ConnectWise PSA and HaloPSA**, for the alerts you choose, as in Autotask: one for each problem, in the right
  client's company, with a note when it clears. What was found goes in ConnectWise's internal analysis, or in a private note in
  HaloPSA. Both are off until you connect them in *Settings*. **They're new, and nobody has tried them on a real account yet**:
  they're built from the vendors' documentation, so start with a test ticket and tell us how it goes.
  [ConnectWise PSA](v2/docs/connectwise.md), [HaloPSA](v2/docs/halopsa.md)
- **Only the title and the link.** Choose this if you'd rather that nothing about what was found leaves Office Sentry. Autotask
  has it too.
- *Settings → Alerts* counts the tickets that wait for you to look at a client's match.
- **Hudu and IT Glue.** Office Sentry can keep one record per client in your documentation tool, saying how their Microsoft 365 is
  set up: tenant details, domains, licences and mail routing, and their admins and sign-in protection if you choose. It's off
  until you connect it and switch a client on, after a preview of exactly what's sent, and it's updated when something changes.
  **New, and not yet tried on a real account of either**: start with one client and look at its record there.
  [Hudu and IT Glue](v2/docs/hudu-and-it-glue.md)
- It only ever writes its own records, and deletes nothing. If somebody edits one, it stops and asks you what to do. If a client
  was matched to the wrong company, correcting it empties the record there before a new one is made in the right one.
- **Offboarding a client** asks what happens to its record: marked as no longer updated, or emptied.

**Everything else**

- **Find a licence by name.** Type "Visio", or Microsoft's product code, in the jump box or on the Search page. Each client that has
  the licence is listed with how many are assigned, and opens on the people who hold it. Only people who can open *Licences and
  subscriptions* for a client find its licences.
- When an account is disabled, deleted, or loses a client or part of its access, Office Sentry says which emails its address still
  gets, with a link to the page to remove it on. The account's page and *Something's wrong* say so too. No email stops by itself.

### Changed

**People from outside**

- **Guest counts may go up after this update.** Somebody who signs in with another organisation's account can be set up as a member
  instead of a guest, and most reports used to miss them. They now count with the guests on the client's People page, Guests and
  sharing, All users, Inactive accounts, Group membership, Groups and Teams, Hybrid identity and the evidence packs, so the totals
  agree, and member counts go down by the same number. Where a client has members from outside, the small trend line beside its
  guest figures starts again, so it doesn't show them all arriving on the day of the update.
- Lists of accounts, including Conditional Access coverage and Administrative units, call them *Member from outside*. Companies with
  several tenants often set their people up like this on purpose, so it's shown as a fact, not a problem. Which Conditional Access
  policies apply to each person is worked out as before.
- **The check for guests with admin roles now covers members from outside too**, and is called *No guests or members from outside
  hold admin roles*. A client can fail it for the first time after this update, and the same goes for the checks for old guest
  invitations and for guests with full control of a site. What they find on their first look is marked as found by the update, so
  it raises no alert or ticket and isn't counted as new. If an account belongs to another tenant of the same company and is meant
  to have the role, accept the risk.
- Inactive accounts shows the licences and admin roles of inactive guests, and an inactive guest with an admin role is now High.

**Autotask**

- **Check your Autotask matches after updating**, as *Action required* says.
- **A client whose company was renamed in Autotask since you matched it gets no tickets until somebody confirms the match.** The
  same goes for a company that was made inactive. The tickets wait, and none goes to another company instead.
- **Matching a client to an Autotask company is safer.** A company whose name looks right is offered beside an empty box, and counts
  once you tick it. You're asked again when the names differ, or when two clients would share a company, and saving asks you to
  confirm it's you.
- The title of a ticket only says whose it is and how many: "Contoso: 1 change to check". Before, a ticket about a single change
  had the change itself in its title.
- If you change the user name for Autotask, you're asked whether it's still the same Autotask. If it isn't, the matches are
  forgotten, because the same numbers are other companies there.
- The activity log has an entry for each client whose match changed, with the old and the new company. Why a ticket failed is there
  without Autotask's own words, which can repeat names. The Autotask page still has them.

**Speed**

- **After an update, Renewals and costs, Reviews, Projects and *Clients: checks* open in seconds**, however many clients you have.
  They show the clients that are ready and say which are still being worked out, as the Dashboard does. At 250 clients, Renewals
  and costs took nearly a minute. Downloads still wait for every client, and a review that isn't worked out yet can't be approved.
- **Every row of a report, for every client, opens in less than half the time** from the menu. It used to build the whole report
  twice.
- Pages over many clients take about a quarter less time to make, and long PDFs a little less.

**Finding your way**

- A client's *Users* tab is now called *People*, which is what it lists. *Users* in Settings is still your own team. Addresses and
  bookmarks are the same, and typing "users" in the jump box still finds the tab.
- **A client that hasn't approved yet leads to its setup.** The Clients page and Data collection open the steps that are left, with
  one *Finish setting up* button, rather than a list of data sources that never ran. *What changed* folds away the reports it
  can't compare yet, and Email reports leaves its figures out until there's an email to count.
- Someone whose role opens nothing that Today lists, such as First line, starts on Clients. Before, their home page was an empty
  Today.
- *Review* on Today opens the finding itself when a line is about one finding, in the morning email too.
- A month's *Reviewer* list offers only people who can review that client, and *Take it* now reads *Assign to me*.
- Reviews shows *Approve and send selected* only when there's something to select.
- A client's *Emails* tab has that name everywhere, and three access settings that shared a name now have their own: *Email and
  mailboxes*, *See emailed reports* and *Set up emailed reports*.
- A new colleague's page says they see nothing until you tick a client.
- The client's home page says what the grade means: A is best, E is worst.
- After a restore because someone broke in, the list of what to do links to *Replace every key* on the same server too.

### Fixed

- **An Autotask ticket isn't made twice when its answer was lost.** Each ticket now carries a reference in Autotask's external ID,
  which is looked for before the ticket is sent again. A ticket that was already waiting when you update gets its reference with
  its next try, so that one try can still make a second ticket, and no later one can.
- Pressing *Try again* twice on a failed ticket makes one ticket, not two. A ticket whose problem has cleared meanwhile isn't sent,
  also when it cleared while tickets were off.
- **Restoring a backup no longer brings back a wrong match that you've corrected since.** After a break-in, a client whose match
  isn't the same in the backup and today has none until you match it again.
- **Evidence packs no longer say Office Sentry can't read what it can.** They said it doesn't read antivirus, Defender for Endpoint,
  app versions, Intune profiles or retention policies. For each, they now name the report to look in, and say that it depends on
  the client's licences and permissions. The answers are still yours to complete. Packs you've already sent don't change.
- The check for guests with full control of a site no longer passes a site when it couldn't read who is in the group behind it. It
  says how many sites it couldn't check.
- Three figures that open a longer list than their number now say what each row is: teams with guests, and two on *Intune admins*.
- A link to a check (from Today, a client's Overview, Checks or a project) opens Findings with the check's name in view. It was
  hidden behind the table's headings.
- Five recommendations were cut short in lists, to "In Intune" for example. Each now starts with what to do.
- "Today" beside a last sign-in or check-in means today's date. Yesterday evening used to count as today until 24 hours had passed.
- The Reports page counts the reports you can open, so its total matches the list for people with limited access.
- Names that end in s are written properly: Northwind Traders' reports.
- The client's address on a report's cover no longer breaks in the middle of a word.
- Links in the staff notes on a monthly review are underlined, and readable in dark mode.

### Security

- **Only people who may change a scheduled email can change what it sends.** This closes a gap in earlier versions.
- **People, mailbox, group and site pages ask for each report they repeat.** Sign-ins, admin changes, audit log records and
  shared files show on these pages, and in their downloads, only for people who can open the report they come from. That
  goes for client accounts too.
- The Autotask page lists tickets that were made in another company than the client's match, so you can find and remove them after a
  wrong match. Nothing more about what was found is sent to them.
- The support package leaves out the companies a client was matched to before, and what Autotask said when it refused a ticket.
- Only the background worker can open the keys for ConnectWise PSA, HaloPSA, Hudu and IT Glue. For the two PSAs, it can only send
  the requests on a fixed list. Every Administrator is told when one is connected. A lockdown stops all of it at once.
- Records in Hudu and IT Glue never hold passwords, keys, findings, who has no MFA, or what a Conditional Access policy leaves out.
  Admins and sign-in protection are left out until an admin ticks them. Only somebody who can open every part of a client's record
  can switch it on.

## [2.12.0] - 2026-12-24

A release to make Office Sentry dependable before 3.0. The Update button can take you to 3.0 when it's out, pages are quicker
with many clients, figures agree in more places, and the read-only API is settled so you can build on it. There are no new
reports.

### Action required

1. **If you built something on the read-only API**, check it against
   [the names that changed](v2/docs/api.md#names-that-changed-in-212) before you update. The API is off unless you turned it on.
2. **If you've deleted a client while the server was short of disk space**, some of that client's data may still be in the
   database file. After updating, make room and follow
   [Getting space back](v2/docs/server-size.md#getting-space-back-after-an-old-version) once. Backups made before then keep it
   until they're replaced. If you've never deleted a client, there's nothing to do.

Coming from 2.8? Do the steps under [2.10.0](#2100---2026-12-24) too.

### New Microsoft permissions

None. No client has to approve anything again.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.11.0 refuses the upgraded database, so going back
means restoring that copy. Migration 79 adds a table of past accepted risks and fills it from the activity log. Nothing you've
collected changes.

### Added

**Updating to 3.0**

- **The Update button can install 3.0.** *Settings → Updates* shows what changes and what's removed first, and you tick that
  you've read it. If 3.0 doesn't start, the server goes back to the version it had, data included, like any other update.
- **Choose which releases to follow.** *Settings → Updates → Which releases to follow*: the long-term version (every release
  up to 3.0, then only 3.0's fixes), which is how it starts, or every release. Nothing installs by itself either way.

**The read-only API**

- **Every change in What changed can be read over the API.** A report with more than fits has a `next` link, and `report=`
  keeps to one report. The list of evidence schemes comes in pages too.
- **Each table in a report has a `key`**, for reading one table and for filters, and the same columns for every client.
- **The OpenAPI document describes every field of every answer**, so tools can write code from it. A test now fails when a
  field of the API, the assistants' tools or the alert webhook disappears or changes type.
- **What a Generic JSON alert holds** is written down in [DEPLOY.md](v2/DEPLOY.md#what-a-generic-json-alert-holds), with an
  example.

### Changed

**Speed and size**

- **Quicker with many clients.** With 100 clients, *Today*, *Coming up*, *Renewals and costs* and the office board open in
  under half a second on a normal day, down from about one and a half. Insurance evidence, very long tables and a client's
  activity page are quicker too.
- **The Dashboard opens in seconds after an update.** With hundreds of clients, its first visit could take over a minute. The
  Dashboard, *Insurance evidence* and the reports you pick on the Clients page now open with the clients that are ready, say
  how many are still being worked out and leave those out of the totals. Downloads still wait for every client.
- Working out a very large client's figures takes the worker a third less memory. The spreadsheet of a very long report, such
  as *Files and mailbox access* for a client with thousands of accounts, takes less than half the memory to make.
- **[What size server?](v2/docs/server-size.md)** has new measurements: 4 GB of memory was enough for 250 clients. It plans
  more disk for the audit log add-on.

**The read-only API**

- **Some names in its answers changed.** One client now looks the same on its own as in the list, a figure has one name
  everywhere, and tables, blank cells and whole numbers follow one rule.
- **It refuses what it can't do.** A day it can't read, a parameter it doesn't know, or a filter on a column that isn't there
  gets an error that names the problem. Before, it was ignored and you got an ordinary answer.

**Reports**

- **All clients says when a figure may be short.** When data a report reads was never collected for a client, the list, its
  downloads and the API say so beside that client. Before, only the client's own report did.
- A headline figure that isn't a count of the rows it opens now says how they're listed, such as *Listed by domain* or
  *Listed by Windows version*.
- The text for a ticket, and a finding's evidence, give the date of the oldest data the check read, not the newest.
- *Software weaknesses* says what to do in plain words when Microsoft's text isn't an instruction. Software such as OpenSSL
  comes inside other programs, so it tells you to update or remove those. A product has the same advice in *Updates that close
  the most* and *No longer supported*, which says when only old versions of it are out of support.
- Software has its maker's name and spelling in every table: *Oracle JDK*, *OpenSSL*, *Node.js*, *VideoLAN VLC Media Player*.

**Everything else**

- Azure's three reports are named in menus, the report library and the custom report editor only for staff who can open a
  client that has Azure on.
- *Settings → Updates* names releases it isn't offering, and says why, when there's a later version you aren't following or one
  that came out before yours.
- Old images stay on the registry for longer: the newest three releases of a long-term version, and the newest release of each
  major version, so there's always one to go back to.

### Fixed

**Figures and dates**

- **An earlier day keeps the risks accepted then.** Renewing or withdrawing an accepted risk no longer changes what evidence
  comparisons, grade history, open findings over time, the timeline and *Our work* show for the days before. Acceptances
  replaced before this update are filled in from the activity log where it has them, and pages that look further back say one
  may be missing. Evidence packs and links you've already sent don't change.
- **Nothing turns unused, inactive or old only because nothing was collected for a few days.** For phones, apps, sites, teams,
  mailing lists and Azure backups, how long ago something last happened is counted to when it was read, as it already was for
  devices and accounts. The same goes for a person's and a mailing list's own page, old passwords, new starters in *Leavers*,
  forgotten automatic replies and new Copilot licences.
- *What changed* no longer lists Secure Score's own table of recent changes as changes, which could be more than half of them,
  or every SharePoint site as removed and added when their names were first collected during the period. It no longer says more
  clients changed than it compared, or lists *Access reviews* as something the licences have left out since. Its CSV has the
  page's notes, as the XLSX does.
- *Microsoft deadlines* says beside its figures how many changes couldn't be checked.
- *Rules that skip spam filtering* opens only the rules that are turned on, and *Failed or being removed* on Cloud PCs opens
  only those Cloud PCs.
- The line under *Critical and high findings* on the Dashboard says how many clients the figure counts when you can't open every
  client's findings.

**What reports say**

- **A Windows Server 2025 that Microsoft lists only as "Windows", as it often does with domain controllers, is no longer taken
  for a Windows 11 PC.** It opened a finding that its updates had ended, and failed Cyber Essentials and other schemes on it.
- **Three email checks** (allowed sender domains, spoof protection and risky attachment types) no longer fail because of a policy
  that applies to nobody while Microsoft's Standard or Strict preset covers everyone. *Mail rules and protection* and *Email
  threats* follow the same rule, and a preset that leaves some people out isn't called "for everyone" any more.
- *What email protection stopped* names settings in words, and says which ones a preset doesn't set: DKIM and Outlook's external
  tag. DKIM for an onmicrosoft.com address isn't listed, because Microsoft signs that mail itself.
- *Conditional Access* names the policies that ask for a managed device on some platforms only, instead of saying that none does.
  *Conditional Access session controls* no longer counts a policy as On when the licence for it is missing, and the change
  history uses names and words where it had IDs and Microsoft's codes.
- *Site permissions* says when a site's lists or subsites couldn't be read, instead of showing none with their own permissions.
- *Ready for Copilot* shows the same site type and last activity as *Site access*, and no longer says every site has an owner
  when some aren't known.
- *Teams phone calls* and *Phone numbers* no longer say a phone company bills the calls, or that every number is in use, for a
  client with no numbers and no calls.
- *Passwords and sign-in methods* no longer says a password alone gets in for someone who will be asked to set up MFA.
- *Unused apps* and the app checks leave out the app your own staff sign in to Office Sentry with.
- *SharePoint storage* only flags older versions once they take 10 GB. *Leavers* says nobody has left when that's so. *Laptop
  health* is no longer marked as partly read every night with Endpoint analytics off. Versions in *No longer supported* are in
  order: 8 before 10.

**Reviews, pages and downloads**

- A check you leave out of a client's month is now also left out of the quarterly blocks of a report design: what was fixed,
  quick fixes, and accepted risks coming up for review.
- When a report was approved before its send time and its email failed, *Retry* said the schedule had moved on to the month
  before. It now says to send it again from Reviews, with the approved files.
- **A person's page still opens when one part of it can't be read.** That part, or the history, says it couldn't be built, and
  *Needs attention* says it wasn't counted.
- A very large spreadsheet no longer fills the server's temporary space, which made that export and every later one fail until
  the portal was restarted. A sheet no longer has more links than Excel allows (65,530): when it would, each person is linked the
  first time they come.
- *Renewals and costs* no longer builds the same client's review twice while that client is being collected.
- An evidence pack's text and Word copies for a client with nothing collected read "No Microsoft 365 data has been collected yet"
  instead of a broken sentence.
- A client's *Client portal* settings called Azure an add-on when one of its reports was ticked while Azure was off. They now say
  that Azure is off for that client.

### Security

- **Deleting a client now overwrites everything it removes, also when the server is short of disk space.** Nothing in the app
  showed what was left before. See *Action required* above.
- **The pages of people, mailboxes, groups and sites follow the findings permission.** Someone who can't open findings for a
  client no longer sees them there, in the lists of those or in their downloads. The page says they aren't shown, whether there
  are any or not. It never showed anyone a client they hadn't been given.
- The check of a domain's MTA-STS policy now has one time limit for the whole request, so the server it asks can't hold up a
  collection or a prospect check. No data was exposed.
- **The updater never moves to a version published before the one you run.** Once 3.0 gets its own fixes, 3.1.0 can be older
  than 3.0.5 and lack what it fixed.
- **A release's signature must name `main`, that version's own tag or, for a fix to 3.0, the protected `maintenance-3.0`
  branch.** Before, any version's tag would do.

## [2.11.0] - 2026-12-24

Reports on a client's Azure, for the clients you switch it on for: what's there and what it costs, whether servers are backed
up and up to date, and who can get in. It also stops a false "Not syncing" finding that 2.10.0 opened for clients that sync from
Active Directory.

### Action required

None. Coming from 2.8? Do the steps under [2.10.0](#2100---2026-12-24) too.

Azure is off for every client. To use it, open a client's *Settings → Azure* and send them the steps
([v2/docs/azure.md](v2/docs/azure.md)). If you filter what the server can reach, allow `management.azure.com` first.

### New Microsoft permissions

None. No client has to approve anything again. A client you switch Azure on for gives Office Sentry's app **Reader**, one of
Azure's own roles, in their Azure.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.10.0 refuses the upgraded database, so going back
means restoring that copy. Migration 78 adds one table, for which clients have Azure switched on. It's quick on any size of
database, and nothing you've collected changes.

### Not tried on a real account yet

**The Azure reports.** They're built from Microsoft's documentation and were tested against a stand-in for Azure, never a
real one. Compare a client's first reports with their own Azure portal before you rely on them, and please
[say how it went](https://github.com/JackD99/OfficeSentry/issues/new/choose).
[Azure](v2/docs/azure.md#what-hasnt-been-tried-on-a-real-azure) lists what's still to confirm.

### Added

- **Azure, for the clients you switch it on for.** A client's *Settings → Azure* page has the steps to send them: they
  give Office Sentry's app Azure's own Reader role, for every subscription or just one, and Office Sentry checks it
  worked. It's off until you do, and a client without it sees nothing new. No new Microsoft Graph permission, and nobody
  has to approve the app again. New, and not yet tried on a real Azure account: [Azure](v2/docs/azure.md) lists what we
  still need to confirm.
- **Azure on a page.** Each subscription and what's in it, its budgets and how much of each is spent, what Azure Advisor
  says could be saved, and services Microsoft is retiring that the client still uses.
- **Azure backup and updates.** Which servers have no backup, when each last backed up, whether an attacker could delete
  the backups, and which updates are waiting or were never checked for.
- **Azure security and access.** What's open to the internet, who can change things there (guests, apps and people who
  have left included), and Defender for Cloud's score and advice.
- *Leavers* names the Azure roles a disabled account still has, and *Microsoft deadlines* counts Azure services being
  retired, for clients with Azure switched on.

### Fixed

- **No more false "Directory sync has stopped".** Office Sentry compared the last sync with the time now, not with when
  it was read, so installing an update, which runs the checks again on last night's data, opened a high finding for
  clients whose sync was fine. The *Hybrid identity* report said Late every afternoon for the same reason. Both now go
  by the last collection, and a sync that really had stopped is still found. If nothing has been collected for two days,
  a sync that was running then is shown as not known. A false finding from 2.10.0 closes at the client's first good
  collection.
- Unused accounts, devices that haven't checked in, old device records, unused Cloud PCs, unaccepted guest invitations
  and access reviews are judged by when they were read too, so a client that can't be collected for a while doesn't gain
  findings only because time went by.
- *Not checking in* and *Not seen for 90 days* open exactly the devices they count, even when the data is a few days
  old, and the *Guests* report counts inactive guests from when they were read.
- The search box no longer offers *Files and mailbox access* for all clients while the audit log add-on is off, which opened a
  *not found* page.
- *Licence features* no longer counts reports that are switched off for the client, such as the audit log add-on's.

### Security

- Azure is only ever read. Every request is a GET to a path on a fixed list, sent to Microsoft's own Azure address for
  the client's cloud and nowhere else, and the page says so if the client gave Office Sentry's app itself a role that
  can do more than read (one that comes through a group isn't noticed). Switching Azure off stops the reading at once,
  and can delete what was kept, its figures over time included. Anyone with the *People* permission sees a person's
  Azure roles on their leaver checklist.

## [2.10.0] - 2026-12-24

Backups and restores from the app, one place to deal with a break-in, eleven new reports, settings for a single client, and
a clearer look with one menu in both layouts. It also holds everything planned for 2.9, which wasn't released by itself: this
is the version after 2.8.

### Action required

1. **Save the worker's key file again** after the first backup on 2.10.0:
   `docker compose exec worker cat /tenant-keys/tenant-keys.json`. It now also holds the key that signs backups. If you
   connect cloud storage, save it once more that day.
2. **Check an earlier restore.** If you've used the `restore` command since 2.1.0, open *Activity history* for each client
   that was first collected after that backup was made. The people listed should be that client's own. If they aren't,
   save any reports you need, delete the client and add it again: that clears it, and new clients are safe from 2.10.0. If
   you've never used `restore`, there's nothing to do.
3. **Three new read-only permissions.** Press *Update the app* under *Settings → App connection*, then send each client the
   approval link on its *What's new* page, which is there the morning after the update. Until a client approves, only the reports that need them say they're waiting.
   Everything else carries on ([v2/docs/updating.md](v2/docs/updating.md#when-a-release-adds-permissions)).
4. **For *Software weaknesses*, create the Defender app** under *Settings → Defender for Endpoint*, and send its link to the
   clients that have Defender for Business or Defender for Endpoint Plan 2. Skip this if you don't want the report
   ([v2/docs/defender-app.md](v2/docs/defender-app.md)).
5. **Read a client's evidence pack again** before you send or rely on one from 2.8. The checks behind some answers are
   stricter (see Changed).
6. **A backup job of your own** that runs `backup` in the `web` container still works, but its copies aren't signed and the
   worker makes one as well. Change `web` to `worker`, or remove the job.
7. **Off-site backups with `deploy/jobs.sh`:** download this release's `jobs.sh` over yours. The old one still makes backups,
   but its restore check can't tell when months of activity history are missing.
8. **Kubernetes:** delete the old backup job, `kubectl -n officesentry delete cronjob officesentry-backup`. The worker's
   own nightly backup replaces it. With Kubernetes or a container manager, give the worker, never the portal,
   `OFFICESENTRY_BACKUP_SIGNING_KEY` to have backups signed ([v2/docs/backups.md](v2/docs/backups.md)).
9. **If you filter what the server can reach**, allow `*.ps.compliance.protection.outlook.com` for Data protection and
   `api.security.microsoft.com` for Software weaknesses.

**Shared files are all read again after the update**, to tell a file's own permissions from the ones it inherits. For a
client with a lot of files that can take several nights. Until then, File and folder permissions says it still shows what
the earlier version read.

### New Microsoft permissions

Three read-only application permissions, released together so each client approves once:

| Permission | API | For |
|---|---|---|
| `TeamsTelephoneNumber.Read.All` | Microsoft Graph | Teams phone numbers |
| `CallRecord-PstnCalls.Read.All` | Microsoft Graph | Calls to and from outside numbers, kept as monthly totals |
| `Exchange.ManageAsApp` | Microsoft Exchange Online Protection | The data protection rules in Microsoft Purview |

The last is the only permission Microsoft offers for those rules. Office Sentry runs nine commands with it, which only read,
and the Global Reader role it uses can't change anything. Microsoft doesn't offer the phone permissions in every national
cloud, and clients there aren't asked for them. No client has to give Office Sentry a new role.

Four more are in the separate Defender app, for the clients you send it to: `Machine.Read.All`, `Software.Read.All`,
`Vulnerability.Read.All` and `SecurityRecommendation.Read.All` (WindowsDefenderATP). Microsoft refuses a whole approval if the
client has never had one of the services in it, so Defender has an app and a link of its own.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.8.0 refuses the upgraded database, so going back
means restoring that copy. Migrations 63 to 77 add tables and columns for client settings, the Administrators' alert
address, cloud backups, recently viewed reports, changed checks, assistant connections, emails that couldn't be confirmed,
what each person has seen on Today, the Defender app, who can open phone calls, the watch on Office Sentry's own app and
audit log alerts. They're quick on any size of database, and nothing you've collected changes. There are no migrations 66, 68 and 74.

### Not tried on a real account yet

These were tested against stand-ins that follow the provider's documentation. Keep another copy off the server until you've
seen them work, and please [say how it went](https://github.com/JackD99/OfficeSentry/issues/new/choose):

- **Azure Blob Storage** for cloud backups.
- **The stricter check that cloud storage really locks copies.** If it can't confirm a lock, copies still go up and Backups
  says so.
- **The copy of the activity log** in cloud storage.
- **Cloud backups as a whole**, on Backblaze B2, Wasabi, Amazon S3 or Hetzner, and restoring from them. Look at *Settings →
  Backups* after the first weekly test.
- **Audit log alerts through the day**, and **Is anyone else using our app?**, on a live client.

The new permissions were tried on a real tenant, and Microsoft answered, but it had little to show. So check the figures in
Teams phone numbers, Teams phone calls, Data protection and Software weaknesses against Microsoft's own pages for your first
client.

### Added

**Backups and restoring**

- **Settings → Backups** shows whether backups are working, every copy on the server and when the next is due. Press
  *Back up now*, or change how often, when and how many to keep.
- **Cloud backups**: send every backup to S3-compatible storage of your own, such as Backblaze B2, Wasabi, Amazon S3 or
  Hetzner. Copies are encrypted before they leave the server. With Object Lock, nobody can delete them for 30 days. The
  worker downloads and checks the newest one every week.
- **Azure Blob Storage** works for cloud backups too. It needs a container with version-level immutability and a SAS token for
  that container alone, and you're told a month before the token ends.
- **A recovery key**, made in your browser and never sent to the server, opens your cloud copies on a new server with
  `cloud-restore`. `cloud-send-now` sends the first copy without the day's wait.
- **Restore from the app**: an Administrator can restore a copy from the server or the cloud. The worker tries it to one
  side first, and the page lists what you'd lose and who could see or do more. *Undo* works for 30 days. After a restore,
  no email, alert or ticket goes out until an Administrator has gone down a short list.
- **Restore onto a new server in the browser.** If a server is lost, or someone broke into it, install Office Sentry on a new
  one and choose *Restore from a backup instead* on its first page. It finds your copies in the cloud storage, brings one
  back and lists what's left to do. After a break-in it resets every sign-in, leaves Microsoft sign-in off until you've
  checked it, and trusts nothing the old server knew.
- **The restore check notices missing months of activity history**, and names them. Every restore says which months didn't
  come back.
- System alerts when a backup is less than half the size of the one before, when the newest copy is changed or goes
  missing, and when files turn up in your cloud storage that the server didn't put there.

**If someone gets in**

- **Something's wrong** (*Settings → Something's wrong*, Administrators only): what to do about a compromised account,
  client or server, with the buttons to do it. Lock down the whole portal, shut an account out and see what it left
  behind, cut off a client, reset every sign-in, or print a recovery sheet to keep outside Office Sentry.
- **Security alerts about Office Sentry itself**, by email to every Administrator with an alert address and to the alert
  webhook: sign-ins from a new address, new Administrators, resets, API tokens, unusual downloads and more. If a part of
  them fails, the rest carry on and every Administrator is told.
- **Is anyone else using our app?** Each night Office Sentry checks its own Microsoft app in every client for a secret,
  certificate or permission that shouldn't be there, and for sign-ins that weren't Office Sentry's or came from an address
  that isn't your server's. You're alerted, and *Something's wrong* says what to do about each. Microsoft only shows the
  sign-ins to clients with Entra ID P1, and the page says where it couldn't look.
- **Replace every key**: a checklist of everything secret your installation holds, in the order to replace it, for after a
  break-in or once a year. A step is only done when the old key has stopped working.
- **A copy of the activity log outside the server.** With cloud backups connected, each entry can go to the same storage
  within a minute, so somebody who takes over the server can't take back what has gone. It's encrypted to your recovery key,
  locked for 90 days, and off until you turn it on under *Settings → Backups*. `python -m officesentry cloud-log` saves it as
  a CSV and says what's missing.
- A guide: [If someone gets in](v2/docs/if-someone-gets-in.md).

**Clients and settings**

- **Defaults and overrides**, on each client's *Settings* tab: give one client its own value for how long history is
  kept, which alerts and tickets it raises, who its people contact, and its licence margin, or put it back on the default.
- **One list of every settings page**, with what each answers and who a change there reaches.
- A client's *Client portal* page shows what each of its people really sees now, and why.
- *Branding* shows a sample report and email as you type. A role can be compared with any other while you edit it.
- **Try it on your own computer**: run Office Sentry without a server, domain or certificate.
- `setup-link` checks that the link will open, and says what's in the way if it won't.
- A client's setup checklist shows how far its first collection has got.

**Reports**

- **Data protection**: whether anything stops sensitive data from leaving by email, SharePoint, OneDrive, Teams or computers,
  which rules are only testing, who can use which sensitivity label, and how long things are kept. It reads the rules set up
  in Microsoft Purview, never the files or messages they protect.
- **Ready for Copilot**: what people could suddenly find if Microsoft 365 Copilot were switched on, from sites everyone can
  open to files shared with everyone, with what to do first. The sites and files part needs no Copilot licence.
- **Software weaknesses**: which updates would close the most known weaknesses on a client's devices, which weaknesses
  already have a published attack, and which software is no longer supported. It needs the Defender app.
- **Teams phone numbers**: every number, what each is used for, the ones nobody uses, and people paying for a Calling Plan
  without a number. Numbers show only their country code and last three digits unless an Administrator chooses otherwise.
- **Teams phone calls**: what calls cost each month, who made them, where they went, which numbers had none and which
  unassigned numbers people still ring. Where a phone company bills the calls, it says so instead of showing a cost of zero.
- **People to look at first**: whose account would worry you most if it were stolen, with the reasons in words.
- **Leavers, fully closed**: every blocked account with what's still open on it, and what to do about each.
- **What email protection stopped**: the phishing, malware and spam caught each day for 90 days, dangerous links people
  clicked, settings weaker than Microsoft's presets, and what somebody has let past the filter.
- **Microsoft deadlines**: which dated Microsoft changes affect each client, who and what is affected, and what to do
  first.
- **Laptop replacement plan**: which laptops to replace now and in each year after, why, and what to budget. Set the price
  and age under *Settings → Licence prices*.
- **Laptop protection**: whether Microsoft Defender Antivirus is on, up to date and scanning, and each threat it found.
- **Coming up** and **Autopilot and enrolment** list Intune's Apple certificate and tokens before they run out.
- **Admins and roles** shows what each privileged role asks for when someone activates it, and flags those that don't ask
  for MFA.
- **Security alerts** counts data loss prevention and insider risk alerts apart from the rest. **Empty, nested and dynamic
  groups** flags dynamic groups on the memberOf rule Microsoft stopped updating.
- **Recently viewed**: the last five reports you opened, on any computer. Press `/` to see them.

**Alerts from the audit log add-on**

- **Through the day.** Office Sentry now looks every 30 minutes for what can't wait: mail forwarded outside, a rule that
  looks like a hacked mailbox, a mass delete, auditing turned off, a mailbox export or malware. You usually hear within about
  two hours instead of the next morning. It needs nothing new from clients, and *Settings → Alerts* can put it back to once a
  night.
- An alert when a client's audit log can't be read any more, because the add-on was removed or its feed was stopped.
- Rules that move mail to a folder nobody opens, such as RSS Feeds, show under *Needs attention* and alert.

**Today, Reviews and the report editor**

- **New to you on Today**: a line stays *New* until you open it or mark it as seen.
- **What needs a decision**: the monthly review, its PDF and email, and the client's home page open with up to three points
  in the client's words, with why each matters and what you're asking for.
- A client's overview and review show prepared, approved and sent as separate steps, with who and when.
- *Start here* on a client's *Reports* tab lists the reports behind its worst findings.
- *Position* in the report editor moves a block straight to a place. A saved view can be renamed.

**AI assistants**

- **Their own page**, *Settings → AI assistants*, with one guided setup that ticks each step as it happens and says why a
  connection isn't working.
- **Team connections**: one connection everybody's assistant shares. It reads only the kinds of report and the clients an
  Administrator ticks.
- Every connection in one list, with who made it, what it reads and when it was last used.
- `ASSISTANT_ALLOWED_IPS` lets an assistant provider's addresses reach `/mcp`, and nothing else, on a portal that only
  lets listed addresses in.

### Changed

- **Some passes and findings change with this update because the checks are stricter, not because your clients got worse.**
  A control is only a Pass when every check it rests on could run. Some findings open, come back or close, mostly about old
  Windows versions, device compliance and encryption.
- **An update that changes a check no longer looks like a bad night.** What a changed check opens or closes the first time
  it runs isn't alerted, emailed or made into a ticket, or counted as new or fixed. What changed says how many there were.
- **One menu for both layouts**, on the left in Compact and across the top in Modern. *Month-end* is now **Reviews** and
  *Accounts* is now **Renewals and costs**. Addresses haven't changed.
- **Refreshed colours, type and spacing.** The colour and layout you picked are kept, and switching layout keeps your place.
- **Confirm it's you**: one page asks for your authenticator code before a sensitive change, instead of password boxes
  inside forms, and doesn't ask that browser again for 10 minutes.
- **A figure whose data was never collected says "Not checked"** instead of 0, and an empty table says why.
- **An email that may or may not have arrived says *Not confirmed*** and isn't sent again by itself. For a month-end report,
  choose *It arrived* or *Send again*.
- **Today** leads with one sentence and groups its lines by what they need. **What changed** names the clients that couldn't
  be compared and why. **Projects** are grouped by where they stand. **Coming up** has a *This week* part.
- A check you leave out of a client's review is also left out of their Findings and What changed pages, and of their pages for
  people, mailboxes, groups and sites, for that month.
- The monthly review's counts add up at a glance, and it's about half as long on a phone.
- Every page of a client says how old its data is. A grade says how many checks couldn't run.
- Shortening how long history is kept shows what would be deleted before it saves. A change to what a client's people see
  lists who would see more or less, and asks first.
- **Faster with many clients.** What changed opens in about 7 seconds at 250 clients, where it took over 5 minutes, and a
  client with 6,000 accounts opens it in 1.5 seconds instead of 26. Today opens in seconds with thousands of lines. A table
  of more than 1,000 rows shows its first 1,000, with *Show them all* under it.
- **The Update button** stops the portal and the worker before it copies the database, needs free disk space of about three
  times the database's size, and won't start during a restore. The portal is down a little longer than before.
- **A new install needs two settings**, your domain and your timezone, and has HTTPS from the start. An install you already
  have needs no change.
- **File and folder permissions** lists every item on its own row. **Licences by month**, **Licences and subscriptions** and
  the quarterly review count licences in their grace period at their normal cost.
- Findings that later collections couldn't check again say so. Findings about emergency, directory sync and service accounts
  say what to do instead, where the usual advice could lock someone out.
- **Finding a report** is more forgiving: "old pcs", "mfa for contoso" and "malware on laptops" all work.
- On a phone, every page with several formats has one *Download* menu. In Compact, client comparisons stay a table in a
  window half a screen wide.
- The AI assistants switch moved from *Settings → API* to its own page, and turning assistants on turns the read-only API on
  too. `get_report` answers with the first 10 rows of each table, and the assistant asks for more. API tokens from 2.8 keep
  working.
- **The public demo** shows a whole fictional MSP: 32 clients with a year of history, something in every report, and the
  settings pages to look round. Its nightly reset takes a few seconds.
- **Shorter guides.** Updating, backups, restoring, keys and server size each have a short page of their own.
- **A new front page on the website**, following one finding from the client's review to the engineer's check. The
  comparisons with CIPP and AdminDroid were checked again.
- **Audit log alerts** put identical changes on one line with their number and always say how many more there were. Forwarding
  to one of the client's own mailboxes, and rules that only delete mail, wait for the night's message. If someone goes on to
  delete more files than an alert said, you're told again. The generic webhook's `events` each have a new `count`.
- A client's tabs are easier to tap on a phone, and a link under a page's heading is underlined.
- For contributors: CI no longer tests the same files twice after a merge.

### Fixed

- **Restoring a backup with the `restore` command** no longer lets a client be given another client's activity history. It
  could happen to clients first collected after the backup was made. It has never affected a server that hasn't been
  restored this way. See *Check an earlier restore* above.
- **Confirm with Microsoft** and **Connect my Microsoft account** go to Microsoft again in Chrome and Edge.
- **After a crash or restart**, a report email no longer goes to a client twice, alerts for new findings are no longer lost,
  findings are brought up to date within about five minutes, and a half-made Autotask ticket is tried again.
- An update that a power cut stopped while the new version was starting finishes by itself. This helps updates from 2.10.0 on.
- An audit log alert that couldn't be sent, or was found just before the worker stopped, is kept and sent again for up to 3
  days, and *Recent alerts* says if Office Sentry gives up.
- The daily history no longer builds on a collection that doesn't read back exactly as it was stored.
- Collecting sign-ins or audit events for two clients at the same moment at the start of a month could fail one of them with
  "database is locked".
- `/` opens the search box again straight after Escape closed it.
- The worker no longer works out the same client's figures twice at once. With a client of 6,000 accounts that could take
  over 3 GB of memory, and a server with 4 GB could run out.
- One background step that fails no longer keeps the ones after it from running.
- Two backups started at the same moment no longer make each other fail, and what an interrupted one left behind is removed.
- **File and folder permissions** listed files that only inherit their site's permissions, and left out a file with a link
  of its own inside a shared folder.
- Old Windows versions are counted across every computer in use, whether it's in Intune or only known to Entra ID. A device
  Intune calls compliant only because no policy covers it isn't counted as compliant.
- Plans sold without Teams are recognised everywhere.
- **MFA coverage** lists an account as having a gap when a policy asks for a passkey, security key or Windows Hello and the
  account only has another kind.
- A sign-in frequency prompt or an app approval request no longer counts as a failed sign-in.
- Sites whose address Microsoft left out are looked up by their ID, instead of being called "Name hidden by Microsoft".
- **Files and mailbox access** no longer counts SharePoint's own steps in setting up a site as somebody sharing.
- **Tenant settings**, **Third-party apps**, **Mailbox auditing**, **Outlook and mail apps**, **SharePoint storage** and
  **OneDrive** have figures that match their tables. Headline figures open exactly the rows they count.
- The forwarding check no longer passes when only part of its data has been collected.
- A client only a few checks could run for no longer shows 0 critical and 0 high findings.
- Comparing evidence with an earlier day uses the accepted risks and licences of that day.
- Rows without a value sort after every other row, whichever way a column is sorted.
- Leaving *What needs a decision* or the key figures out of a client's month also leaves them out of the email and the
  client's home page.
- Pages no longer show a custom role buttons and links it can't open. Nobody's access has changed.
- Money in CSV files is a plain number, whatever the *Numbers and money* setting.
- AI assistants are told in words when Office Sentry is busy, when they can't read any client and when a report doesn't
  exist, instead of a bare error or an answer that looks like good news.
- A setting that's wrong in `.env` stops the start with one line that names it.

### Security

- **A signed-in browser alone can no longer make the changes an intruder would want.** Accounts, roles, email and alert
  recipients, who can see a client, API tokens, auditor links, app connections, retention, backups, updates and deleting a
  client all ask for the password and two-step code again, or a fresh Microsoft sign-in.
- Confirming, changing a password and signing out everywhere else give the browser a new session cookie, so a copied one
  stops working.
- A change to the alert webhook, email delivery or an Administrator's alert address is sent to the old one first.
- **The worker signs each backup** with a key only it has. `restore` refuses a copy that was changed or isn't signed unless
  you add `--unsigned`, which is how to restore a copy from before 2.10.0. If that key may have been stolen,
  `rotate-keys --distrust-old-backups` stops older copies being trusted.
- **Figures from reports someone can't open now stay hidden everywhere.** This matters if you've limited which reports a
  member of staff can open on a client. That client's Secure Score, MFA, admin, licence and findings figures could still
  reach them through the monthly review for all clients (CSV, Excel and PDF), the Clients page, the comparison on another
  client's *Grade* page, or the API's list of clients. They never saw a client they can't open, or a client's own data
  beyond those figures. Earlier releases have the same problem, so update if you limit reports this way.
- The logs no longer keep the web address of a request whose answer couldn't be read. For cloud storage or a webhook, that
  address can hold a secret.
- **Download limits.** After downloading about 25 different clients in an hour, the next download asks for your password and
  code again, or for Microsoft sign-in. After 300 files in an hour, downloads stop for that person until the oldest are an
  hour old, and every Administrator is told. Emailed reports and the month-end run aren't affected. Change or turn off either
  under *Settings → Alerts*.
- An alert when an API token reads far more clients in an hour than it usually does.
- **Phone calls are only ever kept as monthly totals**: never a call, its time or the number at the other end. Totals per
  person are kept for three months unless you choose otherwise, and are left out of emailed and approved reports. *Phone
  calls* is a capability of its own: Administrators, Team leaders and Account managers have it to start with, and nobody else
  until you give it to them.
- Security alerts still waiting to be sent are kept in the worker's own record. An alert that one address refuses still goes
  to the others, and alerts go out when the server's disk is full.
- **A cloud copy that can't be checked isn't trusted.** Nobody in such a copy can sign in afterwards, the server keeps its
  own keys, and emails stay paused until an Administrator has looked things over. On the command line, `--keep-sign-ins`
  leaves the accounts as they were.
- Nothing goes to newly connected or changed cloud storage for a day. Every Administrator is emailed when it changes, with a
  button to stop it.
- Cloud copies include `secrets.json`, encrypted to your recovery key alone. Copies on the server still never have it, and
  `tenant-keys.json` is never in any copy.
- **A restore from the app never reopens what was closed since the copy was made**: disabled accounts, ended tokens and
  links, deleted clients and reduced roles stay that way. Only a copy the worker made and signed can be restored there, and
  backups still can't be downloaded or uploaded.
- A team connection's token works only for AI assistants, never reads settings or accounts, and stops when the
  Administrator who made it stops being one. Restoring a backup turns every team connection off.
- **Admin activity** flags powerful permissions approved for an app across the whole organisation.

## [2.8.0] - 2026-12-23

More reports, a rebuilt Clients page and report pages, links for auditors, an AI assistant connection, and
certificate keys that only the background worker can open.

### Action required

**Update by hand this once.** 2.8.0 changes `docker-compose.yml` and `deploy/jobs.sh`, and 2.7.0's *Update* button
doesn't install a release that does. Updates after this one can use the button.

1. Follow [v2/DEPLOY.md, "Updating"](v2/DEPLOY.md#updating), all three steps, including downloading the new
   `docker-compose.yml`. With off-site backups set up, also download this release's `jobs.sh` over your
   `deploy/jobs.sh`: the old one still makes backups, but can't check the worker's key against them.
2. Check that the certificate keys moved: `docker compose exec worker python -m officesentry tenant-keys` should say
   the portal's key opens 0 certificate keys.
3. Save the worker's new key file in your password manager, beside `secrets.json`:
   `docker compose exec worker cat /tenant-keys/tenant-keys.json`. Restoring a backup on a new server needs both.
4. On Kubernetes, create the `officesentry-tenant-keys` Secret first
   ([v2/docs/deploy/kubernetes.md](v2/docs/deploy/kubernetes.md)). With Portainer or another container manager, use
   this release's stack file.
5. After updating, press *Update the app* under *Settings → App connection*, then send each client the approval link
   from *What's new*, for the permissions below.

Optional: backups made before 2.8.0 still hold the certificate keys under the old encryption. To make sure those keys
can't sign in to anything, replace the certificate (*Settings → App connection → Replace this certificate*) and remove
the old one from the app registration.

### New Microsoft permissions

Seven read-only application permissions, released together so each client approves once ([v2/DEPLOY.md, "When a
release adds permissions"](v2/DEPLOY.md#when-a-release-adds-permissions)). Until a client approves, everything else
keeps working and the reports that need them say they're waiting for approval. Where Microsoft doesn't offer one in
a national cloud (risk detections in 21Vianet, Windows 365 in DoD and 21Vianet, attack simulation training outside
the commercial cloud), apps and clients there aren't asked for it.

| Permission | API | For |
|---|---|---|
| `IdentityRiskEvent.Read.All` | Microsoft Graph | Why Entra ID Protection flagged a sign-in or an account |
| `AccessReview.Read.All` | Microsoft Graph | Access reviews: which run, who reviews and what they decided |
| `PrivilegedAssignmentSchedule.Read.AzureADGroup` | Microsoft Graph | Whether membership of a group holding an admin role is permanent or time-limited |
| `DeviceManagementRBAC.Read.All` | Microsoft Graph | Intune's own admin roles and who holds them |
| `AttackSimulation.Read.All` | Microsoft Graph | Phishing simulations and training |
| `DeviceManagementServiceConfig.Read.All` | Microsoft Graph | Windows Autopilot devices and Intune enrolment settings |
| `CloudPC.Read.All` | Microsoft Graph | Windows 365 Cloud PCs |

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made. 2.7.0 refuses the upgraded database, so going
back means restoring that copy.

- Migration 60 deletes the open findings of 2.7.0's managed device check, one for every account, so the monthly
  review doesn't report them as fixed. Findings someone accepted, noted, handed over or snoozed stay. It also adds an
  index to the metrics table, which takes a few seconds on a large install.
- Migration 61 adds the table for auditor links.
- Migration 62 changes no tables. It marks the database, since an older release can't open the certificate keys.

### Added

- **Links for auditors**: give an auditor or insurer one client's evidence pack without an account. The link opens a
  copy of the pack as it was when you shared it, with your branding and its downloads, for 7, 14 or 30 days. You can
  revoke it, and see when and from where it was opened. It's off until an administrator turns it on under
  *Settings → Clients → Client portal → Auditor links* ([v2/docs/auditor-links.md](v2/docs/auditor-links.md)).
- **Connect an AI assistant.** Staff can ask an assistant such as Claude or Microsoft Copilot about the clients they
  look after, through a read-only MCP server at `/mcp`. It uses their API tokens, sees only what the token's owner
  sees and can't change anything. It's off until an administrator turns it on under *Settings → API*, because what an
  assistant reads goes to the company that provides it ([v2/docs/mcp.md](v2/docs/mcp.md)).
- **Leave a client out of AI assistants.** Turning assistants on asks which clients they may read and what happens to
  clients added later, and nothing is ticked for you. Change it under *Settings → API* or on the client's Manage page;
  it applies from the next request. It doesn't cover other tools that use the read-only API: for those, make the token
  from an account that doesn't have the client.
- **How a client compares with your others**: grade, Secure Score, MFA, privileged accounts, open critical and high
  findings and licence waste per user, beside the usual range of your other clients. It's on the client's Overview for
  staff, a block in custom reports, and a part of the client home page that stays off until you tick it. No client is
  named, and it needs at least 5 other clients ([v2/docs/client-grades.md](v2/docs/client-grades.md)).
- **Quarantine and threats** report: what Exchange Online quarantined in the last 30 days, the people sent the most
  phishing and malware, messages waiting for release, and threats that were released. It needs no new permission, and
  never releases or deletes anything.
- **Risk detections** report (Entra ID P2): why Microsoft flagged each risky sign-in or account in the last 90 days,
  how many are still open and what to do about it.
- **Access reviews** report (Entra ID P2 or ID Governance): every review, who reviews, how often, and what happened in
  the last 13 months, with two new checks. The evidence packs use it.
- **Intune admins** report: who can manage devices through Intune's or Entra ID's admin roles, over which devices and
  people, and whether they have MFA.
- **Autopilot and enrolment** report: computers registered with Windows Autopilot and whether they were ever set up,
  who may enrol a device on each platform, and personal devices enrolled now. A new check, "Personal devices can't
  enrol by default", counts towards the Devices grade.
- **Windows 365 Cloud PCs** report: who has one, its plan and when it was last used, and what the unused ones cost a
  month at your prices, with a new check for them.
- **Phishing simulations and training** report (Defender for Office 365 Plan 2): what each simulation caught, who
  keeps falling for them and who still has training to finish, with a new check. Regular simulations also answer the
  staff training question on insurance and compliance forms.
- **Who loses their text or voice codes, and when.** Microsoft stops sending its own text and voice codes on
  1 February 2027, and on 1 July 2027 for Global Administrators and external users. *Passwords and sign-in methods*,
  *Coming up* and each person's page show everyone who has no other second factor, with their date. A client with its
  own telephony provider isn't affected; Office Sentry can't see whether it has one, and says so.
- *Admins and roles* shows until when someone holds a role through a group for a limited time (PIM for groups).
- **Numbers and money** (*Settings → Branding*): write figures as 1,234.56, 1.234,56, 1 234,56 or 1’234.56, with the
  currency sign before or after the amount, on pages, in emails and in client reports. CSV files and spreadsheets keep
  plain numbers.
- Report-ready posts to Teams, Slack or a webhook show the client's grade, open findings by severity, what's new and
  fixed in four weeks, and Secure Score.
- Evidence packs open with an index of their sections and what's left in each, and every control and question has its
  own link. A report opened from a pack shows the way back to the question it was opened from.
- A row under each trend chart names the day picked and its value, steps a day at a time, and opens the report as it
  was that day. Storage charts show their history at full width, with a second view that adds the forecast.
- The arrows in a report table's Columns menu move a column, and "Usual order" puts them back. Views, copied tables
  and downloads keep the order.
- Accounts has a "Lapsing now" figure for suspended and lapsed subscriptions, apart from renewals.
- After saving a view, a link opens its scheduled email with the view already chosen.
- An appearance choice on *My account* shows on the page before it's saved.
- API settings, personal API tokens and the client portal page say whose settings a change touches.
- `python -m officesentry tenant-keys` says how the certificate keys are kept. With `--lost` it makes new certificates
  after the worker's key file is lost for good.

### Changed

- **The Clients page and reports across clients** lead with the report's name, the clients it covers and when they
  were last read. A client's details open under the row you picked, or beside a short list on a wide window, and name
  the first accounts or settings to look at. Detail reports across clients have one table that sorts, with each figure
  linked to its rows. With one client, the Clients page shows that client's figures and next steps.
- **A client's report** leads with the report's name and the date of its data. A table wider than its card says how
  many more columns there are and has buttons to move to them. On a phone, the downloads are one menu, and a row with
  many fields shows the first four and *More details*.
- **Report search** knows the short forms people type, such as CA, PIM, MFA, EXO and SPO, puts the best match first,
  and opens it on Enter. The jobs on the Reports page fold to two lines, and the button above a report says
  *Change report*.
- **The Update button installs changes to the server's own files.** From the next release, when `docker-compose.yml`
  or `Caddyfile` changes, the button installs the new one, keeps the old one beside it as `<file>.before-update`, and
  puts it back if the new version doesn't start. A file you've edited is never overwritten.
- **Report data over the API needs *Download files*,** as the same downloads in the portal do. Every built-in staff
  role has it, so this only affects people it was taken away from and custom roles without it.
- **Custom report designer.** On a phone it opens on the layout, with a + between blocks and a searchable list. On a
  tablet the layout and the preview take turns, and each comes back where you left it.
- **Unused apps** also lists the client's own app registrations, flagging those nobody uses whose secret or
  certificate still works, and shows each app's delegated permissions. An app registered in the last 90 days that
  hasn't signed in yet is shown as new.
- The check "Conditional Access requires a compliant or hybrid-joined device" raises one finding when no policy
  requires a managed device, instead of one for every account. Guests and break-glass accounts are no longer flagged,
  and the policy is suggested under "Device management with Intune".
- **Large PDFs are quicker to make and use much less memory.** Each table keeps 500 rows instead of 2,000 and says how
  many there are in all; the spreadsheet has every row, or the first 10,000 across clients. A findings PDF that can't
  hold everything keeps the most severe.
- Today's first line, and the Today email's subject, count what needs someone now apart from what is only due this
  week. In the Modern layout, Today and Accounts are both in the menu.
- On the month-end review, each failing check opens its evidence, and every note says *Staff only* or *Visible to
  client*. The monthly review has one *Download PDF* button with the other formats beside it.
- Report tables keep the keyboard's place and the page's position when a filter, sort or column changes, say when
  results are updating, and offer "Try again" if they can't load. On a phone, "Show next 20" sits beside "Show all".
- Month-end calls data old after 36 hours, as every other page does (it was 24).
- *Test sign-in*, saving a client ID and testing a new certificate run in the background worker, and the page shows
  their progress.
- API tokens are a table with when each one expires. Refused tokens leave the activity log after 90 days.
- Starting *See as this client* is recorded in the activity log, and a client account can mark 100 recommendations
  done in a day.
- "Not enough history" on Secure Score says when the comparison will be ready.
- On Kubernetes, the portal and the worker each have their own temporary folder.
- [The roadmap](ROADMAP.md) leads from 2.8 to 3.0, the long-term support version. The setup guide's disk and speed
  figures are measured again, with a year of history and up to 250 clients; larger installs need more disk than it
  said before.

### Fixed

- Overview, Findings, Clients, the grade and the monthly review could show different totals of open findings for the
  same client. They now all count the findings open at the last collection.
- A client no check could run for showed 0 open findings, as if it were clean: on the Clients page, the client's home
  page and Findings page, the comparison with your other clients, the API and to assistants. They now say it isn't
  checked yet, and the API gives `null` with a note.
- Licence waste left out the licences on disabled and inactive accounts, without saying so, when a client's users had
  never been collected. It now has no figure and says why.
- *Privileged accounts* was two numbers: the Overview, the Clients page and the monthly review counted apps that hold
  an admin role, and the Admins and roles report counted people only. The report now counts both and says how many of
  each. *Inactive accounts* opens the report's top, since it counts members and guests.
- Site permissions couldn't be read with our read-only access, and now shows what can be: who is in each site's
  groups, guests in an owners group, and the lists, libraries and subsites with permissions of their own. It says what
  it can't show. No new permission is needed.
- A site was reported as having no owner, or marked fixed, when its owners couldn't be read. It now shows as not known,
  and its findings stay open until they can be.
- A data source that Microsoft refused everything showed as if it had worked. It now shows as failing.
- An account was treated as break-glass because of its name alone, so leaving "Emergency planning" out of MFA could
  still answer Yes in an evidence pack. It must hold Global Administrator and have no mailbox.
- Deleting a client, or pausing one while its collection is queued, could lock the database for minutes on an install
  with a lot of history.
- The findings CSV beside the monthly review included checks the reviewer had left out, for clients too.
- A suspended subscription was counted as a renewal due in the next 30 days.
- Windows 11 26H1 and 26H2 show their own support dates, and a build newer than the releases Office Sentry knows shows
  its support as unknown.
- Trend charts stopped opening past days after a table on the same page was sorted or filtered, and a chart with a
  long forecast could open a day up to six days later. Small storage sizes no longer read as "0 TB".
- A link to a place on the same page made the page load itself again, which lost anything typed and not saved, such as
  the month-end commentary.
- Custom report designer: a dragged block lands where the line says, the keyboard keeps its place, a save that fails
  shows *Save again*, and long titles wrap inside their cards.
- The PDF of every client's rows no longer says the spreadsheet has them all when it is cut at 10,000 rows too.
- A client whose data couldn't be read says why and what to do, instead of a row of dashes.
- Pressing Escape in the report picker after a search left it filtered the next time it opened.
- A saved client portal choice that can't be read now shows the client only the home page.
- On phones and small windows: comparison headings, activity log details, evidence figures and month-end notes no
  longer run past their edges, and a field reached with Tab no longer sits behind the buttons at the foot of a form.
  On a slow connection, a client's open tab is still brought into view.
- Each update left unused Docker volumes behind, and an update cut off while restarting Caddy also goes back when
  Docker itself fails. Removing old nightly backups only ever removes copies Office Sentry made.

### Security

- **The certificates that sign in to your clients can only be used by the background worker.** Their private keys are
  now encrypted to a key only the worker has, in a volume of its own. The portal, the part that faces the internet, no
  longer has anything that opens them. *Settings → System status* warns if that ever stops being true.
- Disabling an account, resetting its password or two-step sign-in, or signing it out everywhere also revokes its API
  tokens, and they stay revoked if the account is enabled again.
- The API only returns a finding's team note to someone who may accept risks and annotate on that client.
- Assistants get a client's text only in fields marked as untrusted data, without hidden characters and cut to a safe
  length. Requests a browser sends to `/mcp` from another website are refused.
- The updater reads a release's server files from its signed image, after checking the signature, rather than
  downloading them from GitHub.
- The access log leaves out the secret in an auditor link's address. Client replies drop characters nobody can see.
- Only the portal's log shows the link for creating the first admin, not the worker's as well.
- The security page says to deactivate the app registration first when a certificate leaks, which can be undone.

## [2.7.0] - 2026-12-20

### Action required

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.6.5's.

### New Microsoft permissions

None.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made: migration 58 adds personal API tokens
for staff, and migration 59 adds the client portal's page choices and client replies. An install that already
has client accounts keeps showing them every page, report and evidence scheme they could open before, until
someone picks a set. Other installs start with the suggested set.

### Added

- **A read-only API for staff** (*Settings → API*, off until an administrator turns it on): staff with *API
  tokens* make a personal token on *Account → API tokens*, shown once, that expires (90 days by default, a
  year at most). Each request uses that person's current role and client grants. Client accounts and the
  public demo cannot use it. The guide is [Read-only API](v2/docs/api.md).
- **A curated client portal**: *Settings → Clients → Client portal* chooses the pages, detail reports and
  evidence schemes a client's people see, for every client, a group, or one client. Clients can mark a
  recommendation done on their side or ask a question; the team answers on the client's Client portal page,
  and open replies appear on Today. *See as this client* is a read-only preview. Nothing is written to a
  tenant, and marking work done does not close a finding. The guide is [Client portal](v2/docs/client-portal.md).
- **Conditional Access change history**: policy additions, edits and removals between consecutive collections
  over the last 90 days, with before and after values. Same-day reversals stay separate.
- **Message centre revision history**: changes to Microsoft 365 post titles, deadlines and other metadata
  over the last 90 days, for one client or across clients. Post bodies are not read.
- **Conditional Access session controls**: how often people must sign in, persistent browser, app-enforced
  restrictions, Cloud App Security and resilience defaults, per policy, with the policy state shown separately.
- **Mailbox auditing**: the Exchange organisation default beside the auditing flag returned for each mailbox.
  Off and unknown values stay visible even when the organisation check passes.
- **PIM role activations**: who activated an admin role through Privileged Identity Management, which role
  and when, from Admin activity. Only successful, completed activations count.
- **Conditional Access requires a compliant or hybrid-joined device**: a new Devices check, also shown on
  Conditional Access coverage. An enabled policy must require a compliant or hybrid-joined device across apps
  for modern sign-ins. A report-only policy, an excluded account or a grant that allows MFA instead does not
  qualify.
- **Charts you can select**: on a report with a trend chart, selecting a point shows the report as it was
  that day. On Activity history, selecting a day's bar opens Sign-in activity for the week to that day.

### Changed

- **The audit log add-on is easier to find**: *Settings → Audit log add-on* is its own page, App connection
  says whether it is on, every client is listed, and each client's Settings tab shows where that client has got.
- **All reports** puts Summaries, Custom reports, favourites and views on one line each, then the report
  areas in balanced columns, and reaches the foot of the window.

### Fixed

- In Modern, a client's pinned tab bar no longer covers the menu across the top when you scroll. Sign out
  lines up with Account, buttons beside a field with a hint line up with the field, the office board's footer
  buttons line up, and App connection's ID boxes are wide enough to show a whole ID. Compact gets the same
  form, board and ID-box fixes.

## [2.6.5] - 2026-12-20

### Action required

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.6.4's.

### New Microsoft permissions

None.

### Database upgrade

None.

### Changed

- **Clients looks the same in Compact and Modern**: a one-line guide under the heading, then the report picker,
  the client group and *Client tools* in one row. With a group picked, the guide says how many of its clients
  are shown. In Modern the figures sit in cards of their own, two to a row on a phone, where *Client tools*
  opens from the bottom of the screen.
- **The selected client is easier to see** in Modern: a bar beside its name and a filled arrow, with its
  details beside the comparison or, on a phone, below it.
- **Today and Accounts** lead with their sentence in a marked box, the switch between them shows which one is
  open, and each figure shows the arrow to the list behind it.
- **All reports** is one rectangular panel with the reports grouped by area; a long group scrolls inside the
  panel rather than spilling into extra columns.
- **Choosing a layout in the public demo**: the banner shows Compact and Modern each with a small picture and a
  note (Full table, or Compare & inspect), the one in use filled in, and switching keeps the report and filters
  you're on. *Account → Appearance* describes the two layouts in plainer words.
- **The website** previews the fictional monthly review beside the demo and install links, switching between
  its figures and its recommended next steps, and opens the product screenshot full size in a viewer that
  works with the keyboard. The PDF and the original picture still open without scripts.

### Fixed

- Long site addresses and paths in the monthly review's list of changes wrap on a phone instead of running off
  the page. Printed and PDF copies are unchanged.
- In a report compared across clients on a phone, the bar marking the selected client no longer covers the
  first letter of its name.
- The figures on Today and Accounts no longer lose their contrast for a moment when the device switches
  between light and dark.

## [2.6.4] - 2026-12-19

### Action required

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.6.3's.

### New Microsoft permissions

None.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made: migration 57 adds each person's saved
layout to their account. It starts empty, so everyone keeps the layout their browser already uses until they
save one.

### Changed

- **The two layouts are now called Compact and Modern.** Compact (the side menu and full client table) was
  Previous UI; Modern (the menu across the top and the client comparison) was Compare and inspect, and stays
  the default for staff. Pick one with the illustrated choices on *Account → Appearance*, beside light or dark
  and colour; the account menu no longer has a layout switch. A saved layout follows the person to every
  browser and device.
- **The public demo opens in Compact.** Its banner keeps the fictional-data and read-only notes, the layout
  choice and a link back to the website together, and changing the layout there only changes that browser.
  The monthly review shortcut follows the client selected in Modern, and the demo's Account page no longer
  shows account changes or sign-in setup.
- **The website** leads with a fictional branded monthly review, with a shorter product tour, full-size and
  phone-sized product views, and the demo and install guide on the first screen. Docs pages have clearer
  headings, stronger code contrast, scroll areas that work with the keyboard and a contents menu that adapts
  to the window.

### Fixed

- In Compact on a phone, the menu button is no longer also a link to the home page: it says Menu or Close, and
  the open menu scrolls when it's taller than the screen.
- A client's pinned header no longer runs past the page edge on a tablet-sized window, and the log folder on
  the Support page wraps rather than running off a phone screen.

## [2.6.3] - 2026-12-19

### Action required

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.6.2's.

### New Microsoft permissions

None.

### Database upgrade

None.

### Changed

- **Users with MFA** counts the people who can do MFA, as the MFA checks do: someone whose only method the
  tenant has since turned off no longer counts. The figure, and its change over 4 weeks, may move once after
  updating. Evidence packs say "can do MFA" in place of "have registered an MFA method".
- An open critical finding makes a client an E, even when it sits in a part that isn't graded, and the grade's
  sentence names that part.
- A monthly review where every check passed but some risks were accepted says so, rather than that every check
  passed.

### Fixed

- Partial admin-role or MFA collection no longer passes admin checks, resolves open findings, or invents role
  removals. Month-end shows those clients as not ready, and says why.
- A client is not graded A, and a strict scheme does not Pass, when required evidence is missing. A Not known
  override stays Not collected.
- Figures use the metric from the same collector run. An empty MFA collection does not keep the previous
  percentage.
- Across-client exports filter and sort before the 10,000-row cap, and say when results are truncated; a cut
  CSV starts with a line saying so.
- Unpriced licence waste is Not priced, not £0. Unread trials are not treated as paid waste.
- Previous UI's Clients page shows unpriced licence waste as Not priced too.

## [2.6.2] - 2026-12-19

### Action required

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.6.1's.

### New Microsoft permissions

None.

### Database upgrade

None.

### Added

- **A choice of layout** for each person: *Compare and inspect* (the new default) or *Previous UI*, the layout
  from before, on *Account → Appearance* and in the account menu. The choice is kept in that browser, and
  switching keeps the report, filters and sort you're on. Light or dark and colour stay as they are. The public
  demo has the same switch on its banner. Client reports, PDFs and emails keep the MSP's branding either way.

### Changed

- **Compare and inspect**, the staff portal's new layout. A short menu across the top (Today, Clients, Reports,
  Month-end, More and Settings) takes the place of the side menu, and the version now shows in the account menu.
  Clients, connection health, Today and MFA coverage compare a list, then show the selected item beside it; on
  Clients that's the client's findings, collection health and review PDF, and picking a report from *All reports*
  compares that report's figures for every client. *Full comparison* still shows every column. Searching for a
  client matches its words in any order, and connection health finds every client, not only those on screen.
- The default colour is now Harbour, in place of Ink. Anyone who picked a colour keeps it, and Ink is still
  offered.
- The website (officesentry.co.uk) has the same look, leads with a sample monthly review from fictional demo
  data, and has a menu for phones.

### Fixed

- Fixed across-client reports showing only client names in Compare clients and an empty Other figures panel.
  The selected report's figures now appear straight away. Insurance evidence compares In place and Gaps, and lists
  every control for the selected client.
- Settings on a phone stacks the connection health table rather than crushing its columns.
- *Open client* buttons wrap on across-client reports at laptop widths, and on Today and the Copilot report on a
  phone.

## [2.6.1] - 2026-12-19

### Action required

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.6.0's.

### New Microsoft permissions

None.

### Database upgrade

None.

### Added

- **Trimming a report table**: in a table's *Filter*, the eye beside a value leaves its rows out (rather than
  keeping only them); *Rows* keeps the first 10, 25, 50 or 100 rows in the table's order, for "the 10 biggest
  mailboxes"; and *Columns → Leave this table out* drops a table, which stays on the page folded with *Put back*.
  The PDF, XLSX, CSV, saved views, scheduled emails and Every row follow the same view; headline figures still
  count every row.
- **Team default views**: someone who can manage settings makes the view on screen a report's default for the
  whole team from *Views → Make this the team's default*. The report then opens on it for every client, and its
  downloads, scheduled XLSX attachments and Every row follow it (Every row without the row limit). *Reset* shows
  every row. *Settings → Report defaults* lists the defaults, opens each report across every client and removes
  them.
- **Audit log alerts** (*Settings → Alerts*, "Files and mailboxes", while the audit log add-on is on): a Teams,
  Slack or webhook post, or an Autotask ticket, when a client's audit records show mail forwarding set or a rule
  that forwards, copies or deletes mail, someone deleting 100 or more files in an hour, an admin opening someone
  else's mailbox, auditing turned off or a mailbox left out of it, a mailbox export, malware in a file or, if
  ticked, an Anyone link. Each is posted once, by the collection that first reads it.
- **Changes by email**: tick *Email these changes (and alerts) to the team contacts too* and risky changes in a
  client's tenant and audit log alerts also go to your team contacts, one email per client per collection, for
  teams without Teams or Slack.
- **Check a prospect** (from the Clients and Projects pages, for whoever can update projects): type a company's
  domain and see whether it's on Microsoft 365, how its people sign in and how well its email is protected
  (SPF, DMARC, DKIM, MTA-STS and TLS reporting), from public DNS and Microsoft's public sign-in pages only. The
  page leads with a verdict and what to raise, says why each point matters and what you'd do, and a branded
  two-page PDF goes to the sales meeting. Nothing is read from the prospect's tenant.
- **Dates and times** (*Settings → Branding*): the time zone times are shown in on pages, in emails and in client
  reports, with its abbreviation (14:37 GMT), and the date style: 16 Oct 2026 with a 24-hour clock, Oct 16, 2026
  with a 12-hour clock, or 2026-10-16. Until an admin picks one it's the server's `OFFICESENTRY_TIMEZONE`, so
  nothing changes on updating. Report tables keep their times in UTC, as their column headings say, and only
  their dates follow the style.
- **HIPAA Security Rule** evidence pack, under Data protection, for US healthcare clients and their business
  associates: the administrative, physical and technical safeguards Microsoft 365 can show (unique accounts, MFA,
  audit logs, encryption, sharing and how mail travels), judged from the data and marked required or
  addressable, with the risk analysis, training, contingency plans and business associate agreements as text to
  complete.

### Changed

- The staff portal is set in IBM Plex Sans, a sturdier face that reads clearly in dense tables, on plain cool
  grey surfaces in place of the warm greys. Client reports, PDFs and emails keep their look.
- Quieter tables and figures in the staff portal: sort arrows only on the sorted column, severity counts as soft
  squares rather than solid blocks, headline figures in the text colour with a status dot, no colour band down
  flagged rows, and one height for controls side by side. The Office board keeps its solid colours.
- Today, Accounts, Coming up, Updates and Activity history lead with their answer as a plain sentence rather than
  in a tinted box; Today's ledger shows each time once for lines at the same time; Month-end leaves out its
  figures and filter until a client is on a plan; and a client's grade stays beside its name on Clients.
- Typing a scheme's name (HIPAA, SOC 2, ISO 27001, UK GDPR, CIS, NIST CSF, Essential Eight) in the report search
  finds the Evidence page.

### Fixed

- 2.6.0 already included the fix for **Sign in to Microsoft** and **Update the app** stopping with "does not offer
  these permissions: BitLockerKey.ReadBasic.All" (#238), but its notes didn't say so. Microsoft spells it
  `BitlockerKey.ReadBasic.All`, and Office Sentry does too from 2.6.0, matching permission names without regard
  to case. If your app was registered by hand without it, press *Update the app* on *Settings → App connection*,
  then send clients still waiting the approval link from their *What's new* page.

## [2.6.0] - 2026-12-19

2.6.0 includes the fixes made after 2.5.0 (there was no separate 2.5.1 release).

### Action required

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.5.0's.

### New Microsoft permissions

- `AgentIdentity.Read.All` (application, read-only) for the new AI agents report: the AI agents with their own
  identity in Entra ID, their names, whether they're switched on, and which app made them and when. Never what they
  do or what anyone asks them. Each client approves it once from its *What's new* page; until then the AI agents
  report says it's waiting for the client, and nothing else changes. In GCC High, DoD and 21Vianet, where Microsoft
  doesn't say it's offered, setup doesn't stop without it and the report says it isn't offered there.
- Adding clients from Partner Center signs in to your own tenant with the delegated, read-only
  `DelegatedAdminRelationship.Read.All`, through Microsoft's own *Microsoft Graph Command Line Tools* app. Nothing
  changes in your app registration, and nothing is asked of your clients.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made: migration 51 keeps the Partner Center
customers you're picking from on your own sign-in for a day, migration 52 adds each client's own margin on licence
prices (starting at 0%, so no price moves), migration 54 adds each person's favourite reports, migration 55 removes
tables that only a database upgraded from an unreleased build can have (on any other database it changes nothing),
and migration 56 adds the Autotask PSA tables: each client's Autotask company, your company list and a record of
each ticket. There is no migration 50 or 53.

### Added

- **Autotask PSA** (*Settings → Autotask PSA*): a ticket in your Autotask for the alerts you choose (new findings
  from a severity you pick, risky changes in a client's tenant, a collection that starts failing, problems with
  Office Sentry itself), in the client's own Autotask company, with the priority following the severity and a
  link back to the client. Connect an API user, pick the ticket's status, priorities and optionally its queue,
  type, source and due time, and match each client to a company (exact name matches are suggested). A problem
  that lasts makes one ticket, and a note is added when it clears. A ticket Autotask didn't take is tried again
  for about 11 hours; *Recent tickets* shows each one with its number, and *Create a test ticket* checks your
  choices. The API user's secret and tracking identifier are stored encrypted. The only things Office Sentry
  writes are new tickets and notes in your own Autotask; nothing is written to a client's tenant.
- **Activity alerts** (*Settings → Alerts*, "Changes in a client's tenant"): a Teams, Slack or webhook post when
  someone makes a risky change in a client's tenant: someone given an admin role ("Contoso: bob@contoso.com made
  Global Administrator", or made eligible for one), a Conditional Access policy deleted, turned off or set to
  report-only, security defaults turned off, or a sign-in method removed from an admin. Read from the client's
  directory audit log at each collection, so they arrive by the next morning with nightly collection. Each change
  is posted once, with who made it and when, and links to the client's Admin activity report. All four are ticked
  until you change them; a client's first collection never alerts on what happened before it. *Send a sample
  change* shows what one looks like.
- **Add clients from Partner Center** (*Onboarding → Add from Partner Center*): Microsoft partners with GDAP sign
  in once in their own tenant and pick clients from their GDAP customer list instead of typing tenant IDs. Each
  customer shows its relationship's status and end date and whether your GDAP roles let you approve Office Sentry
  for it yourself (Privileged Role Administrator or Global Administrator). Customers already added, by tenant ID or
  by domain, are listed apart, and new clients can go straight into client groups. No token is kept, and nothing is
  read from any customer's tenant. Partner Center's *Export customers* CSV also imports as it is (its *Company
  name* and *Microsoft ID* columns).
- **Approve them myself** (*Onboarding*, for the clients you tick, and straight after adding from Partner Center):
  approve Office Sentry for several clients one after another, as their Global Administrator or through GDAP.
  Microsoft's consent page comes straight back to the list, and after each one that worked the next opens by
  itself after five seconds unless you stop it. Customers whose GDAP roles can't approve are left for their
  Global Administrator. Each approved client gets a link to its own Entra admin centre for the Global Reader
  step, and **Check again** confirms approvals and Global Reader by signing in.
- **Microsoft 365 Copilot** (Tenant and licences): who uses the Copilot licences a client pays for and in which
  apps (Copilot Chat, Teams, Outlook, Word, Excel, PowerPoint, OneNote, Loop), the share of people with Copilot who
  used it in the last 30 days with a trend, and a chart of how many used it each day over Microsoft's last 90
  days. How much each person used Copilot in the last 7 days: how many things Copilot did for them in every app,
  and on how many days (from Microsoft's daily Copilot report, a preview, so a day Microsoft doesn't give is left
  out). Unused Copilot licences (not used in 30 days, never used, or on a blocked account) with what each costs a
  month, licences bought but not assigned, and the busiest people without Copilot, to give an unused licence or a
  trial to. Licences given in the last 14 days aren't counted as unused yet. Suites that include Copilot, such as
  E7, count as Copilot but aren't costed on their own. Not offered in GCC High, DoD or 21Vianet.
- **AI agents** (Devices and apps): the AI agents with their own identity in a client's Entra ID (Microsoft Entra
  Agent ID), built with tools such as Copilot Studio or Azure AI Foundry. For each one: which app made it, its
  blueprint, when it was made, whether it's on, off or switched off by Microsoft, the permissions it holds on its
  own, its admin roles and who consented for it. Agents that can read mail or files or change the directory on
  their own, hold a powerful admin role, or that Microsoft has switched off are flagged, and a second table lists
  everything each agent can reach. It needs the one new permission above.
- **Outlook and mail apps** (Email): which Outlook release each person connects with on Windows and Mac, with
  anyone on a version Microsoft no longer supports flagged (Outlook 2016 and 2019 ended on 14 October 2025,
  Outlook 2021 on 13 October 2026) and whether their licence already includes the desktop apps to move to
  Microsoft 365's Outlook. Also who fetches or sends mail with POP, IMAP or SMTP apps, such as a phone's own mail
  app or a scanner sending as someone, and every mail app each person used in the last 30 days. It comes from
  Microsoft's email apps usage report, so unlike Legacy sign-ins it doesn't need Entra ID P1.
- **Licence features** (Tenant and licences): what a client's licences actually cover. Each feature Office Sentry
  reports on (Entra ID P1 and P2, Intune, Defender for Office 365 P1 and P2, Exchange Online, SharePoint) with
  whether it's covered, the licences that provide it, how many active accounts hold it, and the reports and checks
  that have nothing to show without it; every licence with the features inside it; and the reports and checks this
  client's licences leave out. It has a rollup across clients and the usual downloads. A report a client's
  licences leave out is tagged *Needs Entra ID P2* (or whichever it is) on the client's Reports tab and in the
  report menu, and its page says the licence is missing, with a link to Licence features.
- **Licence prices fill themselves in.** A licence's price is your own price for it when you've entered one, else
  Microsoft's list price, plus your margin. Microsoft's US list prices are built in and dated (as of 1 July 2026,
  updated in a release when Microsoft changes them); they apply when the currency is US dollars and a tick box
  turns them off. Your margin is one percentage covering what your reseller adds and what you add, applied to every
  price, negative for a discount. A client on a different reseller or a discount can have its own margin, which
  replaces yours on its licences. *Settings → Licence prices* shows Microsoft's list price beside your own, the
  price each report will use and why, and the clients with their own margin.
- **Import your reseller's price list** (*Settings → Licence prices*), pasted or uploaded, in any currency. The
  columns don't have to be in any order: the headings on the first row say which holds the licence (a product
  name or a part number, matched through wording like "NCE" or "Annual commitment") and which holds the price, and
  a year's prices are divided by 12. Every row is shown with what it matched and what will change before it's
  saved. Licences, Licence right-sizing, Subscriptions, Licence changes and Microsoft 365 Copilot say where their
  prices came from, for your team only: clients, PDFs and downloads never see the margin.
- **Our work this quarter** on the Clients page: what the team got done across its clients over the three months
  ending this one, or the three before. Findings fixed (and how many were critical or high), risks accepted with
  the client, whose Secure Score went up and how many unused paid licences were cut, by client, by month, by check
  and by the person each fixed finding was handed to. Download it as an XLSX, as a branded PDF for the management
  meeting, or as a PDF without client or team names to show a prospect.
- **Over time** (*Clients*, a new summary beside Checks): one measure for every client side by side, month by
  month over the last year: open critical and high findings, Secure Score, users with MFA or unassigned paid
  licences. Each value is taken at the month's end, shaded from unshaded (good) to red and always shows its
  number. The clients that slipped come first, with how many improved and slipped and the total or average across
  them. XLSX and CSV downloads have every month; a phone shows the last three. Built from what Office Sentry
  already keeps, so it fills in straight away from past collections.
- **Office board** (*Office board* on the Clients page, `/board`): every client on one dark, full-screen page for
  the office TV, without the menu. Each client is a tile with its grade, open critical and high findings and
  Secure Score, or a word when something needs someone: new critical or high findings in the last day, *Not read*
  when its collection failed, *Out of date*, *No access yet* or what's due this week. Those come first, worst
  first, under five figures for the day: new critical and high findings, clients read in the last 36 hours,
  what's due this week, lines not handed to anyone and what was fixed this week. The page reloads itself every 5
  minutes, and when there are more clients than fit the screen, the quiet ones take turns. It follows the client
  group you pick, and shows each client only what the account signed in on the TV may see.
- **Today's ledger by email**: a morning email for the MSP's own team, every weekday at the hour you choose, set
  up from *Email reports* for every client or one group. It leads with Today's sentence ("2 things need someone
  today: …"), three figures (new critical and high findings, collections failing, due this week), then up to 25
  lines since the last email, worst first, and what was seen before and is still open. Monday's covers the
  weekend. Snoozed lines are left out, and it never goes to a client contact.
- **Handed to you**: the lines handed to you sit together at the top of Today, above the ledger, with who handed
  each one on. A client's Findings tab has a *Handed to me* view of the open findings handed to you there, which
  keeps the sheet, filters and downloads, and each finding row tells staff who holds it. Who holds what stays with
  the team: never in a report, a download's columns or a client account's pages.
- **Client documentation**: a new starting point for custom reports that documents how a client's Microsoft 365
  is set up rather than how it's doing: domains and DNS, admins, Conditional Access, sign-in methods, tenant
  settings, trusted organisations, mail rules, shared mailboxes, distribution lists, licences and what they cover,
  apps, Intune, devices, Teams and SharePoint, one **Documentation section** block each, without the to-do lists.
  Send it monthly and the newest copy in the client's Report history is always current.
- **Favourite reports**: *Favourite* on a detail report puts it in your favourites, listed first in the "All
  reports" menu and on the Reports tab of every client where you can open it, in the order you starred them (up
  to 30). They're your own, not shared with the team.
- **Recent clients** in *Switch client*: the client you're on and up to five you opened last come first, kept in
  the browser for your account.
- **Copy** on every report table and on Findings puts the rows shown on the clipboard as a table, to paste into a
  ticket, an email or a spreadsheet. It copies what the search and filters leave, with the check first on grouped
  tables.
- **Keyboard shortcuts** for staff: `j` and `k` move through a table's rows, `Enter` opens one (Findings opens it
  in the side sheet), `g` then a letter goes to a page in the menu (`g c` Clients, `g r` Reports, `g s` Settings),
  and `?` lists them all.
- The Admin activity report lists security defaults being turned on or off (marked for a second look when they're
  turned off) and people removing their own sign-in methods.
- Guests and sharing has a **From** column with the organisation each guest comes from, to filter on.
- Distribution lists shows which lists are **hidden from the address list**.
- Mailbox size trend has **Months until full**, the forecast as a number to sort and filter on, beside the
  forecast date.

### Changed

- **The staff portal looks like a working admin console**: one sans-serif typeface throughout instead of serif
  titles and figures, smaller page and card titles, headline figures in one compact bordered panel, denser tables
  with plain grey column headings, severity as small tinted tags, and tighter tabs, buttons, forms, report library
  and Today page. Colour themes, the report menu, navigation, and client reports, PDFs and emails are unchanged.
- A client's overview draws each figure's last 90 days as a small line beside the number, and Needs attention opens
  with one bar showing how the open findings split by severity, with the counts beside it.
- Staff pages drop the sentences that explained how to use them ("Select a column heading to sort…", "Open a row
  for its evidence…") and keep only what the figures mean, where the data comes from and what's left out.
- **Generic JSON alerts carry a severity and a key**: every alert says how bad it is (`severity`, `critical` to
  `low`, or `info`) and carries a `key` that stays the same for the same problem (a collection that keeps failing,
  a certificate, a system problem), with `resolves: true` on the message that says it's over, so a ticketing
  system can update one ticket instead of opening another.
- Licence waste, right-sizing savings, unused Copilot licences, renewals, the month-end review and the Accounts
  page cost licences at each client's own margin, and follow a margin change rather than showing a figure from
  before it.
- A table's search shows how many rows match in the heading's count ("3 of 174"), keeps a group's heading while
  any of its rows match, and says when nothing does.
- The Onboarding list's footnote points GDAP admins to *Approve them myself* instead of the docs.
- A PDF cover with more than 12 contents entries lists them in two columns, so they stay clear of the cover's foot.

### Fixed

- Search and the jump box offer a domain only to people who open Email reports, since a domain opens the Domains
  report; an account manager was offered domains that opened a "not allowed" page.
- Today speaks only of what the person sees: a role without security findings no longer reads "no new critical or
  high findings" or sees a 0 for them, its note on what's new and its empty list name only findings, collections
  or due items it can see, a role that sees none of them reads "Nothing to show" instead of "All clear", and the
  Today/Clients switch only shows when there are two pages to switch between.
- **Sign in to Microsoft** (creating the app) and **Update the app** stopped with "does not offer these
  permissions: BitLockerKey.ReadBasic.All": Microsoft spells it `BitlockerKey.ReadBasic.All`, and Office Sentry
  now does too, and matches permission names without regard to case as Microsoft does. A client that had
  granted it no longer shows it as both waiting for approval and an extra permission, and its BitLocker
  recovery keys are read again. If your app was registered by hand without it, press *Update the app* on
  *Settings → App connection*, then send clients still waiting the approval link from their *What's new* page.

### Security

- Pillow 13.0.0 (from 12.3.0), Brotli 1.2.1, certifi 2026.10.23 and setuptools 84.2.1, past the advisories
  published for the versions before them. Pillow is what draws the charts and images in PDF reports.
- dnspython 2.9.2 (from 2.9.0), past the advisory published for 2.9.0. It looks up each client domain's SPF,
  DMARC, DKIM and MX records.
- The image runs Python 3.12.16 (from 3.12.15) and takes Debian's security updates as it's built, so it ships
  OpenSSL, zlib and apt past the advisories published for the versions in the previous base image.

## [2.5.0] - 2026-10-17

### Action required

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.4.1's.

### New Microsoft permissions

None.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made: migration 48 adds a note, who a finding
was handed to and until when it is snoozed to each finding. Migration 49 adds a table for hand-offs and snoozes
on Today's lines that aren't findings, and two columns to each person's account for when they last opened
Today.

### Added

- **A sheet for every finding.** Every row of a client's Findings tab opens the finding's sheet beside the
  table (above it on a phone): the evidence behind it (for an account, the facts from its page), its history,
  where else the same check fails across the clients you see, the fix as numbered steps, and the project it
  belongs to. Each finding has its own link. **Copy for a ticket** puts ready-made ticket text on the
  clipboard, and **Email the contact** opens a prefilled email to the client's contact in your own mail app;
  Office Sentry sends nothing itself. The team can keep a note on a finding and hand it to a colleague who
  sees that client. Notes and hand-offs never appear on a client's pages, in reports or in emails, and note
  text isn't kept in the activity log.
- **A grade for every client.** Each client gets a grade from A to E, worked out the same way for everyone:
  the worst of five parts (admin accounts, sign-in and accounts, mail, devices, sharing and apps), where a
  part's grade is its worst open finding after accepted risks are set aside, and a part is only graded when at
  least half its checks could run. The grade sits beside the client's name on every page about them, shows on
  the Clients page and leads the Overview's figures. Its own Grade page shows what moves each part, the grade
  at each of the last twelve month-ends and how the client compares with your other clients of about the same
  size, without naming any of them. Staff with *Security findings and reviews* see it; the rules are in
  [v2/docs/client-grades.md](v2/docs/client-grades.md).
- **A client's year on one page.** *Timeline*, under a client's Changes tab (staff only), lays out the
  client's year month by month for a review meeting. Each month opens with a one-line summary (new and fixed
  findings, Secure Score and MFA then and now, admin changes, reports sent, failed nights) and links to What
  changed for its dates. Under it are dated entries: findings found, fixed, come back and accepted; admin
  changes worth telling a client about, from the activity history; reports sent and month-end approvals;
  month-end notes and next steps; failed collections; and the client's own milestones. Beside it, Secure
  Score, MFA, open critical and high findings and unassigned paid licences at each month's end. Filter by
  kind, look back 12 or 24 months or everything kept, and download it as PDF, XLSX or CSV. Each person sees
  only the parts whose report they can open on that client.
- **Jump box.** Press `/` (or Ctrl+K, ⌘K on a Mac), or click the menu's search box, and type a few letters to
  land on a client, a report for a client ("north mfa"), a report across every client, a custom report, one of
  your saved views, a page, a setting, or a person, mailbox, forwarding address, site, app, device or domain.
  Add `pdf` or `xlsx` for the report's file ("north mfa pdf"). On a client's page, a report typed on its own
  opens for that client first. Enter opens the highlighted row, the last row searches everything, and the
  places opened last show while the box is empty. It only offers what you can open.
- **Hand a line on Today to a colleague, or snooze it.** Anyone who can annotate a client's findings can hand
  a line to a colleague who sees that client, or snooze it until tomorrow morning or for a week. A finding
  line hands on or snoozes every open finding behind it, so the finding's sheet shows the same; a failed
  collection, a client waiting for access or a Coming up item keeps its hand-off until the line clears.
  Snoozed lines leave the list and the counts and wait in a Snoozed card at the foot of the page. Every
  hand-off and snooze is in the activity log.
- **Today shows what was fixed.** The critical and high findings fixed since yesterday, one line per client,
  and a Fixed tile, so a quiet morning says what the team's work did.
- *Search all clients* finds clients by name or domain: the matching clients you can see come first, in a
  Clients group that opens each one's overview, above what was found inside them.
- A client's Custom reports page shows what each report is for, when it last changed and which of the
  client's emails already send it, with a **Send on a schedule** button that opens a new scheduled email for
  that client with the report ticked.
- Guests: the Guest accounts table has a Name column after the address, on the page and in every download.
- SharePoint sites: the All sites table has an Address column, kept in downloads and left off the page until
  shown.
- Devices: the Operating systems table has a *What it means* column with each Windows release's support
  advice, once per release.
- SECURITY.md has a diagram of how data flows from a client's tenant through Office Sentry, a table of what is
  kept where and how each part is protected, and *How security is checked*: the tests and scans that guard
  security on every change. DEPLOY.md says what sets the length of the night's collection, with figures from
  a simulated 200-client night.

### Changed

- **One Clients page.** The Clients page and All clients are one page. **Clients** lists every client worst
  first with the monthly review's figures, each client's data health, its review as a PDF, sorting, a filter
  box, totals and PDF, XLSX and CSV downloads, and its *All reports* menu shows any other report for every
  client the same way (Every row and Checks keep the Clients heading). The All clients menu entry is gone;
  `/across` and `/across/review` open the Clients page, and every other address and download is unchanged.
  Columns follow what the viewer may open, so first-line roles get the page with the people columns. Accounts
  keeps its place as a Home page, its table titled "By client".
- **Today is a ledger of what changed overnight.** One list across every client the person can see, worst
  first and newest first (Critical, Failed, High, Now, Waiting, Out of date, Retrying, Due this week, Fixed),
  each line with the time it happened in the person's time zone, the client, what it is and a link to it,
  instead of a card per client. Findings of one check on one client are one line, and older critical and high
  findings, failed collections and clients still waiting for access sit under a "Seen before" divider.
  What's new since your previous visit sits above a line where you last looked (the last day on your first
  visit), and opening Today again within two hours keeps the line where it was.
- **Custom reports.** Report designs are now called custom reports everywhere (the pages, the Month-end
  buttons, the editor, the docs and the website) and live under Reports. The Reports page opens with the
  MSP's custom reports and the person's saved views, with "New custom report" beside them, and a client's
  *All reports* menu lists them in two groups of their own. Report plans and client email schedules list
  custom reports under their own heading, between the summary and detail reports.
- **A client's Reports tab opens on its report catalogue** (the summaries, your custom reports and saved
  views, and every detail report by area, with a search box) instead of the first detail report; a report
  that isn't there, or that you can't open, shows the catalogue too. The Overview's Reports card is the same
  list.
- **Accept risk** moved from the Findings table into the finding's sheet; Undo stays on the accepted risks.
- **Finding your way.** The menu lights the entry a page belongs to on every page (a person, mailbox, group or
  site, a run, a schedule, search results, custom reports and the rest), and the Account link lights on the
  account pages. Every browser tab ends with your company's name. Every settings page opens with a Settings
  heading above its area tabs, and a page opened from another shows where it came from above its title
  (Roles ← Users, a run ← Data collection, Report history ← Emailed reports, Recommended projects ← Findings
  and so on). The schedule preview's Back button is gone; the back link above the title does the same job.
  The account page is called "Account", as the menu calls it, and every page with no clients to list says
  "No clients yet" or "No clients to show", as the Clients page does.
- **Downloads.** Every download is named the same way: the report's key, the table's name only when the
  report has several, then the client, or `all-clients` (`clients-<group>` for a group). Downloads from the
  Clients pages, the checks matrix and What changed start `all-clients-` instead of `all-tenants-`. Emailed
  attachments and Report history keep their names. In every CSV and workbook the Flag or Severity column
  comes first, capitalised as on the page ("High"); sheet names longer than Excel's 31 characters are cut at
  a word; counts of 10,000 or more have a thousands separator in workbooks; and a client's What changed
  workbook says on its Summary sheet what it holds.
- **Report pages behave the same way everywhere.** Every Download link explains its format the same way; the
  checks matrix downloads cover the category it shows; Every row uses the same Views menu as a client's
  report; a column of numbers or sizes sorts rather than filters unless its report asks for a filter, and
  filter values sort smallest first ("9.9 GB" before "10.7 GB"); a note that says the same thing under every
  row is said once above the table (downloads keep the column); "To review" counts each flagged item once
  across a report's tables; and a report's description and notices keep to about 70 characters a line. What
  changed has its Download control at the right of a title row, as on every report page.
- **Cross-client PDFs.** Every row PDFs have a cover with Prepared by, Date and the number of clients, and
  your internal footer, instead of one client's collection date and tenant; the workbook's Summary gives the
  number of clients. The Clients PDF cover no longer repeats the report's title.
- **Email reports.** Mailbox size trend writes the date it compares with like the rest of the page, and a
  forecast more than two years away says "More than 2 years away". Mail forwarding says who the default
  outbound spam policy covers. Mailbox permissions lists each person's mailboxes and each mailbox's people in
  the same order. Email domains says "Not needed" for DKIM, MTA-STS and TLS-RPT on a domain that receives no
  mail, instead of "n/a".
- **Identity reports.** All users, Guests, Inactive accounts, Conditional Access and Trusted organisations
  and locations say exactly what their figures count; Inactive accounts lists guests by their own address,
  not the `#EXT#` sign-in name; and Hybrid names a domain's services in words (Email, SharePoint, Teams and
  Skype for Business, Sign-in and so on) instead of Microsoft's internal names.
- **Files, devices and tenant reports.** SharePoint sites, its Largest sites chart and its Sites shared outside
  and Inactive sites tables name each site instead of showing its whole address, and "Microsoft's figures as
  of" reads as a date. The Devices report's Problems column is a list of short items ("Not compliant", "Not
  encrypted", "Windows 10 past support") that the filter offers one by one. File and folder permissions leaves
  an expired link's Days left blank; Apps and consents gives every Risk value as a level with what earns it
  ("High: Mail.Read"); and Site access says how its access levels relate to SharePoint's own.
- The monthly review's New, Changed and Fixed tags are 12 px, a list of choices inside a card no longer draws
  a second box, and small-caps labels are spaced a little less.
- **The public demo looks like a real tenant.** Automatic replies are read for every mailbox and mailboxes
  carry holds; shared and room mailboxes have their directory accounts; one client has Entra ID P2, so Risky
  users has data; accounts, password ages, guests, deleted users and sign-in locations look as a real
  tenant's do; people use SharePoint; and the audit log add-on is on with six days of file and mailbox
  activity, so Files and mailbox access can be seen. Demo data only: a new install still starts with the
  add-on off.

### Fixed

- Mailbox size trend no longer fails for a mailbox growing by a few bytes a month.
- Email domains' Published records says "None" for a domain with no MX record, and "Couldn't check" when the
  lookup failed, instead of an empty cell.
- Sign-in activity dates its window as the page does ("since 9 Oct 2026"), not as an ISO date.
- A group's page linked to SharePoint storage by the site's address, which matched nothing; it now finds the
  site by name.
- The detail-report workbook's file name is quoted in the download header like every other download's, so a
  client name with a comma or semicolon can't break it.
- A signed change with a unit ("+6.5 GB") is no longer prefixed with an apostrophe in CSV downloads; a bare
  signed number still is, since Excel would read it as a formula.
- A table too long for the rest of a PDF page starts on that page under its heading instead of leaving the
  page above half empty, and its last two rows stay together.
- A long word in an evidence page's text to paste, such as a guest's sign-in name, wraps on a phone instead of
  running off the card; the finding sheet's links to other clients are underlined, not told apart by colour
  alone.
- A page's "nothing here yet" heading follows the page's title in a screen reader's heading list.
- Every row's Views and Download controls no longer drop under the description on a laptop.

## [2.4.1] - 2026-10-16

### Action required

None. `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are the same as 2.4.0's.

### New Microsoft permissions

None.

### Database upgrade

No.

### Changed

- **A calmer default colour, called Ink.** The portal, the demo and the website now use plain grey paper,
  a light menu and one blue-black ink for links and buttons, so colour is left for findings and status.
  Bottle green, 2.4.0's default, is still on each person's Account page (*Appearance*) with navy, claret,
  graphite and plum. Anyone who picked one of those keeps it; anyone who had picked bottle green picks it
  again there.
- **Reports and emails for an MSP without a brand colour** use the ink (`#2b4a6b`) instead of bottle green.
  A colour set under *Settings → Branding* stays as it is. Emails' text and lines take the same plain greys
  as the reports.
- **A redrawn mark**: a solid shield with its tick cut out, on a flat ink square, in the menu, the browser
  tab, the website and its link preview.

## [2.4.0] - 2026-10-16

### Action required

- **Five new read-only Microsoft permissions** (below): after updating, press **Update the app** under
  *Settings → App connection* (or run `update-app`), then send each client the approval link from its
  **What's new** page under *Onboarding*. A client that hasn't approved 2.2's permissions yet is asked for
  those too, with the same link.
- **If you set up off-site backups** ([v2/DEPLOY.md, "Off-site backups"](v2/DEPLOY.md#off-site-backups)):
  download this release's `jobs.sh` into the `deploy` folder next to `docker-compose.yml`, then run
  `OFFICESENTRY_DIR=$PWD bash deploy/jobs.sh schedule` there again. The crontab lines the old one wrote never
  ran on an install in `/opt/officesentry`, so there was no off-site copy and no Sunday restore drill. The
  Update button doesn't change this file.

### New Microsoft permissions

Five read-only application permissions, released together so each client approves once ([v2/DEPLOY.md, "When
a release adds permissions"](v2/DEPLOY.md#when-a-release-adds-permissions)). Until a client approves, everything
else keeps working and the reports that need them say they're waiting for approval. Microsoft 365 operated by
21Vianet has no Defender alerts or incidents in Microsoft Graph, so apps and clients there aren't asked for
those two.

| Permission | API | For |
|---|---|---|
| `DeviceLocalCredential.ReadBasic.All` | Microsoft Graph | Which computers back up their local admin password with Windows LAPS (never the password) |
| `SecurityAlert.Read.All` | Microsoft Graph | Microsoft Defender's alerts |
| `SecurityIncident.Read.All` | Microsoft Graph | Microsoft Defender's incidents |
| `ServiceHealth.Read.All` | Microsoft Graph | Microsoft 365 service status, outages and advisories |
| `ServiceMessage.Read.All` | Microsoft Graph | Message centre posts about upcoming changes |

The new audit log add-on is a separate app with one permission, `ActivityFeed.Read` on the Office 365
Management APIs, and is only ever approved by clients you ask.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made: migration 44 marks each app connection
as the shared app or the audit log add-on's, and adds a table for each client the add-on was asked for.
Migration 45 adds a column that keeps each approved month-end report's commentary, recommendations and notes
as the client was given them; months approved before the update show the month as it is now, as before, until
they're issued again. Migration 46 adds two columns to each collection run, saying when a failed run is tried
again by itself and which failure a run tries again for. Migration 47 adds each person's appearance (light,
dark or the device's setting, and their colour) to their account.

### Added

- **Audit log add-on: who deleted, downloaded or shared a file, who opened someone else's mailbox, and who
  created that inbox rule.** An optional second app, "Office Sentry audit log add-on", reads each approving
  client's Microsoft 365 audit log for SharePoint, OneDrive and Exchange through Microsoft's Office 365
  Management Activity feed, every night, and keeps about 70 kinds of record in the activity history (files
  opened or edited and mail read by its owner are left out; email subjects are never stored). A new **Files
  and mailbox access** report leads with figures for the last 30 days and a **Needs attention** list (an admin
  opening someone else's mailbox, forwarding, rules that forward or delete mail, anyone links, auditing turned
  off, mailbox exports, malware, mass deletes), then a table per kind of activity; each person's Timeline and
  the client's Activity history page show the records too. It's off until an admin creates the add-on's app
  under *Settings → App connection → Audit log add-on* (a device sign-in, or by hand), then each client is
  asked from its *Settings → Audit log add-on* page with a link, email text and a one-page pack, and the
  onboarding tracker's **Audit log** column shows where each client has got (Not asked, Sent, Approved, On,
  Off). Every request it makes only reads, apart from the feed's own *start* and *stop*: start is sent only
  once a client an admin asked for has approved, and stop when the add-on is switched off for the client, the
  client is deleted, or Microsoft says part of the client's feed was turned off (the rest is stopped too).
  Neither changes anything in the client's tenant. The report is only there for clients the add-on was asked
  for. Switched off for the install, the add-on is hidden everywhere, people's Timelines, report designs and
  scheduled emails included. Records are kept for 2 years by default (*Files and mailbox events* under
  *Settings → Data retention*). See [v2/docs/audit-log-addon.md](v2/docs/audit-log-addon.md).
- **Is the client's audit log on?** The onboarding tracker has an **Audit log** column saying whether each
  client's Microsoft 365 audit log is recording, and a new check, *The Microsoft 365 audit log is on*, fails
  (high) when it isn't, with where to turn it on in Microsoft Purview. Without it nobody can find out who
  deleted or shared a file, opened someone else's mailbox or created an inbox rule. It's read with one more
  read-only Exchange command, `Get-AdminAuditLogConfig`, under the Global Reader role clients already gave,
  and the CIS benchmark pack judges its audit log search recommendation from it.
- **Security alerts report and check.** Microsoft Defender's open incidents and alerts, most severe first,
  with who is dealing with each and the accounts and devices each names, then the alerts resolved in the last
  30 days and what they turned out to be. Its figures count open alerts, high severity ones, alerts nobody has
  picked up and open incidents. A new check fails while a high or medium severity alert is open. Office Sentry
  keeps an alert's accounts and devices, never the email, file or command behind it.
- **Service health report.** Whether each Microsoft 365 service is working for the client, Microsoft's open
  outages and advisories and those resolved in the last 30 days, and the message centre's upcoming changes:
  those with a date to act by first (flagged when due within 30 days), then major changes, then everything
  else posted in the last 30 days.
- **Windows LAPS on the Devices report**, with a check: which Windows computers back up their local admin
  password in Entra ID, when it was last backed up and when it next changes. Entra joined computers without a
  backup are flagged; hybrid joined ones may back theirs up to on-premises Active Directory, so they're listed
  but not flagged. Never the password itself.
- **Installed apps report.** Every app Intune has found on managed devices, most installed first, with each
  app's versions newest first. Remote access tools (AnyDesk, ScreenConnect, TeamViewer and others) are listed
  first and flagged, since attackers install them too. Needs Intune; no new permissions.
- **Trusted organisations and locations report.** The cross-tenant access settings: what other
  organisations' people can do here, as guests and in Teams shared channels, whether their MFA and devices
  are trusted, and each organisation with settings of its own. Then every Conditional Access named location
  with the policies that include or leave it out. Trusting every organisation's MFA by default and wide IP
  ranges marked trusted are flagged. No new permissions.
- **Headline figures on nine more reports.** Admin activity, Apps and consents, Conditional Access coverage,
  Guests and sharing, Tenant settings, Email domains, Groups and Teams, Devices and Hybrid identity now open
  with their key numbers, each opening the rows behind it, with a 90-day trend where Office Sentry keeps one.
  Their **All clients** pages compare those figures across clients (changes to review in the last 30 days,
  accounts MFA isn't required for, domains without DMARC enforced, teams without an owner, devices not
  compliant or not encrypted, directory sync that stopped) instead of counting each table's rows.
- **A collection that fails because Microsoft was busy is tried again by itself.** A data source that failed
  for a reason that passes by waiting (Microsoft throttling, a server error or outage, no answer at all, or the
  worker restarted mid-run, as an update does) used to wait for the next night, so a bad few minutes at 02:00
  left a client a day out of date and flagged on the month-end queue. It's now tried again about 20 minutes
  later and once more two hours after that. The Data collection and run pages say when, Today and the client
  list show it as a warning rather than a failure, and a collection-failure alert waits for the last try.
  Failures someone has to fix first (a permission, a licence, the certificate) aren't retried.
- **Every install backs itself up every night.** The worker now makes the nightly database copy itself, at
  03:30 in Office Sentry's timezone, into `/data/backups`, keeping 7, so an install nobody added a crontab
  line to has backups too. `OFFICESENTRY_BACKUP_CRON` changes when (or `off`) and `OFFICESENTRY_BACKUP_KEEP` how
  many. A server that already runs the `backup` command every night (the off-site job, the crontab line in
  DEPLOY.md, the cloud-init file, the Kubernetes CronJob, a NAS task) keeps doing so, wherever it writes, and
  the worker leaves those nights to it, stepping in if that job stops. The worker only ever deletes copies it
  made itself, so such a job keeps as many as its `--keep` says.
- **Switch client**, beside every client's name, opens the page you're on for another client you see (within
  the group you picked), with a box to find one by name. From an account, mailbox, group or site it opens
  that client's list instead.
- Press **/** (or Ctrl+K, ⌘K) on any page to search all clients.
- **Appearance** on each person's Account page: light, dark or the same as the device, and for staff a colour
  for the menu and buttons (bottle green, navy, claret, graphite or plum). Only their own screen changes;
  client reports, PDFs and emails keep your branding.
- **The sign-in page says who to ask.** Under the sign-in card, "Trouble signing in? Contact Harbour IT at
  help@... or 0161 ...", from the Branding page's support details, else the contact line the reports carry.

### Changed

- **A new look.** Office Sentry has a design of its own: text in Source Sans 3, page titles and headline
  figures in Source Serif 4 with figures that line up, a stone background, a bottle-green menu and ruled
  cards instead of floating ones, in light and dark. Client reports and their PDFs use the new type and
  still take your branding colours. Both fonts ship with Office Sentry, so nothing is fetched from
  elsewhere. [DESIGN.md](DESIGN.md) describes the look for anyone changing a page.
- **Figures, tables and severity in the new look.** A page's headline figures read as one ruled line led by
  its main figure, table headings sit on an ink rule, the open tab is underlined, and severity has one shape
  everywhere: a small square in its colour and its word (Critical, High, Medium, Low). Counts are plain
  figures and tags have square corners. Client reports and PDFs are unchanged. The browser tab icon is
  bottle green too.
- Emails are in the reports' colours: stone paper, green-black text and the reports' severity colours, with each
  severity tag in its level's colour on a soft background. They keep the MSP's colour for the band and the
  button, and the system's fonts.
- Reports, the client portal and emails for an MSP that hasn't picked a brand colour use the new bottle green
  instead of the old blue. A colour an MSP has saved stays as it is.
- **A client's home page leads with where they stand**: the month's verdict, the account manager's note once
  the month is approved, and buttons for the monthly review, its PDF and the two-page summary. Under it, the
  MSP's own "What we recommend next" with each one's status and target, else what needs attention, led by
  what was found ("1 admin without MFA") rather than the check's goal.
- **The report email carries what the attached review does**: the verdict, the account manager's note ("From
  Harbour IT") and their recommendations (else the top failing checks), in the HTML and the plain text.
- **The verdict names the most urgent item** under it ("Most urgent: 1 admin without MFA"), on the review's
  cover, report designs, the client's home page and the email.
- **The two-page summary is two pages.** The summary PDF's cover is a band on page one, without a contents
  list, so it's two pages with the account manager's note and recommendations, not three or four.
- **A quarterly review compares with the start of the quarter.** A design with the quarter's blocks says
  "Compared with 1 August", and its summary, key figures and What changed run from then, not from four weeks
  ago.
- **Check advice reads right to the client too.** "Review each app with the client", "the client's data" and
  "Waiting for the client to approve" no longer reach a client's report, and admin MFA's advice no longer says
  "each listed admin" where nothing is listed.
- Charts of findings found and fixed name the first month and each January in full ("May 2026"), admin
  activity in What changed gives dates in words ("6 Oct 2026"), and a quarterly review's Coming up shows
  "Now" for what needs attention now.
- **Settings** are in four areas, Clients, Reports and email, Team and System, shown as tabs with the open
  area's pages under them the way a client's pages are, instead of one row of fourteen links. Settings in the
  menu opens Client settings.
- Removing or deleting something, pausing or archiving a client, and signing people out now ask in the
  portal's own dialog (light or dark like the page, the risky button in red) instead of the browser's
  "127.0.0.1 says" box. Removing a report plan or a report design asks too; they didn't before.
- A pressed Save, Send now or Approve button shows it's working and ignores a second press until the next
  page arrives, so a slow page can't send a form twice.
- Messages after an action carry an icon (a tick, or a warning sign) as well as their colour.
- **An account's page** puts its open findings under the account's details, beside Needs attention, so the
  first screen is two even columns. Account, mailbox, group and site pages link back to their list with
  "← People", "← Mailboxes" and so on.
- **Month-end**'s arrows name the month they open ("← September", "November →").
- **Size by month** on a mailbox page, **Storage by month** on a site page and **Total size by month** in
  Mailbox size trend name their months ("October 2026" rather than "2026-10").
- The **Activity log** says what changed in words: "jordan.desk: allowed Refresh data for Fabrikam Dental
  Group" rather than "+collect@2", and an evidence answer names its question. The CSV keeps the rows as they
  were written.
- **Offboarding** also names the client sign-in app and the audit log add-on's app, when the client may have
  approved them, in the steps and in the text to send the client.
- **Email reports**: Set up a digest, Set up the weekly email, Email a saved view and Turn on alerts are plain
  buttons, so the page no longer has four main actions.
- The **Activity log** download adds a "What happened" column, each row in words as the page reads it ("User
  access changed: jordan.desk: allowed Refresh data for Alpha Ltd"). The columns before it stay as they were,
  so spreadsheets built on the file keep working.
- **What's new** lists every new permission a client hasn't approved, from earlier releases too, and the notes
  on reports and the client's health say which release added each ("added in Office Sentry 2.2 and 2.4").
- **The worker's nightly rebuild does about 40% less work.** What changed's three periods and every report's
  All clients row now share one read of each client's data and one build of each report, rather than building
  each report four times, so the night's work is done sooner on a large install.
- The deploy guides for Unraid, Portainer, other container managers and Kubernetes say their nightly backup
  step is optional, since the worker now makes the nightly copy itself; the Synology and TrueNAS tasks stay,
  as only they copy backups out of the volume.

### Fixed

- **Data collection** no longer marks a client's findings fixed when it can't sign in. Inbox rules, automatic
  replies, mailbox permissions, mailbox sizes and mobile devices read one mailbox at a time and carried on past
  each refusal, so a client that removed the app (or whose certificate stopped working) finished as partial
  with nothing read: a suspicious inbox rule or forwarding showed as fixed, and the monthly review said so.
  A run that can't sign in now fails with the reason and keeps the last good data.
- **Data collection** keeps a mailbox's earlier inbox rules, automatic reply, permissions, size and device
  sync times when Microsoft fails to answer about it one night, rather than leave it out, and says so in the
  run's warning. Losing those rows made its findings look fixed until the next night.
- **Month-end reporting** never sends a client the same month twice. An automatic plan's month that someone
  had started reviewing stayed In review after the timer sent it, so approving sent it again; Retry on a
  failed email sent it again after the automatic retry had already got it through (or sent a later month, or a
  fresh copy of an approved month instead of its approved files); deleting and re-making a plan forgot the
  months it had sent; and pausing and resuming or re-timing a schedule could send a month approved early a
  second time. Approving now also waits while the timer is sending that client's report, and a failed email
  that went out later has no Retry button.
- **Month-end reporting** never approves a month with nothing to send. Approving a client nothing had been
  collected for emailed a blank report, and a plan whose only report was a deleted design was marked Approved
  with nothing sent. Both are now refused with the reason, the queue has no tick box for them and flags "No
  report to send", the Report plans page marks a plan with no reports, and deleting a design that was a plan's
  only report says so. What a reviewer left out of a deleted design no longer leaves blocks out of the next one.
- **Paused clients get no email.** Send now, Retry and Month-end's Send again all emailed a paused client, its
  Emails page said "Due now" for good, and resuming it sent the report it had missed straight away. Its
  schedules now say "Client paused", nothing can be sent by hand, and resuming waits for the next send time.
- **Saving a report plan changes its archived clients too.** They kept the plan's old settings, so a restored
  client could go back to sending without approval after the plan was changed to wait for it.
- **A month-end plan's email is changed on its plan.** Editing or deleting it on the client's Emails page left
  the month waiting for an email that no longer existed; the page now points to the plan, and the email
  preview no longer offers Send now for a plan that sends on approval.
- **"New critical since the last report"** on the month-end queue counted back months for clients that also
  get weekly or quarterly reports. It now counts from the last report the client was sent.
- **Last sign-in** is the last successful sign-in wherever it's shown. Microsoft's other two sign-in times move
  on failed attempts too, so a password spray against a dormant account used to take it off **Inactive
  accounts**, **Licence waste** and **Admins**. An account with only failed attempts says "Failed attempts
  only".
- **Mail forwarding** reads a mailbox's forward the way Exchange does: when both are set, the forwarding
  recipient an admin picked wins over the forwarding address, which people can set themselves in Outlook on
  the web. It says which of the two set the forward, whether the outbound spam policy and the default remote
  domain let it reach outside, and whether an inbox rule keeps a copy. A forward that's blocked is still
  listed, since someone set it up, but it no longer counts as getting out. A policy that allows forwarding
  for some mailboxes reads "Some mailboxes" instead of "Allowed".
- **Shared mailboxes** leaves rooms with a Teams Rooms licence out of "Can be signed in to", because the
  room's device signs in with that account. It also no longer shows the figure as fine when the mailboxes
  couldn't be matched to accounts.
- **Email domains** finds DMARC for a subdomain without its own record in its parent's record, with the
  parent's sp= policy, as receivers do. It used to say "No DMARC record". A domain that only sends mail (SPF
  but no MX) is no longer told to publish "v=spf1 -all".
- **MFA coverage**, **Admins and roles** and **Every admin has MFA registered** count PIM-eligible admins
  alike, because whoever sets up MFA on the account first can activate the role. MFA counts as set up only
  with a method the authentication methods policy allows, so someone whose only method is texts isn't
  counted as protected once texts are turned off. "Set up, not required" is now **MFA not required** and
  counts every account that isn't asked for MFA. An account whose per-user MFA setting couldn't be read shows
  as unknown rather than "No MFA".
- **Passwords and sign-in methods** counts passwords that never expire because of the domain's policy
  (Microsoft's default for new tenants), not only accounts set to never expire.
- **Mail flow by domain** dates its total from the first day it counted and says it counts each message once
  per recipient.
- **Mailbox holds and archiving** counts retention policies and eDiscovery holds, both on the mailbox and for
  the whole organisation. A leaver's mailbox kept by an organisation-wide retention policy is no longer listed
  as having no hold.
- **Sign-in activity** says "Only failed sign-ins" for a country with no successful sign-ins, instead of
  "Unusual: No".
- **Mail rules and protection**: "Rules sending mail outside" opens just those rules. Allowed sender lists are
  read whole (Microsoft allows 1,024 entries), so a free mail domain after the first 50 is still found.
- The check catalogue names SharePoint's Sites.Read.All as SharePoint's permission and gives each licence
  reason once.
- **Devices**: a device last seen today reads "15 Oct 2026 (today)" like the others, not "2026-10-15
  (today)", on the page and in the PDF, and is a real date in the spreadsheet.
- Findings of **No risky sign-ins succeeded** and **No accounts are at risk in Entra ID Protection** give their
  date as "13 Oct 2026", like the rest of the app, instead of "2026-10-13".
- **Licence right-sizing** keeps a security suite (Business Premium, E3, E5) for anyone with a device Intune
  manages or an admin role, since a cheaper plan would take their devices out of compliance and their sign-ins
  out of Conditional Access. It doesn't suggest Business Basic or E1 for a mailbox that's large, archived or on
  hold, or a move that saves nothing, and its figures open the rows behind them.
- Trial licences no longer count as bought: **Subscriptions** counts paid licences in "Licences in use" and
  takes the renewal date from the paid subscription, and **Licence changes** counts licences bought without
  trial seats.
- **Licence waste**, **Inactive accounts** and the monthly review leave out shared mailboxes that need their
  licence (over 50 GB, with an archive or on hold), as the "No licences on disabled accounts" check already did.
- **What changed** tracks unassigned paid licences. Its "Unassigned licences" figure added free allocations
  such as Power Automate Free's 10,000; the new figure starts from the first collection after the update.
- A subscription in its grace period still counts for the features it gives, so a lapsing Business Premium no
  longer turns Intune and sign-in reports to "Not checked" before it's suspended.
- **Devices** and **Windows computers have their BitLocker recovery key saved** expect a key in Entra ID only
  from Entra joined and hybrid joined Windows PCs, not from Windows Server or personal PCs that are only
  registered. A hybrid joined PC often keeps its key in on-premises Active Directory, so it's flagged only when
  Intune says it's encrypted, and as low.
- **Microsoft 365 usage** leaves disabled accounts out of its shares, and counts "Desktop Office apps" among
  people whose plan includes them, not Business Basic, E1 or F3.
- **Intune policies**: "Update rings paused" opens only the assigned rings it counts.
- **Shared files**, **No files are shared with anyone links**, site pages and OneDrive sharing say who can
  edit by each link: an edit link sent to someone outside now shows they can edit, and an anyone link that
  only lets people view is no longer rated as "Anyone can edit" because the file also has an organisation
  edit link.
- **Site access** counts only the group's own guests as its members and lists a guest given access on the
  site itself as that, rather than as a member of the site's group. A guest whose address has an underscore
  in it shows the right address.
- Microsoft's own sites (the search centre and the content type hub) are left out of **Site access**, **Site
  permissions** and their checks, and show as system sites in **SharePoint sites**, so they're no longer
  listed as inactive or missing an owner.
- **OneDrive** lists under "Sharing by person" only people who share beyond named colleagues.
- **SharePoint storage** says how far over its storage a tenant is, instead of "Free space: 0 bytes", and
  lists only files that keep older versions under "Files with the most version history".
- **File and folder permissions** lists an expiring link once, with everyone it was sent to, and counts the
  days left by date.
- **Group structure** shows the owners of groups that can be given admin roles; it used to leave them blank
  for security groups.
- **Administrative units** shows a group with a role scoped to a unit as a group, not as a member account.
- Storage growth on **SharePoint sites**, **OneDrive** and **SharePoint storage** uses Microsoft's daily
  figures on their own where it has them, instead of mixing them day by day with Office Sentry's.
- A table report's PDF no longer ends on a page holding only its small print: the last page carries at least
  the last two rows with it, and a short table splits to do it. A short **All clients** table stays whole and
  moves with its notes instead, and its **Total** comes once, under the last client, rather than at the foot
  of every page.
- Chart labels in reports and their PDFs are set in the report's font rather than the server's default, and
  the two-page summary keeps its severity bar on page one when the month has a note from the MSP.
- In the monthly review's PDF, a short **Licences** section moves to the next page whole rather than splitting
  its table across two pages, and a table's **Total** never repeats under the rows on the first page.
- **Audit log add-on:**
  - A client first collected more than 7 days after its feed started no longer says every night that its
    first hours haven't been read yet: the report says which hours couldn't be read.
  - A stop Microsoft refuses because of the add-on app's own certificate, or an outage, no longer says the
    client removed the add-on, and is sent again every hour for a week.
  - Switching a client on again after they removed the app no longer shows it as Approved: it asks for the
    link to be sent again.
  - An approval Office Sentry hasn't confirmed by signing in yet reads *Approved, confirming*, as onboarding's
    does.
  - A paused client is no longer signed in to, or its feed started, until it's resumed.
  - An archived client whose feed is on, which keeps the add-on from being switched off for the install, is
    named in the refusal and listed on the add-on's page.
  - Mail flow rules that redirect mail or copy it to someone else are flagged in **Needs attention**, like
    inbox rules that forward it.
  - Once what was collected is deleted, the report no longer says it's kept until retention removes it.
  - A client whose name ends in s reads "Northwind Traders'" on the add-on's page and in its email, not
    "Northwind Traders's".
  - **Files deleted** counts each file once: not again when the recycle bin is emptied or purged or when one
    delete is logged twice, and not when only a file's old versions are deleted. Emptying a bin no longer
    raises a mass delete.
- [v2/DEPLOY.md](v2/DEPLOY.md), *Running on Windows without Docker*: updating no longer deletes the virtual
  environment. The steps said to replace the `v2` folder, which holds `.venv`; they now say to replace
  everything in it except `.venv`.
- [v2/DEPLOY.md](v2/DEPLOY.md), *First start*: it gives the commands that download the release's files, and
  turns HTTPS on with `COMPOSE_PROFILES=https` in `.env`, as the cloud start-up file already did, so later
  commands need no `--profile https`. It also ends with saving the key and setting up backups. *Updating* says
  how an install started with `--profile https` moves over. *Moving to a new server* copies `.env.backup`, the
  override and the backup jobs too. A new *Removing Office Sentry* section takes away the access Office
  Sentry was given, as well as the server.
- The deploy docs:
  - [Troubleshooting](v2/docs/troubleshooting.md) covers an address that doesn't load, or a certificate
    warning.
  - [Securing the portal](v2/docs/securing-the-portal.md) no longer says sign-in failures can go to a webhook.
  - The [deploy guides](v2/docs/deploy/README.md) say a restore needs both containers stopped.
  - The NAS guide's backup copies no longer pile up.
  - The Azure and AWS guides restart Caddy after an update.
- **Settings → Updates:** an Action required that starts "Nonetheless" still asks for the tick, and a
  Database upgrade that starts "Note" still shows its warning (only "None" and "No" as words count as
  nothing to do). Release notes holding a NUL character no longer break the page.
- **Update button:** when the data volume is full once the new version is running, the updater still goes
  back to the version before if the new one isn't healthy, and an update that stops part way never says
  "before anything was changed".
- An address or form with a number too big for the database, such as a client number 25 digits long, gets the
  not-found page or says the number is too big, instead of a server error.
- The sign-ins download on a client's **Activity history** is not found for a month with a newline after it,
  which reached the file's name, or for year 0000, which broke the download off.
- The **Activity log** download says in its last row when it holds only the newest 100,000 rows, and the
  log's user filter finds someone whatever case their name is typed in.
- **A client's home page showed checks the month-end reviewer had left out of their copy.** It's now built
  from the client's copy of the month, as their report, PDFs and email are.
- **The email and the home page counted affected accounts as checks** ("46 checks need attention (1 critical,
  30 high, 69 medium, 63 low findings)" beside a report saying 14 high). They count checks, as the report does.
- In PDFs, the found-and-fixed chart's "Fixed" key was cut off at the right edge.
- A full review whose month has commentary no longer runs its cover's contents list under the footer: the
  account manager's note opens the page after the cover.
- **Off-site backups and the restore drill run from cron.** `deploy/jobs.sh schedule` wrote crontab lines that
  looked for Office Sentry in `/opt/officesentry/v2`, where only the project's own server keeps it, and kept
  its log and lock in the folder above, which a normal user can't write. The lines now name the folder they
  were made in, and the log and lock stay in it. The nightly job also waits for a database copy that's still
  being made rather than make a second one beside it, and `jobs.sh` is now one of each release's files.
- **System status says how to rerun an off-site backup or the drill on your own server**: `bash deploy/jobs.sh
  now` and `bash deploy/jobs.sh drill`, rather than the project's own deploy workflow.
- **Logs keep what matters through a month-end.** Each PDF wrote about 200 lines of the PDF and font libraries'
  own notes to the portal's and worker's logs, so a month-end's reports pushed every earlier line, errors
  included, out of the rolling log files the support package reads. Those libraries now only log their errors.
- **The support package covers the audit log add-on**: whether it's switched on, each client's step (sent,
  approved, on or off, with the reason the feed hasn't started), and which app connection is the add-on's.
- **Site permissions no longer says it's waiting for the client's approval when the server couldn't reach
  Microsoft.** A SharePoint sign-in that never reached Microsoft's sign-in service was taken for the client not
  having approved the SharePoint permission yet, or, once approved, for every site refusing access. The
  collection now fails as a network failure and is tried again by itself, and the report keeps the last one.
- **Findings** keeps an admin excluded from many Conditional Access policies to one line (the first two
  policies and how many more).
- Report wording: Secure Score changes are in points, not percent; the mailbox size change says since when in
  words; **Inactive accounts** groups everyone who never signed in under one bar; **Shared files** no longer
  says "address(es)" and **SharePoint sites** no longer says "plus 0 system sites"; **Tenant settings** calls
  the self-service reset setting what Microsoft says it is (whether admins can reset their own password);
  **Guests and sharing** says "Not reported" rather than leaving a setting blank; **Admins** no longer says
  every role is permanent on a tenant without Entra ID P2 that lists eligible roles.
- A client's **Overview** no longer shows more licensed users in red: a figure that's neither better nor worse
  for going up or down shows its change in grey, there and on **All clients → Monthly review**. Its tiles give
  the change in a percentage, such as Users with MFA, in points too ("+9 pts" rather than "+9%").
- **Windows computers still get security updates** names the computers reaching end of support as well as
  those past it ("5 of 36 Windows computers past end of support, 20 more reaching it within 90 days"), so
  under **Needs attention** on Overview it agrees with the number of computers beside it.
- A mailbox's **History** shows its inbox rules removed when the client has none left, the usual end of a
  clean-up. The collection that found no rules was skipped, so the rules never showed as removed.
- **As of** (a report shown as it was on a past day) no longer offers days with no data once the daily history
  has been pruned: a data source with nothing in it, such as no inbox rules, kept the first collection as the
  day the data starts. A day that isn't held any more says the daily history doesn't go back that far, rather
  than blaming the retention of snapshots. Switching reports keeps the day, and a CSV of a past day has the
  day in its name, as the PDF and spreadsheet already did.
- **Admin activity** on a past day from before Office Sentry started keeping the client's audit log shows that
  day's changes instead of none, and so does a person's page.
- **Search** lists every domain of a client that matches, not only the first, and finds names and addresses
  that look like the start of an IP address (`cafe.de`) whether or not its index is up to date.
- **Report history** names a week as the email does: "Week of 5 Oct 2026" rather than "Week 41, 2026".
- No alert, alert email or webhook goes out about a client that was paused or archived while its collection
  ran. The check used the client as it was when the collection started.
- Accepting a risk with a review date of today or earlier is refused with a message saying why, and the date
  box starts at tomorrow. Before, the risk was accepted and came straight back as due for review.
- The report design editor keeps a 0 typed in a number box, such as *Affected items per check*, instead of
  putting the default back, and keeps a number within the box's range.
- A report design of more than 60 blocks is refused with a message, instead of saving without the blocks past
  the 60th. The editor says so when you add or duplicate a block in a full design.
- The design editor's hint under the cover title lists `{quarter}`, which the title and subtitle already took.
- The offboard page counts the issued reports in the client's Report history that deleting removes, with a
  link to it, names each user's role as the Users page does, and writes large counts with thousands
  separators. `delete-tenant` counts the issued reports too.
- Importing clients from a CSV:
  - The preview's line numbers are the file's own, also when it has blank lines or a value over several
    lines.
  - UTF-16 files are read: Excel's *Unicode Text* and Windows PowerShell's `Export-Csv`, including the `#TYPE`
    line it puts above the column names.
  - The preview says rightly who sees the new clients straight away: everyone who sees every client, not
    only admins.
  - The preview says "1 new client", not "1 new clients".
- A client's **Client sign-in** page keeps the approval link once approval is noted, for when the client
  removes the sign-in app and has to approve it again. It says the approval was noted when someone there
  first signed in.
- The **Data retention** page writes counts with thousands separators, and says how long monthly snapshots
  keep sign-in details at the saved setting, instead of always "about 13 months".
- Pages no longer offer links or buttons that someone's role can't use. A person, group, site or report they
  can't open shows as its name, and buttons such as *Edit*, *Retry*, *Turn off*, *Check connection now* or a
  project's status only show to people who can use them; someone who can't change a project's status sees
  it, and its note, as text.
- **Settings → Updates** lists every release since the one running, however far behind it is. It kept the
  newest 15, so an install further behind than that never saw the older ones' Action required and wasn't
  asked for the tick. If there are ever more than it reads, it says so, sends you to GitHub for the rest and
  asks for the tick.
- **Settings → Updates** says "Up to date" only once a check has worked. Before the first check it says "Not
  checked yet", and when the first checks fail it says "Couldn't check yet" with the reason.
- **Settings → Updates** reads release notes written a little differently: a sub-heading inside Action
  required, a heading ending with a colon, and "**None.**" or "**No.**" in bold. Numbered steps show as a
  numbered list, and a link whose address has brackets in it keeps them.
- **Settings → Updates** recognises Podman and Kubernetes as containers, so it no longer gives them the
  Windows steps for updating by hand.
- **Clients:** a line break or tab in a client's name becomes a space when the client is added or changed, as
  the CSV import already did. A name with a line break stopped every email about that client; one saved before
  this now goes into email subjects as a space, so those emails send.
- A change in a percentage is in points wherever it's read, as on the **Overview**: **What changed** (the page
  and its PDF) and the **Client digest** email say "+7 pts" beside a Secure Score or MFA figure rather than
  "+7", and the report style guide's sample figures read as the monthly review's do.
- **Clients:** a long domain breaks before "onmicrosoft.com" rather than before "com", and isn't bold on a
  phone. Long addresses and host names in reports keep their ending together the same way.
- **System status** says "Checked in just now" rather than "0 seconds ago", as its tiles do.
- **Licence prices** show as money ("3.30" rather than "3.3").
- The READMEs: [v2/README.md](v2/README.md) lists all 53 reports by area and links the 71 checks, and covers
  month-end reporting, Every row, Coming up and search, which it had left out. The development notes moved to
  the [developer guide](DEVELOPING.md), which no longer says the portal never calls Microsoft. The website's
  compare pages give Office Sentry's history and cost as they are, and its front page links them.
- [What Office Sentry reads](v2/docs/what-office-sentry-reads.md), the page a client reads before approving,
  says Office Sentry keeps the first 300 characters of an automatic reply, names each Office Sentry app and how
  to remove it, and says how long backups keep a client's data. The guides to
  [onboarding a client](v2/docs/onboarding-a-client.md), [staff sign-in](v2/docs/staff-sign-in.md) and
  [client sign-in](v2/docs/client-sign-in.md) use the portal's own button names and list every onboarding
  state, the six data sources that need Global Reader and how often consent is checked.
- [SECURITY.md](SECURITY.md) gives the data retention defaults as they are (it said everything was kept as
  before) and how long backups keep a deleted client, and says what's in scope for a vulnerability report. The
  bug report form asks for the version and how you run Office Sentry, and gives the support package command
  for Docker.

### Security

- **Update button:** the updater only installs a release whose tag is on a commit in main's history, so a tag
  pushed on another branch's commit (which runs that commit's own release workflow) is refused even though
  its image is signed. The updater, which runs as root, never follows a link the portal could put in place of
  its shared `updates` folder, when it makes the folder, writes its status or takes its lock, and a named pipe
  or deeply nested file left as the request no longer stops it.
- **Files and mailbox access:** only a file in the client's own SharePoint or OneDrive becomes a link shown by
  its path. An inbox rule or other item named like an address on another host is shown whole and never as a
  link, on the page, in the PDF and spreadsheet and in a person's timeline, so it can't pass for the client's
  file.
- **Connections:** the steps that add Office Sentry's permissions to an app registration only work on the
  shared read-only app, never on the audit log add-on's app, which its clients approved for one permission.
- **Clients:** a new client never gets the id of one that was deleted. Before, the next client added after
  deleting the newest one took its id, and with it the deleted client's rows in the **Activity log**, its
  name and domain included, for anyone granted the new client. Rows from before a client was added no longer
  show as its own, so an id already reused this way stops showing the old client's history too.
- **After approval, the client keeps the approved month-end report until a new version is issued.** Commentary,
  recommendations and client-visible notes changed after a month was approved used to show on the client's live
  report straight away. The client now sees what was approved (the same as their PDF), the review screen says the
  month has changed since approval, and the month-end queue lists it under **Needs review** until someone issues
  a new version.
- **Only someone who can open every report a client's report plan emails can add a contact.** New contacts get
  the plan's emails, so someone without one of those report areas could add a contact, their own address
  included, and receive reports they can't open. The Contacts card and the schedule form now say who can add
  one. Choosing who gets a client's new-finding alerts now needs *Security findings and reviews*, since alerts
  name the findings.
- **Audit log add-on:** switching it off for a client, or deleting the client, stops whatever of the client's
  feed may still be on at Microsoft, including a start that worked for SharePoint and not Exchange, and when
  Microsoft says the feed is off for one kind of record, the other is stopped too, so no feed is left on that
  nobody reads. The add-on can't be switched off for the install while a client's feed is still being
  started. **Also delete the events collected** is no longer lost when an earlier stop is still waiting to be
  sent, and switching a client on again waits for that stop.
- **Audit log add-on switched off for the install:** people's Timelines no longer list its records, report
  designs no longer offer its **Files and mailbox access** report or show its records, and schedules and
  month-end plans made while it was on no longer email the report or saved views of it.
- **Audit log add-on for one client:** its report is only there for a client the add-on was asked for, not one
  whose request was taken back or whose admin opened the link unasked, and a client's own sign-in no longer
  reads who on the team switched it off or what the team should do next. The add-on's nightly read no longer
  counts as the client approving the shared app, so after the shared app's client ID changes, clients aren't
  shown as approved and their other data sources aren't queued until they approve it.

## [2.3.1] - 2026-10-12

Fixes for 2.3. Nothing to do before updating: `docker-compose.yml`, the `Caddyfile` and `deploy/jobs.sh` are
the same as 2.3.0's, so the Update button can install it.

### New Microsoft permissions

None.

### Database upgrade

No.

### Fixed

- **Site access** no longer shows every site as open to everyone, guests included: SharePoint lists the
  "Everyone" claims on every site whether or not they're given anything, so whether everyone can open a site
  now comes from what it grants, directly or through its SharePoint groups. Nor does it say a site with no
  Microsoft 365 group has no owner (a high finding from **Every site has at least two owners**) when its
  owners are in the site's owners group: their members now count as owners once the client has approved the
  SharePoint permission, and until then the report and the check say they can't count them yet.
- **Teams** no longer lists every team older than 90 days as inactive where Microsoft hides names in usage
  reports, its default: Microsoft then hides team IDs in the activity report too, so the report says inactive
  teams can't be told until names are shown, and how to show them.
- **Data collection** no longer shows a green run that read nothing. Inbox rules and automatic replies with no
  mailboxes or users collected yet, and per-user MFA before the client's licences are known, now fail and say
  what has to be collected first, so their reports say "not collected" instead of "none found".
- **Month-end:** a paused client's month no longer sits in the queue as a draft; it's named under the queue
  until the client is resumed. An automatic plan whose client has no contacts now records a failed email on
  its day ("has no contacts to email it to") instead of sending nothing without a word, and sends that
  month's report once a contact is added.
- An app connection made by hand from the App connection page's steps no longer asks to **Update this app**
  as soon as its client ID is saved: those steps already list every permission the release asks for.
- **Activity history** pages no longer say "detailed from" a date older than the history kept, once retention
  has removed the months before it.
- `create-app` and `update-app` say in plain words when Microsoft can't be reached, refuses or doesn't know
  the tenant, instead of printing a traceback.
- `check-backup` of a plain `.db` file no longer leaves `-wal` and `-shm` files beside it, and `restore`
  removes the first-admin setup link left by a new server, since the restored database has its admins.
- Reloading two-step sign-in setup in the same browser within five minutes keeps the same QR code, so a code
  just scanned from it still works.
- The Kubernetes manifests and the deploy guides' examples name this release (they still said 2.1.0), and a
  test keeps them in step with each release.
- Tests no longer fail when run around midnight UTC, from the first of a month, or a few hours after the live
  tenant was recorded.
- **Wide tables fit a laptop.** The last tables that scrolled sideways at 1366 px with long names now fit: a long
  name before an address's "@" or a long host name in a DNS record may wrap at its dots, and **Every row** on All
  clients opens without a column or two its Client column has no room for (Size on shared mailboxes, Synced
  from on-premises on privileged role holders, Addresses on repeated sign-in failures, Department on deleted
  users, Account and Send on behalf on mailbox permissions by person). **Columns** offers them, and the client's
  own report and the downloads keep them. Tables are measured again once the page's font has loaded, so one that
  only just fits no longer slips past its card, and the All clients checks matrix now shows every category.
- **Settings → Updates** shows a release's **Action required** that says "None" as plain text, without a
  warning or a box to tick before **Update**.

### Security

- **What changed shows only the report areas someone can open.** Anyone with *What changed* saw every area's
  changes on a client, including areas their role leaves out (an Account manager saw identity and mailbox
  changes). Now each key change, figure and report's changes on a client's What changed page, its PDF and
  spreadsheet, and the All clients page show only to someone who opens that report there, and new and fixed
  findings only to someone who opens findings.
- **A role that sees or does more than you is an Administrator's to change.** Someone who manages users
  without being an Administrator could take capabilities out of such a role, or reset or delete it, and
  couldn't put them back. The role page now says only an Administrator can change it.
- **Only Administrators see an Administrator's signed-in sessions** on their user page.
- **The SMTP server is checked like a webhook.** Office Sentry looks it up once and connects to that address,
  refusing a link-local (cloud metadata), multicast or reserved one. This machine and the local network are
  still allowed, since mail relays live there.
- **The first-admin setup link stays out of `web.log`.** The log file (read by the support package and the
  Support page) now says where to find the link; only the portal's own output shows it.
- The public demo makes PDFs two at a time, so a stream of PDF requests can't slow its pages for everyone
  else, and the website has a `/.well-known/security.txt` saying where to report a vulnerability.

## [2.3.0] - 2026-10-12

### Action required

- **Updated to 2.2.0 without downloading its `docker-compose.yml` and `Caddyfile`, or without
  `--profile https`?** Download both from the release and run `docker compose --profile https up -d`. Until
  then the portal keeps 2.1.0's 30 seconds to start instead of 15 minutes, and Caddy keeps running without
  2.2.0's hardening (responses still carry a `Server` header). [v2/DEPLOY.md, "Updating"](v2/DEPLOY.md#updating)
  now says to download both every time, since releases change them without always saying so.
- **Off-site backups set up by hand** ([v2/DEPLOY.md, "Off-site backups"](v2/DEPLOY.md#off-site-backups),
  step 5): copy `deploy/jobs.sh` from this release's source over your copy, so a restore from the off-site
  copy brings back the activity history too.
- **Client sign-in with Microsoft** needs nothing on upgrade: it's off until an admin turns it on. Turning it
  on makes the staff sign-in app accept other organisations' accounts (one setting on the app in your own
  tenant, done by **Sign in to Microsoft** under *Settings → Microsoft sign-in*); who can sign in is still
  decided by Office Sentry ([v2/docs/client-sign-in.md](v2/docs/client-sign-in.md)).

### New Microsoft permissions

None. The Intune policies report, BitLocker recovery keys and PIM for groups use the permissions clients were
asked to approve with 2.2, and the mail rules and protection report uses read-only Exchange cmdlets under the
access clients already gave.

### Database upgrade

Yes, applied on start as usual, after a copy of the database is made: migration 41 adds a count of wrong
passwords to each signed-in browser, migration 42 records which Microsoft tenant each account signs in from,
when each client's people first signed in with Microsoft and when a session last confirmed a change with
Microsoft, and migration 43 adds a small table for what the month-end review leaves out of each client's
month. Nobody's access changes.

### Added

- **Client sign-in with Microsoft.** A client's people can sign in with the work account they already use,
  under their own organisation's MFA and Conditional Access, instead of a password from you. Each client's
  **Settings → Client sign-in** page lists who there can sign in and how, adds their primary contacts by work
  address (found in the client's directory as Office Sentry last collected it; report contacts without an
  account are a click away), gives each person a sign-in link with their address filled in, and has a
  message to send them and an approval link for their Microsoft 365 administrator, which asks for nothing but
  sign-in. Office Sentry only lets them in from their own company's tenant, into their own client account,
  matched on Microsoft's ID for that person and never on a name or address: never as staff, never into a new
  account, whatever roles their own tenant gives them, and only ever to clients in their own organisation.
  Nobody is invited into your tenant as a guest.
- **Settings → Microsoft sign-in** (was *Staff sign-in*) has a *Your clients' people* card: let the sign-in
  app accept clients' accounts with one Microsoft sign-in (or by hand), turn client sign-in on, and each
  client's people and approval at a glance.
- **Confirm with Microsoft.** An admin who signs in only with Microsoft has no password to type before a
  security change (setting someone's password, signing someone out, resetting their two-step sign-in), so
  those forms sign them in to Microsoft again instead; it counts for ten minutes.
- **Adding staff who sign in with Microsoft** on *Settings → Users*: no password, the username is their
  sign-in address, and the account is connected at their first sign-in. Staff can be granted clients before
  they first sign in.
- **Settings → Updates** lists every release newer than yours with its notes, what each asks of you first
  (Action required, New Microsoft permissions, Database upgrade, Security), and an **Update** button that
  installs it. The button checks the release is genuine, with build provenance signed by Office Sentry's
  release workflow on GitHub, downloads exactly that image, restarts the portal and the worker on it and, if
  the new version doesn't start healthy, goes back to the old one by itself, database included. The page
  follows the update through the portal's restart, and the activity log records who asked and how it ended.
  Nothing installs unless an admin presses the button. Office Sentry asks GitHub for the list of releases
  once a day (nothing about your server is sent, and the page can turn it off), and the foot of the menu
  says when one is out.
- The button needs the **updater**, a small container that is off until you turn it on with
  `COMPOSE_PROFILES=updater` in `.env`, using this release's `docker-compose.yml`. It is the only part of
  Office Sentry given the Docker socket; the portal never is. It only changes the image, so a release that
  changes `docker-compose.yml` or `Caddyfile` says so and is updated by hand. Updating by hand works as
  before, with or without it ([v2/DEPLOY.md, "The Update button"](v2/DEPLOY.md#the-update-button)).
- A capability for it, *Install updates*, held by Administrators and available to custom roles that see
  every client (like *Settings* and *System status*, it does nothing for a role limited to some clients).
- **Intune policies report** (Devices menu). Which platforms have devices enrolled but no compliance policy,
  what each compliance policy requires in plain words, configuration profiles and Windows update rings
  (deferral days, restart deadline, paused or not), endpoint security and settings catalog policies, and app
  protection for iPhones and Android phones (PIN, sharing, copy and paste, backups), each with who it's
  assigned to. Needs attention lists policies assigned to nobody, paused update rings, compliance policies
  that require nothing and app protection without a PIN. It reads the Intune permissions clients approved
  with 2.2; until a client has, the report says it's waiting.
- **BitLocker recovery keys** in the Devices report: every Windows computer joined to Entra ID, whether its
  recovery key is saved there, how many keys and when the newest was saved. Office Sentry reads only that a
  key exists, never the key. A computer Intune reports as encrypted with no saved key is flagged, since it
  can't be unlocked if it asks for its key.
- **Two device checks**: *Windows computers have their BitLocker recovery key saved* and *Every platform in
  use has a compliance policy*, both in the Device management with Intune project.
- **PIM for groups in the Admins report**: people who can make themselves a member of a group that holds an
  admin role are listed with that role as eligible, marked "(eligible member)" beside the group.
- **Mail rules and protection report** (Email menu). Every mail flow (transport) rule in the order it runs,
  with what it picks mail out by, what it does and its exceptions in plain words; inbound and outbound
  connectors with their servers, domains and encryption; and the anti-spam, anti-phishing and anti-malware
  policies, plus Safe Links and Safe Attachments where Defender for Office 365 is licensed, each with whom it
  applies to and whether a Standard or Strict preset covers them. Needs attention lists rules that let mail
  skip spam filtering or send copies outside the organisation, sender domains allowed past the spam filter,
  spoof protection or the attachment filter turned off, and a filtering service's connector without
  enhanced filtering.
- **Five email checks**, all in the Email security project: *No mail flow rule lets mail skip spam
  filtering*, *No mail flow rule sends mail outside the organisation*, *No sender domains are allowed past
  the spam filter*, *Spoof protection is on* and *Risky attachment types are blocked*.
- **Leave things out of one client's month-end report.** On the review screen, a failing check, a key
  figure, a recommendation, a part of the monthly review (Licences, What changed, Accepted risks and the
  rest) or a block of a report design can be left out of that client's copy for that month, and put back.
  The design, other clients and next month stay as they are. Left-out items stay on the review screen,
  greyed out with **Put back**, and the top of the page counts them with **Put everything back**; the sent
  PDFs, the spreadsheet, the email and the client's portal copy never have them.
- **A preview of the client's copy on the review screen**, beside the commentary and findings, switchable
  between the plan's reports, and drawn again as things are left out or put back.
- **Send failed months again from the queue.** After a mail outage, tick the clients whose email failed and
  press **Approve and send selected**: each gets the same frozen files again, without opening it.
- In the report designer: the preview is drawn at the printed page's width, so it lays out as the PDF does
  (four key figures to a row, half-width blocks side by side); clicking a block in the preview opens its
  settings; **Undo** and **Redo** (and Ctrl+Z); proper icons for move, half width, duplicate and remove; a
  search box over the blocks; and a **Band on page one** cover for short reports, which the Executive summary
  starter now uses.
- **The menu folds away.** "Fold the menu" at the bottom of the sidebar shrinks it to its icons, giving
  reports more room on a laptop, and it stays folded until you unfold it. Hover over an icon for its name.

### Changed

- The users page's two-step advice no longer counts client accounts that sign in with Microsoft, and their
  user page says their organisation's MFA applies instead.
- Setup notes written for your team, like "Microsoft is hiding people's names… sign in to
  admin.microsoft.com as a Global Admin", are left out of the client's copy of a report design. The portal
  and the previews still show them, marked "Only your team sees this". A design can include them again
  (**Include setup notes in the client's copy**), and the review can leave them out for one client and month.
- **Wide reports open on the columns that matter.** All users, Sign-in activity, Distribution lists, Teams
  channels, guests and apps, Licences and subscriptions, Automatic replies, Devices, Admin activity, Shared
  mailboxes, Mailbox size trend and Mobile devices leave a few secondary columns (dates created, older sizes,
  model) out of the page, so they fit a laptop. Columns shows how many are in view ("7/11") and brings the
  rest back; filtering by one shows it, and downloads still have every column.
- The Users lists (people, mailboxes, groups and sites) look and behave like report tables: long lists
  scroll inside their card with the headings in view, dates stay on one line and long addresses wrap. On a
  person's page, a long list of Conditional Access policies reads "7 policies" and opens in place.
- **Report tables fit the page.** A long list in a cell shows a short form you can open in place to see
  every item, one a line: who a Conditional Access policy covers reads "breakglass@contoso.com + 11 admin
  roles" rather than a paragraph of role names, and other lists show their first two and "+ N more".
  Downloads keep every item. Columns get room by how long their values are, long email addresses wrap after
  the "@", and headings no longer break at a hyphen. A table that still doesn't fit scrolls inside its card,
  with its scrollbar in view and its first column pinned, instead of pushing the page sideways.
- Every client page leads with the client's name, as the Overview does. Recommended projects, Report
  history and Offboard put their own title under the tabs, and Evidence and certifications and each
  evidence pack put theirs under the report picker with their downloads beside it, as detail reports do.
- **Recommended projects read like something you'd quote.** Directory sync that has stopped is now a quick fix,
  a repair rather than something to sell, and the old *Directory sync health* project is replaced by **Move to
  cloud-only accounts**: for a business of 50 users or fewer still syncing accounts from an office server, moving
  the accounts and domain-joined computers to the cloud so the server can go. *App and consent governance* is now
  *Third-party app review*, *Sharing, guests and Teams governance* is *File sharing and guest access*,
  *SharePoint storage and archiving* is *Storage and archiving* and *Licence and account clean-up* is *Licence
  savings and leaver clean-up*; statuses and notes you set on those are kept. A status set on *Directory sync
  health* doesn't carry over to the new project, since it was about the repair.
- **A proposal lists only the work the client needs.** "What the project covers", on the client's page and in the
  proposal PDF, now lists the parts their findings call for, so it no longer offers risky sign-in handling to a
  client with no risky sign-ins.
- **Site owners, guests with full control of a site and outside people who can edit shared files** are part of
  the File sharing and guest access project instead of separate quick fixes.
- The line under each finding on a client's Projects page now reads "Goal: every site has at least two owners",
  so it no longer looks like it contradicts "3 sites with no owner" above it. A failing directory sync check says
  "Not syncing: last sync 19 hours ago".
- A project picked in the month-end review lands on the client's report as "Project: Email security" rather than
  "Email security project".
- **All clients opens reports from the All reports menu**, the same one as a client's Reports tab: every
  report in columns with a search box, Monthly review, Insurance evidence and Checks included, instead of a
  drop-down list as tall as the screen. One row per client and Every row sit beside it; phones keep a list.

### Fixed

- An upgrade tried again within an hour of going back to the old version now copies the database again
  first. Before, it reused the first attempt's copy, so going back a second time lost what was written in
  between.
- The monthly review said a client's Microsoft 365 was "In good shape" when most checks couldn't run, for
  example while only the tenant profile had been collected. It now says **Partly checked**, and how many of
  the checks ran.
- **Inactive accounts** said "Needs Entra ID P1" whatever the reason it had no figure. It now gives the
  reason, such as "User data hasn't been collected yet".
- In a report design, the headings of two half-width blocks side by side line up, on the page and in the PDF.
- A report design previewed in dark mode drew its contact card dark on the light page; previews are light, as
  the PDF is.
- On phones, a table cell with more than one part keeps them together beside its label: a renewal's
  "in 20 days" no longer drops to the far side of the next line, and a project count no longer sits in the
  middle of the row.
- Long names and addresses no longer run off the screen: on phones, Delete buttons that name a client,
  group or person wrap, a headline figure such as "+3.8 GB a month" wraps inside its tile instead of over the
  next one, evidence pages show every download format and their whole answers, and long sign-in
  addresses in What changed and the Activity history break onto the next line. Settings > Users fits a
  laptop, with Add a user beside the two-step sign-in policy under the list.
- Evidence packs name the admin roles a Conditional Access policy leaves out of MFA ("Exchange Administrator
  (role)") instead of showing their Microsoft IDs.
- The Projects list fits a laptop screen: long client and project names wrap instead of pushing the Status
  column out of view.
- Restoring the off-site copy (`deploy/jobs.sh restore`) brings back the activity history as well as the
  database. Before, a new server got the database only, so every sign-in and audit event older than the 30
  days Microsoft keeps was gone, although the off-site copy held them.
- A backup restored without its activity history (a database file moved on its own) now says so, and the next
  collection reads back the 30 days Microsoft still keeps. Before, it said nothing, the Activity history page
  claimed months it no longer had, and those 30 days weren't read again. [v2/DEPLOY.md, "Moving to a new
  server"](v2/DEPLOY.md#moving-to-a-new-server) now moves the whole backups folder, history included.
- **Check connection now**, saving the client ID and the other connection checks say when Office Sentry can't
  reach Microsoft, or when Microsoft doesn't know the tenant (a mistyped domain or ID), instead of showing an
  error page. A collection that can't reach Microsoft fails with that reason, not as a bug.
- `restore` of a file the portal can't read (one put in with `docker compose cp`, which leaves it owned by
  root) says so instead of failing with a traceback, and restoring or checking a `.db.gz` no longer leaves
  `restore-*.db.part-shm` and `-wal` files behind. The activity history's backup manifest is readable by its
  owner only, like the copies.
- The Deploy workflow restarts Caddy after starting the portal, so a deploy that changes only a `Caddyfile`
  takes effect (Caddy reads it only when it starts, and compose doesn't recreate it for that). The project
  server's Caddy drops the portal's `Server` header too, as the bundled one does.
- [v2/DEPLOY.md](v2/DEPLOY.md): *Rolling back an update* copies the key back before 2.0.0 runs anything, and
  *Running your own build* keeps `docker-compose.override.yml` (the `/backups` folder) when `COMPOSE_FILE` is
  set, since Docker stops reading it by itself then.
- Spreadsheet downloads no longer fail when a tenant's text holds a control character (an inbox rule
  name with a vertical tab, say); evidence documents drop them the same way.
- Spreadsheets keep changes such as +4.6%, +2.2 and -1.5 GB, and dates written as "6 Feb 2026", as numbers
  and dates Excel can sort, and 29% no longer reads 29.0%. Person, mailbox, group and site spreadsheets
  open without Excel offering to repair them (they had a sheet called History, a name Excel keeps for
  itself), and the summary sheet's links reach sheets whose names have an apostrophe.
- CSV downloads show signed numbers such as +2, -1 and +4.6% without an apostrophe in front; anything
  that could be read as a formula still gets one. CSV and text downloads name their character set once.
- Change columns (30-day change, Growth a month) sort by size, so +21.1 GB comes above +7.7 GB, and names
  with accented letters sort in place (Åsa with the As, Émile with the Es) instead of after Z.
- A PDF of a report long enough to be cut at 2,000 rows counts every row in its figures and headings, as
  the page and spreadsheet do.
- The All clients review download marks its percentage columns with % and writes counts as whole numbers.
- Headline figures now open exactly the rows they count: Replying outside the organisation (replies on now,
  not scheduled ones), Admins with a gap, Global Administrators and Privileged accounts, No mail in 90
  days, Signed in with an old protocol (sign-ins that worked), and Not synced in 90 days and Password over
  a year old, which now count calendar days as their links do.
- Deleted users and groups gives separate figures for users and for groups about to go for good, each
  opening its own table, on the report and on All clients.
- Shared mailboxes over 50 GB are no longer flagged as disabled accounts wasting a licence. The check read
  mailbox sizes from the wrong place and never saw them.
- Licence right-sizing matches a mailbox to its account when the mailbox address differs from the sign-in
  name, so someone with a 48 GB mailbox and an archive isn't told Plan 1 will do. When Microsoft hides
  names in usage reports it no longer suggests removing licences, which Licence waste already counts, and
  a note says why.
- When Microsoft hides names in usage reports, OneDrive and SharePoint show hidden owners as "Hidden name
  (E6F395)", as the usage reports do, instead of a 32-character code.
- Mail flow shows "Not read" instead of green zeros when Microsoft refuses the message trace, says why at
  the top, and stays out of the All clients totals.
- Site permissions no longer waits for the client's approval forever because one locked site answered
  first while the permission is granted, and no longer passes "no guest has full control" when it couldn't
  read a single site.
- Teams no longer says it's waiting for the client's approval when the permissions are granted; a part
  Microsoft refuses is reported as failed. Site access only says the SharePoint permission is awaited while
  it is.
- A tenant with no outbound spam policy reads Unknown for automatic forwarding instead of Blocked, and the
  forwarding check can't run instead of passing.
- Sign-in retention now removes legacy sign-ins (accounts, addresses and countries) too; they were kept
  for good. A past day whose sign-in detail is gone says so instead of leaving its tables out.
- What changed no longer lists a report's data as new when one of its sources hadn't been collected at the
  start of the period, its sign-in detail was removed by retention, or the client approved a permission it
  needs in between (every Teams channel and guest read as added). It says why it didn't compare them, and
  no longer keeps saying a report is waiting for approval once the client has approved.
- What changed ignores what moves only with the clock (Not synced for 201 days, No mail in 90 days, Inactive
  for 6 to 12 months, Last 30 days), and a changed row shows as changed when another row has the same name
  (two groups called Marketing) instead of as added and removed.
- On a past day, What changed since then starts after the day shown. On a Changes page for chosen dates,
  Open report shows each report as it was at the end date, and the spreadsheet names that date instead of
  "Now".
- Automatic replies keep their First seen on date, and mailbox and site growth keep their figures, once
  older snapshots are pruned.
- **Quick fixes in a report design's Projects block** (the Quarterly review has one) no longer carry a green
  tick, which made a fix still to do look done. Each reads as it does on the Projects pages: what was found, with
  "Goal: ..." under it, and a quick fix that isn't a check, like "No Defender for Office 365", leads with its name
  instead of its explanation. In the PDF a quick fix no longer splits across two pages.
- On phones the Group picker fits its row when a group has a long name: it cuts the name it shows instead
  of widening Today, Clients, What changed, the All clients pages and the month-end queue.
- **A large month-end no longer loses emails to Microsoft's sending limit.** Exchange Online takes 30
  messages a minute from one mailbox; approving more clients than that at once had the rest refused ("429
  ApplicationThrottled") and left Approved with "Send failed", to be sent again one by one. Approvals and
  scheduled report emails now go out at that pace and wait out Microsoft's "too many messages" and "service
  unavailable" answers, for up to ten minutes, before they count as failed (in a longer outage the rest fail
  at once, as before). A test email or Send now from a page still sends at once.
- **The month-end queue flags a client a whole data source never came in for** ("Mailboxes not collected",
  or "2 data sources not collected") instead of marking it Ready, so a client whose Exchange access was
  never granted isn't approved and sent a report with that part missing. A client that removed the app,
  whose report could only say "Nothing has been collected, so no security checks could run", is flagged
  "No checks could run": it was marked Ready and sent in bulk before.
- On the public demo, picking a client group in the Group picker now shows that group, and the choice
  follows to All clients, What changed and the other group-aware pages. Before, the page went straight back
  to every client, because demo visitors have no sign-in to keep the choice on.
- Pages no longer scroll sideways past the edge of the window: the All clients Checks page and Projects
  (hidden text in their tables widened the page), and on phones the monthly review's buttons and the
  History list on person, mailbox, group and site pages, where a long address now wraps.

### Security

- Disconnecting someone's Microsoft account from their user page now needs the right to manage users, and
  only an Administrator can do it to an Administrator. It needed only the right to change settings.
- With staff passwords turned off, a staff account's right password now gets the same answer as a wrong one,
  and counts as a failed attempt.
- **Roles limited to some clients stay within them.** A custom role that sees only some clients, or a
  person given a capability for themselves, could reach other clients through what runs Office Sentry:
  client groups, editing a role held by someone with more access, the client import preview and team-wide
  settings. Now client groups can only be changed by someone who manages clients and sees every one; a role
  held by anyone who sees or does more than you can only be changed by an Administrator; the import preview
  leaves out other clients; and *Settings* and *System status* only work for someone who sees every client.
  The built-in roles were never affected.
- **A report area someone can't open stays closed everywhere.** A role without a report area (an Account
  manager has no identity reports, for example), or someone with an area taken away on one client, could
  still get that area's reports through a scheduled email, the report history or a report design, and the
  home pages counted findings they couldn't open. Now a schedule only sends reports its maker can open on
  that client, and only someone who can open everything a schedule sends can change it; the report history
  lists only reports the person can open and downloads need *Download files*; designs leave out tables the
  viewer can't open; and the Clients, Today and Accounts pages and a client's home page count and show only
  what the person may see. Every report email opens with the client's security summary, so setting one up,
  changing it or previewing it, and previewing alerts, now needs *Security findings and reviews*: First line
  no longer previews emails.
- **Draft commentary waits for approval in every email.** For a client whose month-end reports wait for
  approval, a monthly review attached to another scheduled email carried the month's commentary while it was
  still in review. It now carries it once the month is approved. Clients also no longer see which member of
  your team sent an email by hand, and staff-only notes follow *Review month-end reports* on each client.
- **Release images you can check by their version tag.** Each release's multi-platform image, the one its
  version tags point at and `docker pull` fetches, now has a signed build provenance of its own, so
  `gh attestation verify oci://ghcr.io/jackd99/officesentry:<version> --repo JackD99/OfficeSentry` passes
  ([SECURITY.md, "Checking a release"](SECURITY.md#checking-a-release)). Until now only each platform's build
  was signed. The release notes give the image's digest.
- The image no longer includes pip, which nothing uses once it's built and whose bundled copy trailed pip's
  own security fixes.
- The project's own GitHub workflows: the tools CI installs for itself come from a hash-pinned lock, and the
  jobs that publish images or deploy no longer leave their token in the checked-out code or build the website
  on the runner that holds the server's keys.
- The support package also sweeps the System status checks it includes, whose messages can quote a run's or a
  backup's error, and hides the portal's own address, the names a client or account had before it was renamed
  or deleted, the data folder's path, IPv6 addresses and ranges, and secrets written in quotes or as a header
  in printed data.
- Behind a reverse proxy the portal no longer takes a path prefix from the forwarded headers, and sends HSTS only
  when the visitor came over HTTPS, so a proxy that doesn't pass `X-Forwarded-Proto` shows by its absence
  ([Securing the portal](v2/docs/securing-the-portal.md#behind-a-reverse-proxy)). The brand colours and logo
  may be kept by the visitor's browser only, never a shared cache. The page that refuses a form sent with a
  stale token keeps its script, and email previews also refuse links to other base addresses and form targets.
- New tests attack client sign-in with Microsoft: a client's token can't reach another client, a staff
  account or a new account, and staff limited to some clients can't connect or disconnect anyone outside
  them. The isolation walk, the report area tests and the secrets crawl also run as a client signed in with
  Microsoft.
- Someone who manages users without being an Administrator, and has a capability taken away on one client,
  no longer counts as holding it everywhere: they can't give it to anyone, put it in a role, or change an
  account that holds it.
- The user pages no longer show a user manager who only sees some clients the client accounts of other
  clients, and the activity log shows a custom role that only sees some clients only the entries about
  those clients.
- The support package keeps clients as numbers for anyone who doesn't see every client: *Include client
  identifiers* is only offered to people who see them all.
- Webhook signing secrets must be at least 16 characters, since a short one can be worked out from a single
  signed request. A shorter secret already saved keeps working until it is changed; a long random one
  (`openssl rand -hex 32`) is best.
- Wrong passwords where a signed-in browser is asked for the password again (to change it, turn two-step
  sign-in off, or reset someone else's) no longer lock the account: the fifth signs that browser out. Someone
  holding a stolen session could otherwise keep its owner from signing in to end it.
- Recovery codes made before 2.2.0, still stored as a plain SHA-256, are put under the recovery code key when
  the portal starts, so a copy of the database can't be used to work them out. They keep working.
- New tests attack sign-in, sessions and forms on every route: a form sent without this browser's own token
  is refused, opening a page never changes stored data, sign-in answers the same whatever was wrong, and a
  copied cookie stops working whenever its session ends.

## [2.2.0] - 2026-10-11

Who can open what, and evidence for more than Cyber Essentials. The headlines: Site access, Site
permissions and File and folder permissions reports for SharePoint and OneDrive; seven more evidence packs
(IASME Cyber Assurance, ISO 27001, UK GDPR, CIS Microsoft 365, NIST CSF 2.0, SOC 2 and the Essential
Eight), with insurance and supplier questionnaires judged the same way; a page for every mailbox, group and
SharePoint site; roles, and staff sign-in with Microsoft; Teams, Mail flow, Administrative units and Licence
changes reports; and a monthly review that leads with the answer. Read **Action required** before updating:
uptime monitors and signed webhooks change, and nine new read-only Microsoft permissions are asked for once.

### Action required

- **Uptime monitors that put the monitoring token in the address** (`/health/ready?token=...`): the token
  now only works as a header, since addresses end up in proxy logs. Set the monitor to send
  `Authorization: Bearer <token>` and take the token out of its URL; until then it sees only whether Office
  Sentry is ready (200 or 503), not the checks ([v2/DEPLOY.md, "Is it working?"](v2/DEPLOY.md#is-it-working)).
- **Webhooks that check the signature** (a signing secret under *Settings → Alerts*): the signature now covers
  a timestamp, so a copied request can't be sent again. `X-OfficeSentry-Signature` is `v1=` and the HMAC-SHA256
  of `X-OfficeSentry-Timestamp`, a full stop and the body, instead of `sha256=` and the HMAC of the body, and
  `X-OfficeSentry-Key-Id` says which secret signed it. Change your receiver to check the new signature when you
  upgrade (it can accept either while you switch); until then it refuses every alert ([v2/DEPLOY.md, "Signed
  webhooks"](v2/DEPLOY.md#signed-webhooks)). Teams and Slack don't check signatures, so they need nothing.
- **Staff sign-in with Microsoft** needs nothing on upgrade: it's off until an admin sets it up.

### New Microsoft permissions

Nine read-only application permissions, released together so each client approves once. After updating,
press **Update the app** under *Settings → App connection* (or run `update-app`), then send each client the
approval link from its **What's new** page under *Onboarding* ([v2/DEPLOY.md, "When a release adds
permissions"](v2/DEPLOY.md#when-a-release-adds-permissions)). Until a client approves, everything else keeps
working and the reports that need them say they're waiting for approval.

| Permission | API | For |
|---|---|---|
| `Channel.ReadBasic.All` | Microsoft Graph | Teams channels, including private and shared ones |
| `ChannelMember.Read.All` | Microsoft Graph | Who is in each private and shared channel, guests and people from other organisations |
| `TeamsAppInstallation.ReadForTeam.All` | Microsoft Graph | Apps added to each team |
| `ReportSettings.Read.All` | Microsoft Graph | Whether usage reports hide people's names |
| `PrivilegedEligibilitySchedule.Read.AzureADGroup` | Microsoft Graph | People who can activate a privileged group's membership (PIM for groups) |
| `BitLockerKey.ReadBasic.All` | Microsoft Graph | Whether each device's BitLocker recovery key is saved (never the key) |
| `DeviceManagementConfiguration.Read.All` | Microsoft Graph | Intune configuration and compliance policies |
| `DeviceManagementApps.Read.All` | Microsoft Graph | Intune app protection policies and deployed apps |
| `Sites.Read.All` | Office 365 SharePoint Online | SharePoint group members and who has access to each site and list |

Setting up staff sign-in creates a separate app in your own tenant with no API permissions.

### Database upgrade

Yes, applied on start as usual: migration 37 adds a table for the search index, migration 38 adds
Microsoft account links on users and how each session was started, and migration 39 adds roles. Nobody's
access changes: today's admins become **Administrators**, analysts become **Second line** and client accounts
**Client viewers**, each holding exactly what the old role could do. As ever, a copy of the database is made
first. Migration 40, for the permission batch, adds a column on app connections and a table for each
client's approval.

### Added

- **A Get started checklist for new installs.** After creating the first admin, the home page lists the
  four steps to the first report (the app connection, the first client, its consent and its first
  collection), ticks each off as Office Sentry sees it done and goes away after the first collection.
- **Roles and capabilities.** What someone may do is now a role made of capabilities (which report areas
  open for them, downloads, refreshing data, accepting risks, setting up emailed reports, reviewing and
  approving month-end reports, projects, custom reports, managing clients, users or settings) and a scope
  (every client, or the clients and groups granted to them). Seven built-in roles: **Administrator**,
  **Team leader** (every client and every report, manages clients and approves month-end reports, not users
  or settings), **Second line** (what an analyst could do), **First line** (looks things up: people,
  identity, email and device reports, nothing to change), **Account manager** (licences, renewals,
  month-end reports and projects for their clients), **Auditor** (every report, read-only) and **Client
  viewer** (a client's own people). The user page picks a role and shows what the person can do, and an
  admin can give or take away single capabilities for one person, everywhere or on one client (taking away
  always wins; a client account only ever holds report capabilities). The menu, a client's tabs and the
  report picker show only what the person may open, every page and download checks on the server, and the
  cross-client pages leave out a client where a capability was taken away. There is always at least one
  Administrator: the last one can't be demoted, disabled or deleted.
- **Roles** (*Settings → Users → Roles*): change what a built-in role holds (not Administrator), put it back
  to its default, or add custom roles from scratch or as a copy of another, with a preview of the menu and
  client tabs the role opens. Changing a role signs out everyone holding it, so they pick it up at their next
  sign-in, and every change is in the activity log. On a person's page, **Customise** sets single
  capabilities for them: everywhere (as the role, allowed, or taken away) or on one client.
- Users and roles can be handed to someone who isn't an Administrator: they give out only what they hold
  themselves, only on the clients they see (other clients' names don't show), can't change their own role
  or access, and can't change an Administrator or anyone who can do or see more than they can.
- **Settings → Support** and a support package: one zip of the version, settings, health checks, recent
  failures and the portal's and worker's logs to attach to a bug report, with keys, certificates, tokens,
  addresses and client names taken out (clients appear as numbers unless you tick *Include client
  identifiers*). `python -m officesentry support-package` makes the same zip from the shell when the portal
  won't start, over a broken database or a configuration that won't load.
  [Getting help](v2/docs/getting-help.md) says what's in it.
- The portal and the worker keep a short rolling log in `<data dir>/logs/` (three files of 2 MB each), and
  every line says which request, user, client, run or task it belongs to. A page that fails shows a
  reference to quote; the same reference is on the error's line in the log and in the `X-Request-ID` header.
- **Site access** report (Files and Teams): who owns, administers and can reach each SharePoint site.
  Sites with no enabled owner or only one, each site's owners, administrators, members and guests, what
  the default library grants and to whom, every guest with the sites they can reach, and who administers
  many sites. A new check, "Every site has at least two owners", flags ownerless and single-owner sites.
  Read with the existing `Sites.Read.All` permission from each site's user list and default library;
  members of SharePoint groups on sites with no Microsoft 365 group are in Site permissions.
- **Site permissions** report (Files and Teams): each team site's SharePoint groups and their members, who
  holds which permission level, and the lists, libraries and subsites with their own permissions, with a check
  for guests with full control. Needs the SharePoint permission (Sites.Read.All on Office 365 SharePoint
  Online) from the next consent update; until a client approves it, the report says it's waiting.
- **Staff sign in with Microsoft.** Under *Settings → Staff sign-in*, an admin presses *Sign in to
  Microsoft* and Office Sentry creates a small sign-in app in the MSP's own tenant, with an app role for each
  built-in role (Admin for Administrator, TeamLeader, Analyst for Second line, FirstLine, AccountManager and
  Auditor) to assign people or groups to in Entra; a custom role gets an app role value of its own on the
  same page. The role follows Entra at every sign-in. Staff then press *Sign in with Microsoft* and use their
  work account, under the MSP's own Conditional Access and MFA; new staff get an account at their first
  sign-in, existing accounts link from their Account page. Passwords stay as the break-glass route until
  turned off, and `python -m officesentry staff-sign-in --passwords on` turns them back on from the
  server. Client accounts keep passwords. See [docs/staff-sign-in.md](v2/docs/staff-sign-in.md).
- **The monthly review leads with the answer.** The PDF and page now open with two summary pages: *At a
  glance* (what was checked, what changed, key figures, the severity bar) and *This month* (findings
  found and fixed each month as a chart, what was done, what to do next). Everything else (what changed
  in detail, the Secure Score trend, each failing check with the accounts affected, licences, passing
  checks, accepted risks, checks that couldn't run) follows as an appendix the summary links into.
  A **Summary PDF** button, and a "Monthly review: summary only" option in report plans and email
  schedules, give the two summary pages on their own.
- **Quarterly review.** A new starting point in the report designer (Month-end → Report designs): three
  months of Secure Score and findings, what was fixed in the quarter, the projects on the table and
  where each stands, licence spend a month and a year with the waste, and what's coming up in the next
  90 days. Its five blocks (Three-month trend, Fixed this quarter, Projects, Licence spend, Coming up)
  can go in any design, and text blocks take `{quarter}`. The demo data includes one under Custom
  reports.
- **What's new, for permissions.** When a release adds permissions, the Onboarding tracker lists the clients
  still to approve them ("New permissions to approve", then sent, then approved), and each client's **What's
  new** page says what every new permission reads and adds, with the email to send, the approval link and a
  PDF for the client. The App connection page updates your app registration with one sign-in (**Update the
  app**), and the new `update-app` command does the same. A client that hasn't approved yet stays *Healthy*:
  the missing permissions are a step to do, not a problem.
- **Teams channels, guests and apps** report (under *Files and Teams*): each team's private and shared channels
  with their members and owners, the guests and people from other organisations in them, the apps added to
  each team (custom uploads flagged), and teams nobody has used in 90 days. Usage reports also read your
  tenant's "conceal names" setting, so they say outright when Microsoft hides names.
- **Mail flow by domain** report (under *Email*): how much mail each domain received, sent and passed between
  colleagues, and how much was delivered, sent to Junk, quarantined or failed, per day for 30 days, with domains
  where more than 5% of mail fails flagged. It also lists Microsoft's top spam and phishing recipients for the
  last 30 days. Only counts are kept from the message trace, never subjects or addresses; it needs no new
  permission (Global Reader, as for distribution lists).
- **File and folder permissions** report (Files and Teams): who can open each shared file or folder in
  SharePoint and OneDrive and how (given access directly, sent a link, an anyone or organisation-wide link),
  who shared it and when, what was newly shared in the last 30 days, links past their expiry or expiring
  within 30 days, and access by person with guests and outside addresses first. The Shared files scan now
  records files and folders shared with colleagues too (so "who can access what" is complete), the sharer and
  date from Microsoft, and treats a link past its expiry as no access. A new check, "People outside can only
  view shared files", flags files and folders guests or outside addresses can edit.
- **The Shared files scan asks for changes only.** After a library's first walk, each night follows
  Microsoft's delta link for it and re-reads the permissions of changed items only; the rest keep last
  night's answer. Every library is walked whole again after 30 days (or when Microsoft drops the link), so a
  large client's nightly scan is a fraction of what it was.
- **Administrative units** report (Identity and access): every unit with its membership (assigned or dynamic,
  and whether the rule is paused), restricted management units, how many users, groups and devices are in
  each and which admins are scoped to it; every scoped admin, flagged when the account is blocked or a guest;
  and the members of each unit by name. A new Administrative units collector reads them with the permissions
  the app already has, and each person's page shows the units they are in and administer.
- One page per mailbox: Users > Mailboxes lists every mailbox with its size, forwarding, who else can
  open it and its inbox rules, and each opens a page with what needs attention first, then size and growth
  over the retained months, forwarding and inbox rules, who can open or send from it, protocols and
  settings, its automatic reply, the phones syncing it, email activity, open findings and what changed.
  Mailbox addresses in reports and search results open the page, and it downloads as PDF and XLSX.
- One page per group: Users > Groups and teams lists every team, Microsoft 365 group, security group and
  distribution list with its owners, members, guests and membership type, and each opens a page with what
  needs attention first, then its owners, members and the groups inside it, what membership gives
  (Conditional Access policies, admin roles, licences), its mail settings and traffic, the team's site with
  its headline sharing figures, how it's set up, admin changes, open findings and what changed. Group names
  and addresses in reports, the person page and search results open the page, and it downloads as PDF and
  XLSX.
- The **Empty, nested and dynamic groups** report now also lists teams and Microsoft 365 groups the
  expiration policy will delete within 90 days (with their owners, flagged when no owner can sign in to
  renew them), role-assignable groups (whose members hold admin roles, flagged when a guest is in one) and
  every group that still holds a blocked account, naming the accounts. Group nesting keeps the member IDs
  of security groups and distribution lists for that. **Coming up** and its weekly email list the teams and
  groups about to expire alongside renewals and app secrets.
- **Licence changes** report (Tenant and licences): every paid licence given to or taken from an account, with
  when it happened (to the day for the last month, to the month before that), whether it came directly or
  from a group, and, where the directory audit log has been read, who made the change. Licences bought and
  assigned month by month for the last year with what they cost at your prices, a chart of assigned licences
  against bought, and how bought licences and the monthly cost moved since a month ago, for checking a
  client's bill. Built from Office Sentry's own history; no new permission. The monthly review's "since last
  month" changes and What changed now list who was given or lost a licence.
- **Deploy guides by platform** ([v2/docs/deploy](v2/docs/deploy/README.md), and under *Deploy* on the
  website): Portainer; Dockge, Komodo, Coolify and Dokploy; Unraid, Synology and TrueNAS; Kubernetes (AKS,
  EKS, GKE, k3s and others); Azure and AWS virtual machines; DigitalOcean, Google Cloud, Linode, Vultr,
  Oracle Cloud and other VPS hosts; and Cloudflare (DNS only, a Tunnel with Access, or proxied). With them
  come a one-file stack for container managers and NAS systems (`v2/deploy/stack/compose.yaml`), Kubernetes
  manifests (`v2/deploy/kubernetes/`) and a start-up file for a new cloud server
  (`v2/deploy/cloud-init-server.yaml`). Each guide says which of its steps have been tested.
- One page per SharePoint site: Users > Sites lists every site with its storage, files, sharing links, last
  activity and open findings, and each opens a page with what needs attention first, then its storage over the
  retained months with the libraries and largest files that fill it, its sharing settings and the files shared
  from it, the team or Microsoft 365 group behind it (or its owner), its activity, open findings and what
  changed, with links to the Site access, Site permissions and File and folder permissions reports for who
  can reach it. Site addresses in
  reports, the group page and search results open the page, and it downloads as PDF and XLSX.
- Four checks in areas that were thin. **Accounts:** no account reports to a manager whose sign-in is
  blocked. **Guests:** no guest from another organisation owns a team or group. **Storage:** no mailbox and
  no OneDrive is at or over 90% of its quota (high once it's full). Each goes in the project an MSP would sell
  it under (account clean-up, sharing and guests, storage), with an effort estimate.
- Evidence by certification: a client's Evidence page now starts with the scheme they are going for.
  Cyber Essentials and Cyber Essentials Plus (IASME question set version 16, April 2026, on Requirements for
  IT Infrastructure v3.3) are judged from the Microsoft 365 data as an assessor would, control by control:
  Pass, Fail (any gap fails, auto-fail questions marked), Partly, or Your evidence where Microsoft 365 can't
  show it, with the figures, the fix and a text to paste. The page leads with what to fix before applying,
  compares with last month, three months or a year ago, lists what the CE Plus assessor tests, and carries
  the answers for the IASME portal with one-tap copy. Downloads: PDF, Word, plain text, XLSX and CSV.
- The cyber insurance proposal and the supplier security questionnaire are judged the same way, as two more
  packs on the Evidence page: each control Pass, Fail, Partly or Your evidence (a gap on a few accounts is
  Partly, since insurers price the risk rather than refuse it), with the figures, the fix and the form's
  answers to paste. The emailed
  "Cyber insurance evidence pack" is now this pack; the old controls view and its links open it.
- Three more packs on the Evidence page. **IASME Cyber Assurance** (Level 1 and Level 2), theme by theme from
  governance to incidents, judged strictly like Cyber Essentials. **ISO/IEC 27001:2022 Annex A**: the
  controls Microsoft 365 evidences (5.14 to 5.23, 6.5, 6.7, 7.9, 8.1 to 8.16 and more) with their ISO numbers,
  for the Statement of Applicability and the audit. **UK GDPR security and accountability**: the ICO's
  security outcomes (A to D) plus the records a client or the ICO asks for after a breach (record of
  processing, processor contracts, privacy notice, rights requests, DPIAs, retention, the ICO fee and
  72-hour breach reporting). Beyond the UK: the **CIS Microsoft 365 Foundations Benchmark** (the
  recommendations Office Sentry reads, all judged from the data), **NIST CSF 2.0** by category, **SOC 2**
  Trust Services Criteria (Security and Availability) and Australia's **Essential Eight** at Maturity Level
  One. Twenty-one new fill-in answers cover the governance, data protection and hardening questions
  Microsoft 365 can't see, each written once and reused by every pack.

### Changed

- [Running it on your own server](v2/DEPLOY.md) no longer has the Hetzner walkthrough, which was written for
  the project's own server. Off-site backups, the restore drill and restoring from the off-site copy are now
  written for any server, with `deploy/jobs.sh` run in the folder with `docker-compose.yml`.

- Pages that show every client at once stay quick as the number of clients grows. The insurance evidence
  rollup, every report's All clients rollup, the month-end queue, Recommended projects and the Accounts home
  page now read rows the worker keeps up to date after each collection, as What changed and the check
  matrix already did; a row is rebuilt the moment anything behind it changes, so nothing shown is older
  than the live page would be. At 200 clients the Accounts page went from 6 seconds to half a second, the
  month-end queue from 3.4 seconds to under a tenth, the insurance evidence rollup from 4 seconds to under
  a tenth, and a report's All clients rollup from about a second to under a tenth.
- The sidebar search reads an index the worker keeps, instead of scanning every client's data on each
  search. A client whose index is behind its latest collection is still scanned, so nothing is missed.
- PDFs of an All clients rollup, What changed and a client's change report keep the first 2,000 rows and
  say so, as table reports already did, so a very large client can't run a download into the server's
  timeout. The spreadsheet downloads still have every row.
- `DEPLOY.md` gives measured page, download and worker times at 200 clients ("How fast"), and
  `scripts/timings.py` measures them.
- **"Clients" for the companies you look after.** Pages, menus, emails, PDFs, spreadsheets and the docs now
  say client where they said tenant; "tenant" is kept only for the Microsoft 365 side (Tenant ID, consent in
  the client's tenant). In the menu, Tenants is now **Clients**, All tenants is **All clients**, and under
  Settings, Client tenants is **Client settings** and Tenant groups is **Client groups**. The account
  manager's home page (was "Clients") is now **Accounts**. Columns headed "Tenant" are now "Client";
  saved views and bookmarked links that filter or sort on that column keep working. The group digest is
  now the "Client digest", and its spreadsheet is named `client-digest-...`.
- **Shorter pages.** A page with several long tables shows the first 10 rows of each on a laptop (5 on a
  phone) with "Show all N rows" under it, so the next table is a scroll away; a page with one long table
  keeps every row on a laptop and 20 on a phone. A cell listing more than three accounts or items shows the
  first two and "and N more", which opens the rest. On a phone, short values in a stacked table sit beside
  their label instead of under it. The SharePoint storage and Sign-ins reports went from about 35,000 pixels
  tall on a phone to under 15,000, and Devices from 21,000 to 6,000.
- **A person's page, and the new mailbox and group pages,** open with a summary (what needs attention and
  open findings beside the account's facts), then each part at the page's full width, so no table is
  squeezed into a narrow column. Every part folds to its heading: open on a laptop, folded on a phone, and a
  "Details" link opens the part it points at.
- **Data collection** lists the sources that need a look first and folds away the ones that collected fine;
  the **month-end review** shows each failing check on one line with "Add a note" at its end.
- A user's settings show what their role opens beside the form on a wide screen.
- Report tables and a person's page show dates as "8 Oct 2026, 09:22" rather than `2026-10-08T09:22:00Z`.
- **Reports use the screen.** Pages can be 1,600 pixels wide instead of 1,240, and the list of reports is an
  "All reports" menu above the report (every report in columns, with a search box, and the report's area
  beside it) instead of a column beside it, so a report's table gets the page's width. "Show as it was on"
  sits on the same row. On a 1920 screen the All users table shows 9 of its 11 columns instead of 6.
- In report tables a plain flag is a small label beside the row's first value instead of a column that's
  empty on most rows (named ones, such as Severity on Findings, stay columns). In wide tables, columns that
  explain a row ("What it means", "What to check", "Why" ...) are a line under it, so the facts stay side by
  side; downloads keep them as columns. The links to a report's tables look like buttons.

### Fixed

- Nothing on a phone is wider than the screen any more: the person page, a second client's overview and the
  offboarding page scrolled sideways because a long address or a two-column grid didn't fit.
- In the monthly review on a phone, the account or item in each finding was squeezed into a third of the
  card, one word per line; it now uses the card's width, with its severity beside it.

- An Admin activity collection could be marked partial, with a warning that Microsoft timed out, when a
  second ticked over between two readings of the clock during the run; nothing was actually missing.
- DKIM is now judged for every domain Microsoft 365 sends for, not only domains whose MX records point at
  Microsoft 365. A domain behind a mail gateway (Mimecast, Proofpoint and the like) whose SPF record still
  includes `spf.protection.outlook.com` has its selector CNAMEs checked, and the finding says why; a domain
  Microsoft 365 doesn't send for stays "n/a". Before, those domains were skipped and the check could read "No
  domain receives mail through Microsoft 365" for a tenant that sends everything from Outlook.
- Admins who hold their role through a group (a role-assignable group, active or eligible through PIM) were
  invisible to the admin checks and the Admins report. The group's members are now read each night and
  checked like any other admin; the Admins report says which group a role comes through.
- A Conditional Access policy that accepts "MFA **or** a compliant device" no longer counts as requiring MFA,
  since a compliant device lets people in without it. The finding names the policy and the other choice.
- MFA policies that leave out roles or guests are now listed. Leaving out admin roles is only raised when no
  other policy requires MFA of the people holding them.
- The Global Administrator count leaves out disabled accounts and apps, and no active Global Administrator
  is its own finding instead of reading "Only one".
- Guests that can activate an admin role through PIM are flagged like guests that hold one, and a guest or
  app with several roles is one finding naming them all.
- MFA coverage treats only active privileged roles as admin roles, so a person with a read-only role
  (Directory Readers, say) gets the same severity there as on the Findings tab.
- The Admins report no longer hides Office Sentry's own app when it holds a privileged role: it only needs
  Global Reader.
- Shared mailboxes that need their licence (an archive, a hold or over 50 GB) aren't flagged as disabled
  accounts holding one.
- An inbox rule that moves mail mentioning payments, or marks it as read, into a folder Office Sentry
  couldn't name (without the Exchange role) is raised for review instead of passing.
- Inbox rules: an account with no Exchange Online mailbox no longer makes the collection partial every night
  on tenants that haven't given the app the Exchange role.
- SharePoint refusing the app while Sites.Read.All is granted is reported as SharePoint's own restriction,
  not as a missing permission to re-consent.
- When a tenant's Entra ID P1 licence isn't known, every collector now asks for the P1 data and lets
  Microsoft's answer decide, instead of some skipping it.
- A device that last checked in today, and dates written as "3 Sep 2026", are now dates to the table
  filters ("In the last 30 days") and sort as dates.
- A view-only anyone link with an expiry date is medium on the Shared files report, as on the finding.
- An accepted risk's review date must be a real date: one like 31 February would never come round.
- Outbound forwarding fails only when the default policy allows it. A scoped policy that allows it for named
  mailboxes, which is what the recommendation asks for, passes and is named in the summary.
- A mailbox forwarding to a recipient Office Sentry couldn't look up is flagged, instead of counting as
  internal.
- A disabled app with risky permissions is low, and says it's disabled. Entra Connect's own provisioning
  certificates, which it renews itself, are only flagged in their last 7 days.
- A custom user consent policy is flagged for review rather than passed as "low-risk permissions", and the
  Guests report names it.
- Guest invitations are "couldn't check" when Microsoft doesn't say who can invite, rather than a pass.
- Devices Intune couldn't evaluate (error, conflict, unknown) are low findings, since Conditional Access
  blocks them like non-compliant ones.
- Risky sign-ins is "couldn't check" when the sign-in log was cut short and nothing was found.
- Active trial licences are no longer costed, or counted as unused, in Licences and subscriptions, Licence
  waste, the unassigned licences check and the monthly review.
- What changed tells two subscriptions of one licence apart, so a seat change on one is one changed row
  rather than one added and one removed.
- What changed no longer lists every mailbox, OneDrive, site and library because its size or file count
  moved. Those columns are compared like day counts; a mailbox or site that crosses into a table (nearly
  full, say) still shows.

- Wide report tables take the width their columns need and scroll sideways, with the flag and name
  staying in view and a shaded edge where there is more, instead of squeezing their text column into a
  few words a line. The settings links wrap on laptops instead of running off the page, the rows of
  choices on Onboarding, Month-end and Questionnaires and evidence look like the rest, and counts on
  those rows and the warning lines of a run log are readable.
- A report email retried after midnight, sent again with Retry the next week, or approved late now names
  the month, week or quarter it was for, and carries that month's commentary, instead of the day it went out.
- A tenant nothing has been collected for yet is no longer emailed an empty report: the send fails with the
  reason and is retried.
- Send now and Retry wait while the timer is already sending that schedule's period, so a period can't go
  out twice. A failed Send now is logged as a failure.
- Approving a month-end report for a client with nobody to email no longer marks the month Sent: it stays
  Approved, flagged "Nobody to email" in the queue, with a Send again once a contact is added.
- A month-end email to a client with more than 20 contacts keeps the team's hidden copy, and Monthly report
  coverage names the contacts left off.
- The weekly digest's count of new critical and high findings leaves out accepted risks, as its list does.
- The plain-text part of a report email leads with the verdict and says when the data is old.
- Pausing and resuming an email schedule is saved as one change.
- The collection check and its alert no longer clear on a night every client failed just because one
  client's report refresh ran since.
- A system alert or certificate warning that no email or webhook took is tried again after 15 minutes,
  rather than being marked sent.
- Turning off off-site backups no longer leaves the Backups check warning for good: the nightly job and the
  restore drill record that they aren't set up.
- The server's uptime ping asks `/health/ready`, so the monitor hears when the worker stops or the disk
  fills, not only when the portal is down.
- `restore` now works over a damaged database: the damaged file is moved aside whole as
  `backups/pre-restore-<time>-damaged.db` and the backup goes in. A locked database, or no room for the
  safety copy, makes it refuse and say why, changing nothing. `deploy/jobs.sh restore` leaves the portal
  and worker stopped when the restore fails, rather than starting them over an empty database.
- A nightly backup whose activity history copy failed says the database was copied and what failed, rather
  than "No backup made", and still removes old copies.
- One huge client can't make the worker look down. The shared-files scan has a night's share of pages and
  time (about a million items or two hours); the libraries left over keep their last results and are
  scanned first the next night. The daily pass (retention, the dashboard rows) runs beside the worker's main
  loop rather than in it, and a run that finds the database locked as it's recorded is tried again for a
  few minutes rather than failed later as "worker stopped".
- A database upgrade on a large database no longer fails the deploy: the portal's health check allows 15
  minutes to start, the start script waits that long and then starts the worker, and Docker keeps the
  containers running while it is itself updated (`live-restore`, on new servers).
- The file pickers on Branding and the onboarding import look like the portal's other buttons and show
  the chosen file's name, the Activity log's filters sit level on one row with their button, the partial-run
  notice carries the same icon as other notices, each Data retention section says plainly what the next pass would
  delete, the onboarding "Send link" button has its full label, and a report plan's Save and Cancel stay in view
  on a long form like the scheduled-email form's.
- A deploy no longer copies the portal's settings files, among them the off-site backup password, into
  the public demo's folder on the server, and removes the copies earlier deploys left. The temporary SSH
  rule it opens in the Hetzner firewall is removed by a second job too, in case GitHub loses the deploy
  job's runner before it can close it.
- A long write to the database (a restore, a backup, a large delete) no longer makes every page fail:
  pages don't wait for it to note a sign-in was seen or to store a dashboard row, and a change that
  still finds the database locked after five seconds is answered with "Office Sentry is busy right
  now, try again in a moment" instead of an error page.
- On Windows without Docker, an account's page no longer fails once its sign-in history is kept: the
  dates on it are written the same way on every platform.
- A tenant whose consent is missing the AuditLog.Read.All permission still gets its users collected each
  night, with the run partial and the permission named, instead of the Users collection failing.
- An Exchange list longer than 200 pages (200,000 results) is cut there with a warning naming the
  cmdlet, instead of failing the whole collection.
- A session or proxy setting that can't work (`OFFICESENTRY_SESSION_HOURS=0`, which signed everyone out
  on their next request) stops the portal at start with a plain message, like the other settings.
- A form sent after the session had ended comes back, after signing in, to the page the form was on
  rather than to an address that only takes forms ("Method not allowed").
- The daily rebuild of the What changed and check matrix rows is no longer lost for a client whose
  rows were being refreshed at that moment.
- The advice for Cloudflare or another CDN in front of the proxy (`OFFICESENTRY_TRUSTED_PROXIES=2` alone)
  left every visitor looking like the proxy, with the bundled Caddy and the nginx example alike, so they
  all shared one address's sign-in limits. [Securing the
  portal](v2/docs/securing-the-portal.md#behind-a-reverse-proxy) now says what Caddy, nginx and Traefik each
  need to trust the CDN's addresses.

### Security

- Resetting someone else's password, two-step sign-in or sessions from their user page asks for the admin's
  own password, as the account page does before the same changes, so a stolen admin session isn't enough.
  Wrong answers count towards the admin's own sign-in lock.
- Recovery codes are stored as an HMAC under a random key kept encrypted with your encryption key, rather
  than a plain SHA-256, so a copy of the database alone can't be used to guess them. Codes made before this
  release keep working; making new ones on the account page stores them the new way.
- The two-step setup page makes a new authenticator secret each time it's opened, so someone who saw the
  page earlier (with a stolen session, say) doesn't know the secret the person goes on to add.
- Changing an app connection's client ID (a different app registration) no longer leaves its tenants marked
  as consented: each one needs the client to approve the new app, links already sent are marked not sent
  (they name the old app), and the page says how many clients must approve again.
- The public demo no longer keeps a visitor's address in the activity log when they open or download a
  report; what was opened is still recorded.
- Deleting a client no longer rebuilds the whole database inside the web request, which failed for want of
  room in Docker and left the client's data readable on disk while saying it was erased. The delete is
  quick, and the worker erases the last copies in the background, rebuilding the file only when there's
  room. If that can't be done, System status says so under **Deleted clients**, the team is alerted, and
  it's tried again every hour.
- Every response now carries `Cross-Origin-Opener-Policy` and `Cross-Origin-Resource-Policy: same-origin`
  and `X-Permitted-Cross-Domain-Policies: none`, and the bundled Caddy drops the `Server` header.
- The portal's access log (Docker and `serve`) records the path only, not the query string or the referer,
  which carried search terms, filter values and the one-time setup link.
- The containers get a process limit, and the bundled Caddy runs with every capability but binding its
  ports dropped, like the portal and worker.
- The Deploy workflow reads the server's address and the portal's name from the secrets `DEPLOY_HOST` and
  `OFFICESENTRY_DOMAIN` (and `OFFICESENTRY_SETTINGS` and `BACKUP_REPOSITORY` when they're secrets), since a
  public repository's run logs show every variable a step reads. Variables of those names still work; add
  each as a secret to hide it. The
  live canary takes the test tenant's ID from the secret `CANARY_TENANT_ID` for the same reason.
- The activity log now records pages people weren't allowed to open (another client's tenant, a staff-only
  page) and forms sent with a stale token, counted per person, address and hour with the latest page named,
  so a client account probing for other clients' data is visible under *Settings → Activity log*.
- Form-token, wrong-method, oversized-upload and server-error responses use the portal's own error page with
  plain wording, instead of the web server's.
- Passwords on lists of commonly used passwords (`password1234`, `qwerty123456` and 20,000 more of 12
  characters or longer), or containing the person's username or "officesentry", are refused wherever a
  password is chosen: first-run setup, the account page, the forced change after an admin's reset, and the
  admin's user forms. Existing passwords aren't checked until they're changed.
- A new docs page, [Securing the portal](v2/docs/securing-the-portal.md), lists what the portal does by
  itself, what the person running it has to do, and how to put it behind Caddy, nginx, Traefik or a CDN.
- The Deploy workflow gives the `HCLOUD_TOKEN` secret only to the two steps that open and close SSH, passes
  the firewall's ID between them as a checked number instead of through the environment of every later step,
  and writes the backup password and storage keys to disk only after the website is built, so the code it
  builds and the packages that build installs never see them. Nothing to change in your settings.
- Copy buttons put their own label back after "Copied" instead of re-reading it from the page as HTML.

## [2.1.0] - 2026-10-10

The first release from the public repository. The headlines: home pages for technicians and account
managers, onboarding many clients at once, answers for insurance and supplier questionnaires and Cyber
Essentials, client reports built from blocks, four Exchange reports, sign-in and audit history kept beyond
Microsoft's 30 days, and every report shown as the tenant was on any earlier day. Read **Action required**
before updating: the keys move to a volume of their own.

### Action required

- **Servers deployed with the Deploy workflow that ran the demo site** (`DEMO_ENABLED`): the password-protected
  demo is replaced by a public, read-only one that resets every night, meant for the project's own server
  ([v2/deploy/public/README.md](v2/deploy/public/README.md)). Delete the `DEMO_PASSWORD` secret. To keep a
  demo, follow that README (it opens port 443 to everyone, so the portal's allow-list moves to the
  `PORTAL_ALLOWED_IPS` secret); otherwise set `DEMO_ENABLED` to `false`. The old demo's data can go with
  `docker volume rm v2_officesentry-demo-data` in a shell.
- **Keys move out of the data volume.** `secrets.json` now lives in its own volume, `officesentry-keys`,
  so backups of the data never hold the key that decrypts them. Download the new `docker-compose.yml`
  with this release; the portal moves the file on its first start and logs **Moved the key file**. Then
  save a copy of `/keys/secrets.json` in your password manager ([v2/DEPLOY.md, "Where the keys
  are"](v2/DEPLOY.md#where-the-keys-are)). Going back to an older release afterwards: copy it back to
  `/data` first (v2/DEPLOY.md, "Rolling back an update").
- Activity history lives in a new folder beside the database, `/data/events` (monthly files of sign-ins and
  directory audit events). The `backup` command copies it into an `events` folder next to the database
  copies, and `restore` puts back any file that's missing. If you back up the data volume some other way,
  include `/data/events` ([v2/DEPLOY.md, "Backups"](v2/DEPLOY.md#backups)).
### New Microsoft permissions

None. The sign-in and directory audit logs were already read; they're now read incrementally and kept.
The new Exchange reports use more read-only `Get-` cmdlets under the Global Reader role clients already
assign, and automatic replies use `MailboxSettings.Read`, already granted, so no client approves again.

### Database upgrade

Yes: migration 0030 adds two small tables (`event_tenants`, `event_cursors`) for where each tenant's logs
have been read up to, migration 0031 adds `summary_cache` for the precomputed rows under Changed, and
migration 0032 adds `report_designs` (the client reports built from blocks under Month-end → Report designs),
migration 0033 adds `email_schedule_views`, the saved views a scheduled email sends, migration 0034 adds
`onboarding` (each new client's contact and how far their consent has got) and migration 0035 adds each
person's home page to `users`. The portal saves a `pre-upgrade-*` copy first, as always. The precomputed rows
fill in as the worker gets to each tenant; until then the pages build them as before.

Migration 0036 adds five empty tables for the daily history (`state_*`): the upgrade is instant and changes
no existing rows. The worker then copies the snapshots retention kept into the history in the background, a
few seconds a minute, oldest first, pausing while the disk is over 85% full. At 200 tenants that took about
12 minutes of worker time and 0.07 GB. To see the room it needs first, run `python -m officesentry history
--dry-run` (it writes nothing); `history` shows how far it has got, and `history --verify` checks that every
copied collection reads back exactly as its snapshot.

### Added

- Home pages by role, each opening with one sentence that says what needs attention. **Today**, for
  technicians: the clients that need someone today and why (new critical and high findings, failed
  collections, access not granted, anything due this week). **Clients**, for account managers: licence
  waste, renewals in the next 30 days, reports to approve and projects to propose, per client. Pick yours in
  Account settings; Home in the menu and the logo open it, and staff land on it when they sign in.

- Onboarding many clients (Settings → Client tenants → Onboarding): import tenants from a CSV (name, tenant ID
  or domain, group, contact; a preview first, nothing added until you confirm), then a tracker of every
  tenant's state (not sent, sent, approved, consented, Global Reader missing, connected) with a copyable
  consent link per tenant, a ready-to-send email, a "send this to your client" PDF pack (how to approve,
  what Office Sentry reads and never reads, how to remove it) and a mail-merge CSV of every link. Links
  sent to clients now work: their Global Administrator lands on a thank-you page instead of your sign-in
  page, and Office Sentry confirms the consent by signing in to the tenant (within minutes, then hourly for a
  month after a link is marked sent) and starts the first collection itself. No change to the app
  registration is needed: it uses the same redirect URI.
- Onboarding a client documents GDAP: a Partner Center technician whose GDAP role includes Privileged Role
  Administrator can approve the app and assign Global Reader for a client with their own partner account
  ([v2/docs/onboarding-a-client.md, "Through Partner Center (GDAP)"](v2/docs/onboarding-a-client.md#through-partner-center-gdap)).
- The project's website ([website/](website/README.md)): a page about Office Sentry and these docs as web
  pages with search, rebuilt from the repository whenever a doc changes, and a public read-only demo.
- Deploy workflow: a `restore-drill` action, backup status in `status`, and a `PRODUCTION_FROM_TAGS`
  variable that makes the portal take release tags only, as the published image pinned by digest.
- Activity history: every sign-in and directory audit event is kept beyond the 30 days Microsoft keeps them.
  Each collection reads on from where the last one stopped, so a run that times out, hits its page limit or
  is interrupted carries on next time with nothing lost or counted twice, and a busy tenant's sign-in log is
  no longer cut off at 50,000 rows without saying so. Defaults: every sign-in for 180 days, daily sign-in
  summaries for 25 months and directory audit events for 7 years (Settings → Data retention, "Activity
  history"). Deleting a tenant deletes its history.
- A tenant's Activity history page (Changes → Activity history, staff only): how far back each log is
  detailed from, the last 30 days, sign-ins per day, each month with a CSV of every sign-in, and admin
  changes worth a second look.
- Questionnaires and evidence (a tenant's Reports → Questionnaires): answers for cyber insurance proposal
  forms, supplier security questionnaires and Cyber Essentials (IASME's Danzell set, by question number), in
  each form's wording and ready to copy and paste, with the Microsoft 365 data and date behind each one.
  Questions Microsoft 365 can't answer (backups, firewalls, plans) show a text to complete, with the
  missing parts in brackets; an answer written once fills every form that asks it. Downloads: a PDF answer
  sheet, XLSX, CSV and plain text per form.
- Charts on the busiest report tables (sign-ins by country and by app, licences, MFA methods, admin roles,
  security gaps, device compliance, mailbox and site storage): each bar opens the rows behind it, and the
  chart follows the table's filters, on the page and in the PDF.
- Small trend lines beside headline figures (the last 90 days) on the dashboard, the detail reports and
  the monthly review's key figures.
- The SharePoint storage report has a chart of storage over time with where it's heading at the last 30
  days' rate, up to the date it reaches the tenant's storage limit.
- The Admin activity report covers the last 12 months of kept history, each person's page shows their
  sign-ins by month and admin changes from it, and What changed lists admin changes with their own dates.
- Scheduled emails can send saved views: a report with your filters, columns and sort, as a PDF, XLSX or
  CSV. Tick them on a client's scheduled email, or choose **Email this view on a schedule** from a report's
  Views menu. Email reports → Saved views sends a view with every tenant's rows (or one group's) to your
  team, like the All tenants "every row" page. A scheduled view keeps working if its saved view is deleted.
- Alerts can post "The October 2026 report for Contoso is ready" to Teams, Slack or your webhook when a
  client's report email goes out or a month-end report is published (Settings → Alerts, "A client's report
  is ready"; off until you tick it). The post links to the client's report history and never carries the
  files, so only people signed in with access to that client can open them.
- Report designs (Month-end → Report designs): client reports built from blocks in the portal, without code.
  Drag in a status verdict, key figures, failing checks, what changed, licences, a table from any detail
  report, your own text and more; set each block up in its panel; see it on a real client as you go. Start
  from an executive summary, a full review, a licensing review or a blank page. A design works for every
  tenant (a block with nothing to show for a client is left out), opens from the tenant's Reports tab as a
  page and a PDF, and a report plan or email schedule can send it like the monthly review.
- Four Exchange reports (Reports → Email): **Mobile devices** (phones and tablets syncing mail, with which
  app, when each last synced, leavers' devices still connected, devices left over from mailboxes that
  no longer exist and ones waiting for approval),
  **Automatic replies** (who is sending an out-of-office reply, who outside hears it, and replies on so
  long they look forgotten), **Distribution lists** (members, owners, outside senders, and empty,
  ownerless or unused lists, from a count of the message trace kept per day) and **Mailbox size trend**
  (each mailbox's growth over one and three months from Office Sentry's own snapshots, and when it will
  fill up). If the message trace isn't available to the app, lists show without activity and say why.
- Unused apps report: every app from outside Microsoft with when it last signed in (from Entra ID's app
  sign-in activity, which needs Entra ID P1), flagging apps unused for 90 days that still hold permissions.
- All users report: every account with its department, job title, manager, licences and last sign-in, each
  manager with their direct reports, member counts by department, and accounts reporting to a manager whose
  sign-in is blocked.
- Empty, nested and dynamic groups report: groups with no members, groups inside other groups (and how many
  levels deep), and dynamic groups with their rules, flagging paused ones.
- A "Directory clean-up" job on the Reports page that groups these with Inactive accounts and the recycle bin.

- Daily history: each collected object is stored once per version, with the collections it was valid
  between, instead of a full copy per collection. It's written alongside the snapshots (which every page
  still reads) and checked against each one as it's written, so a tenant can be shown as it was on any day.
  Kept for 25 months by default (Settings → Data retention, "Daily history"); about 2.5 MB a night at 200
  tenants ([v2/DEPLOY.md, "How long data is kept"](v2/DEPLOY.md#how-long-data-is-kept)).
- Reports as of any date: every detail report can show the tenant as it was on an earlier day (its downloads
  too), read from the daily history when that day's snapshot has gone, and What changed compares any two
  dates instead of only "now against N days ago". Sign-in detail, which retention keeps for less time, says
  when it's no longer held.

### Changed

- Tenant pages and reports are shorter to reach: the Reports tab lists every report (summaries and detail
  reports) in one searchable list beside the report on laptops and in one menu on phones, instead of three
  rows of buttons, and the tab bar stays at the top of the window as you scroll. On a laptop screen a
  report's first table rows now show without scrolling.
- What changed across all tenants and the All tenants check matrix open in a fraction of a second at 200
  tenants (What changed took about 30 seconds). The worker works out each tenant's line after its
  collection and once a day; the pages read those lines, and rebuild any line whose data has changed since.
- The monthly review's "What changed" lists each new or returning finding it counts, next to the fixed
  ones, with the tenant's own changes (new accounts, devices, forwarding) under their own heading. Before,
  it gave the count and the list below showed different items.
- Sizes from 1 TB to 10 TB show two decimals ("1.28 TB of 1.45 TB"), so used, free and total add up on
  the SharePoint storage report.
- The sign-in log and shared files' sharing are read without the fields Microsoft has retired (it marked
  both calls with a sunset date because of them, the sign-in log's on 31 August 2026). Office Sentry now asks
  only for the fields it uses, so nothing it relies on is being retired; reports and stored history are
  unchanged.

### Fixed

- A domain with several problems in one area (an SPF record ending in `+all` that also uses `ptr`, say)
  was stored on the Findings tab, in alerts and in the month-end count at its least serious problem. It is
  now stored at its worst, with every problem listed.
- A Conditional Access policy for all apps that excludes some (every app except Exchange Online, say) no
  longer counts as MFA, or a legacy sign-in block, for everyone; the check names the apps it leaves out.
  Excluding Microsoft Intune Enrollment, as Windows Autopilot needs, still counts.
- A DNS lookup that fails (a timeout, or a resolver answering SERVFAIL or REFUSED) no longer reads as the
  domain having no records: the domain shows "Couldn't check", its findings stay as they were, and the
  mail domain count isn't recorded as zero that night.
- Send now or Retry on a monthly report no longer moves the schedule back from a month that was approved
  and sent early, which made the timer email that month again, unreviewed.
- Editing a paused email schedule keeps it paused.
- Collections no longer fail with "database is locked" when other work writes to the database at the same
  moment: every write transaction now waits its turn.
- The page a client approves access from (*What Office Sentry reads*) and the consent pack now say what is
  kept from the sign-in and audit logs, and for how long, list every Exchange command, and mention the
  MTA-STS policy file fetched over HTTPS.
- Tenants on Office 365 G3 (GCC), A3 education or F3 frontline plans are no longer treated as having no
  Exchange or SharePoint, which left their mailbox, inbox rule and SharePoint reports empty.
- Windows Server is no longer reported as Windows 10 past end of support (or Server 2025 as Windows 11),
  on the Devices report or in the supported Windows check.
- An evidence pack control whose only check fails for the whole organisation (mailbox auditing turned off)
  reads "Not in place", as the questionnaire answer does, instead of "Partly in place".
- Re-issuing a month sends only the files of the new approval: a report since dropped from the plan, or a
  file named after the tenant's old name, is no longer attached again.
- What changed no longer lists every inactive account, deleted item and renewal as changed because its day
  count moved with the calendar.

### Security

- Client users no longer see the MSP team's email addresses on the tenant's Emails page: alert emails are
  left out, and report emails show only the client's own contacts.
- Encrypted off-site backups with restic to any S3-compatible storage, a weekly restore drill that proves
  the newest one opens, and the keys kept in a volume of their own, apart from the data and its backups.
- Wrong guesses at the current password on the change-password form now count towards the account's
  sign-in lock, as they already did when turning off two-step sign-in.
- `rotate-keys --new` saves the new keys beside the old ones before it re-encrypts anything, so an
  interrupted rotation can no longer leave stored secrets under a key that was never saved.
- The public demo no longer stores an authenticator secret on its shared visitor when the two-step setup
  page is opened.

## [2.0.0] - 2026-10-09

The first release of Office Sentry v2: read-only Microsoft 365 reporting for MSPs, rebuilt from the v1
portal. Everything below is new compared with v1.

### Action required

- **Installs that followed `main` with `git pull`** (before releases existed): the Docker setup now pulls
  the published image, `ghcr.io/jackd99/officesentry`, instead of building the folder. Add
  `OFFICESENTRY_VERSION=2.0.0` to `.env`, then `docker compose pull && docker compose up -d`. To keep
  building from the folder instead, add `COMPOSE_FILE=docker-compose.yml:docker-compose.build.yml` to `.env`.
- While the repository is private, the image is too: a server pulling it needs `docker login ghcr.io`
  with a GitHub token that can read packages.

### New Microsoft permissions

None beyond what each tenant already consented to. A new install asks each client tenant for the read-only
permissions listed in [What Office Sentry reads](v2/docs/what-office-sentry-reads.md).

### Database upgrade

Yes, for installs that ran a development build: the portal saves a `pre-upgrade-*` copy of the database
first, then upgrades it on start. New installs start with an empty database.

### Added

- Client-ready monthly reviews, insurance evidence packs and recommended projects, as pages and branded PDFs.
- Recommended projects are only work of half a day or more, with a rough estimate; smaller jobs are quick
  fixes on each client's page and in the month-end review. Admin account hardening is now part of Identity
  and Conditional Access, and Teams and groups governance part of Sharing, guests and Teams governance;
  their Proposed, Agreed or Declined status and notes move with them.
- Detail reports for identity, Exchange, SharePoint, OneDrive, Teams, devices and licences, each with
  filters, saved views and PDF, XLSX and CSV downloads.
- History for every tenant: what changed month over month, per tenant and across all tenants.
- One page per person, cross-tenant search, and an All tenants view of every report and check.
- Emailed reports, month-end review and approval, alerts to Teams, Slack, webhooks and email.
- Tenant pause, archive and delete; connection health with plain-English fixes; national clouds (GCC High,
  DoD and China).
- Tenant groups (Settings → Tenant groups) by tier, region, service level or anything else: a Group picker
  narrows the dashboard, All tenants, What changed, the month-end queue and Client tenants (and their
  downloads), a digest can cover one group, and an analyst can be granted every tenant in a group.
- Two-step sign-in, server-side sessions, an activity log, backups and a `restore` command.
- System status (Settings → System status) and system alerts: the team is emailed and the alert webhook posted
  when the worker stops, a backup fails, the disk is over 85% full or most tenants fail to collect.
  `/health/ready` answers 503 for uptime monitors when the portal can't do its job, with every check as JSON
  for a monitor holding the monitoring token ([v2/DEPLOY.md, "Is it working?"](v2/DEPLOY.md#is-it-working)).
- Releases: a versioned image on GHCR for amd64 servers with an SBOM, build provenance and a
  vulnerability scan; the version shows at the foot of the menu and on `/health`.

### Security

- Read-only toward client tenants: GET-only Graph calls and `Get-` Exchange cmdlets only.
- Certificate-based, app-only sign-in to client tenants; secrets are encrypted at rest and never shown or
  downloadable.
- Dependencies are installed from a hash-pinned lock file, and base images are pinned by digest.

[2.32.1]: https://github.com/JackD99/OfficeSentry/compare/v2.32.0...v2.32.1
[2.32.0]: https://github.com/JackD99/OfficeSentry/compare/v2.31.0...v2.32.0
[2.31.0]: https://github.com/JackD99/OfficeSentry/compare/v2.30.0...v2.31.0
[2.30.0]: https://github.com/JackD99/OfficeSentry/compare/v2.29.0...v2.30.0
[2.29.0]: https://github.com/JackD99/OfficeSentry/compare/v2.27.0...v2.29.0
[2.27.0]: https://github.com/JackD99/OfficeSentry/compare/v2.26.0...v2.27.0
[2.26.0]: https://github.com/JackD99/OfficeSentry/compare/v2.25.0...v2.26.0
[2.25.0]: https://github.com/JackD99/OfficeSentry/compare/v2.18.0...v2.25.0
[2.18.0]: https://github.com/JackD99/OfficeSentry/compare/v2.15.0...v2.18.0
[2.15.0]: https://github.com/JackD99/OfficeSentry/compare/v2.14.0...v2.15.0
[2.14.0]: https://github.com/JackD99/OfficeSentry/compare/v2.13.0...v2.14.0
[2.13.0]: https://github.com/JackD99/OfficeSentry/compare/v2.12.0...v2.13.0
[2.12.0]: https://github.com/JackD99/OfficeSentry/compare/v2.11.0...v2.12.0
[2.11.0]: https://github.com/JackD99/OfficeSentry/compare/v2.10.0...v2.11.0
[2.10.0]: https://github.com/JackD99/OfficeSentry/compare/v2.8.0...v2.10.0
[2.8.0]: https://github.com/JackD99/OfficeSentry/compare/v2.7.0...v2.8.0
[2.7.0]: https://github.com/JackD99/OfficeSentry/compare/v2.6.5...v2.7.0
[2.6.5]: https://github.com/JackD99/OfficeSentry/compare/v2.6.4...v2.6.5
[2.6.4]: https://github.com/JackD99/OfficeSentry/compare/v2.6.3...v2.6.4
[2.6.3]: https://github.com/JackD99/OfficeSentry/compare/v2.6.2...v2.6.3
[2.6.2]: https://github.com/JackD99/OfficeSentry/compare/v2.6.1...v2.6.2
[2.6.1]: https://github.com/JackD99/OfficeSentry/compare/v2.6.0...v2.6.1
[2.6.0]: https://github.com/JackD99/OfficeSentry/compare/v2.5.0...v2.6.0
[2.5.0]: https://github.com/JackD99/OfficeSentry/compare/v2.4.1...v2.5.0
[2.4.1]: https://github.com/JackD99/OfficeSentry/compare/v2.4.0...v2.4.1
[2.4.0]: https://github.com/JackD99/OfficeSentry/compare/v2.3.1...v2.4.0
[2.3.1]: https://github.com/JackD99/OfficeSentry/compare/v2.3.0...v2.3.1
[2.3.0]: https://github.com/JackD99/OfficeSentry/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/JackD99/OfficeSentry/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/JackD99/OfficeSentry/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/JackD99/OfficeSentry/releases/tag/v2.0.0
