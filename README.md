# Office Sentry

**A free, open-source Microsoft 365 reporting tool for MSPs: branded security and licensing reports for every client,
without gathering anything by hand.** Office Sentry reads each client's Microsoft 365 every night, keeps the history, and turns it into the reports an MSP
actually sends: a monthly review, evidence for Cyber Essentials and insurance forms, 79 detail reports, a library of
over a thousand specific ones, a page for every person, device, mailbox, group and site, a view across all clients, and what changed since last month. It never changes
anything in a client's tenant.

- **Free and open source** (AGPL-3.0), every feature included: no editions, no per-client pricing, no telemetry.
- **Self-hosted** on a small server of your own: Linux with Docker (2 CPUs and 4 GB of memory), or Windows. Your
  clients' data stays with you.
- **One read-only app per client**, approved by the client's admin from a link you send, or by your technician
  through GDAP, picking clients from your Partner Center customer list. No agents, and Partner Center is optional.
- **Just your own company?** Say so in the setup guide, and the menu and Settings leave out what's only for several clients.

[![CI](https://github.com/JackD99/OfficeSentry/actions/workflows/v2.yml/badge.svg)](https://github.com/JackD99/OfficeSentry/actions/workflows/v2.yml)
[![Release](https://img.shields.io/github/v/release/JackD99/OfficeSentry?label=release&color=2b4a6b)](https://github.com/JackD99/OfficeSentry/releases/latest)
[![Image](https://img.shields.io/badge/image-ghcr.io%2Fjackd99%2Fofficesentry-2b4a6b)](https://github.com/JackD99/OfficeSentry/pkgs/container/officesentry)
[![Licence](https://img.shields.io/badge/licence-AGPL--3.0-2b4a6b)](LICENSE)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/18997/badge)](https://www.bestpractices.dev/projects/18997)
[![OpenSSF Baseline](https://www.bestpractices.dev/projects/18997/baseline)](https://www.bestpractices.dev/projects/18997)

[Website](https://officesentry.co.uk) · [Live demo](https://demo.officesentry.co.uk) (fictional clients, no sign-up) · [Example reports (PDF)](examples/) · [Quick start](#quick-start) ·
[How it compares](website/pages/compare/reporting-tools.md) · [What it reads](v2/docs/what-office-sentry-reads.md) · [Security model](#security-model) · [Getting help](SUPPORT.md) ·
[Technical reference](v2/README.md)

![A client's overview: key figures, what needs attention and what changed since last month](docs/screenshots/tenant-overview.png)

<sub>Every screenshot and example report here comes from fictional demo data: made-up companies, people and
`.example` domains.</sub>

## Why

Every month, someone at an MSP does the same chores for every client: exporting MFA status, checking who forwards mail
outside, counting licences nobody uses, filling in insurance questionnaires, and pasting it all into a report the client
will understand. Microsoft keeps the answers in a dozen admin centres, in its own words, with no history.

Office Sentry does the gathering every night and keeps the results. The report is ready when you need it, with your logo,
in plain English, with what changed and what to fix first. Review it and send it, or let it email itself.

### Instead of a paid tool?

For reporting, it does the job paid tools are bought for: monthly client reviews, evidence for Cyber Essentials,
ISO 27001, CIS and insurers, 79 detail reports and 85 checks across every client, with history. What it doesn't do,
plainly:

- **It reports; it doesn't manage.** It never creates users, changes settings or fixes findings, so it sits beside
  CIPP or your RMM rather than replacing them.
- **Nightly, not real time.** It collects every night, or when you ask, and alerts by email, Teams, Slack, a
  webhook or a ticket in Autotask, ConnectWise PSA or HaloPSA (other PSAs through the webhook).
  The exception: admin changes, sign-ins, risky users, Defender alerts and Microsoft's own outages are also read about every 15 minutes.
- **You run it.** There's no hosted version, and support is the docs and GitHub Discussions.

[How it compares](website/pages/compare/reporting-tools.md) with Microsoft's admin centres, PowerShell, CIPP and
AdminDroid, and [Office Sentry vs AdminDroid](website/pages/compare/admindroid.md) and
[Office Sentry and CIPP](website/pages/compare/cipp.md) side by side.

## What you get

### Client reports and PDFs

The **Monthly Security & Licensing Review** opens with what the client needs to decide: up to three points in plain words,
each with why it matters and what you're asking for. The page then has the key figures, what changed, what was fixed and the
detail: the Secure Score trend, each failing check with the accounts affected, licence waste in money, and the checks that
passed. Send it as a web page, a spreadsheet, a Detailed PDF, or a short Summary for the client's owner
([Summary PDF](examples/monthly-review-summary.pdf)).

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/review.png" alt="Monthly review in the browser"></td>
    <td width="25%"><img src="docs/screenshots/pdf-review.png" alt="Cover of the monthly review's Summary PDF"></td>
    <td width="25%"><img src="docs/screenshots/phone-review.png" alt="Monthly review on a phone"></td>
  </tr>
  <tr>
    <td>The review in the portal</td>
    <td>The Summary PDF, with your branding (<a href="examples/monthly-review-summary.pdf">open it</a>, or the <a href="examples/monthly-security-licensing-review.pdf">Detailed one</a>)</td>
    <td>On a phone</td>
  </tr>
</table>

![This month: findings found and fixed each month, what was done and what to do next](docs/screenshots/review-attention.png)

**Reviews** lists every client to review before the reports go out. Write your commentary, pick what to recommend, leave
out anything that client shouldn't get this month, and see the client's copy beside you as you work. Approve one client or
many, and each report is frozen as it is, then emailed or published to the client's portal.

Each review opens with what's new or worse since the client's last report, with the rest folded away, and *Next client*
takes you to the next one. The list says which clients have nothing new, so you can approve those together.

**Custom reports** let an account manager build a client report by dragging in blocks: a verdict, key figures, failing
checks, licences, a table from any report, your own text. Start from an executive summary, a full review, a licensing
review or a **Quarterly review** ([example PDF](examples/quarterly-review.pdf)).
Hide any figure by pointing at it, keep reports in folders, and go back to an earlier version when you need to.

**Client documentation** describes how a client's Microsoft 365 is set up today, one section per topic, from domains and
Conditional Access to devices and Teams. Send it monthly and the newest copy is always the current one.

![The custom report editor with the Quarterly review: blocks, the layout, and a preview on a real client](docs/screenshots/design-editor.png)

Dates, times, figures and currency read the way your clients write them, under *Settings → Branding*.

Every client report downloads as a *Summary* for the client's owner or a *Detailed* PDF for whoever does the work, in your
colours, with your letter, legal wording and company details when you want them
([Report covers and wording](v2/docs/report-covers.md)).

### SharePoint storage: why it's full and what to clean up

The storage report shows how full a client's SharePoint is, when it will be full at the current rate, and where the space
goes: current files, older versions, recycle bins and Preservation Hold libraries. Then it lists the largest sites, folders
and files, the large files nobody has touched for two years, and what to do about each. OneDrives that are nearly full get
the same treatment.

![SharePoint storage: 89% used, full in about 7 months, and where the space goes](docs/screenshots/sharepoint-storage.png)

<table>
  <tr>
    <td width="60%"><img src="docs/screenshots/sharepoint-storage-files.png" alt="Largest files, with versions and last change"></td>
    <td width="40%"><img src="docs/screenshots/pdf-sharepoint-storage.png" alt="SharePoint storage PDF"></td>
  </tr>
  <tr>
    <td>The largest files, with their version history and who changed them last</td>
    <td>The same report as a PDF for the client (<a href="examples/sharepoint-storage.pdf">open it</a>)</td>
  </tr>
</table>

### Who can reach each site and team

- **Site access:** who owns, administers and can reach each SharePoint site, which sites have no enabled owner or only one,
  and every guest with the sites they can reach.
- **Site permissions:** who is in each site's SharePoint groups, any guest in an owners group, and the lists and libraries
  with permissions of their own.
- **File and folder permissions:** who can open what, who shared it and when, links past or near their expiry, and people
  outside who can edit.
- **Teams channels, guests and apps:** private and shared channels with their members, guests, the apps added to each team,
  and teams nobody has used in 90 days.

![Site permissions: guests in owners groups, sites open to everyone, and who is in each site's SharePoint groups](docs/screenshots/site-permissions.png)

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/site-access.png" alt="Site access"></td>
    <td width="50%"><img src="docs/screenshots/file-permissions.png" alt="File and folder permissions"></td>
  </tr>
  <tr>
    <td>Site access: sites with no owner or one, guests, and sites open to everyone</td>
    <td>File and folder permissions: what was newly shared, links expiring, and who can open each item</td>
  </tr>
</table>

### Who deleted, shared or opened what

Office Sentry reads the Microsoft 365 **audit log** of each client that approves it, through the day and every night. **Files
and mailbox access** then shows who deleted, downloaded, moved or shared files, mail read, sent or deleted by an admin or a
delegate, and forwarding and inbox rules set up. It keeps two years by default, where Microsoft's own search keeps 180
days, and never what's in a file or an email ([How it's read](v2/docs/audit-log-addon.md)).

Every client is also checked for an audit log that's switched off.

What can't wait, such as mail being forwarded outside or a mass delete, is looked for every 30 minutes, and you
usually hear within about two hours in Teams, Slack, email or your PSA.

### Over a thousand specific answers

The **report library** is for the questions that don't need a whole report. Who can search everybody's mail? Which leavers
still have a licence? Which admins could a fake sign-in page still catch? Search it in your own words, browse 15
categories, or start from a job such as *Someone is leaving*, *Suspected break-in* or *A renewal is coming*. Every report
shows its number for one client or all of them, and says so when it can't tell. It's for your team, so what clients see
stays short. [How it works](v2/docs/report-library.md)

![The report library: a search box, 15 categories with their topics, and a list of jobs](docs/screenshots/report-library.png)

### Detail reports you can filter, save and export

There are 79 detail reports. Filter, sort and hide columns in any table, and the PDF, XLSX and CSV downloads contain exactly
the rows you see. Every headline figure opens the rows behind it. Save a view to use it on any client, or make it the team's
default.

Count any table by any of its columns, and add a column from another report: devices with their owner's department, say, or
people without MFA with their last sign-in.

| Area | Some of what's there |
|---|---|
| **Sign-in and accounts** | MFA coverage, passwords and sign-in methods, sign-in activity, legacy sign-ins, risk detections, guests, access reviews, hybrid identity |
| **Admins and policies** | admins and roles, PIM role activations, administrative units, Conditional Access with its change history and session controls, trusted organisations and locations, tenant settings, admin activity |
| **Email** | forwarding, inbox rules, mailbox permissions, size and auditing, mail flow by domain, quarantine and threats, Outlook and mail apps, SPF, DKIM, DMARC and MTA-STS |
| **Files, groups and Teams** | sharing, site access and permissions, storage, groups and Teams, empty, nested and expiring groups |
| **Devices** | Windows support dates, compliance, encryption and LAPS, installed apps, Intune admins, Autopilot and enrolment, Windows 365 Cloud PCs |
| **Licences and use** | cost and renewals, right-sizing, changes month by month, what each licence covers, Microsoft 365 usage, Copilot |
| **Apps and AI** | apps and consents, unused apps, AI agents |
| **AI tools** | which AI tools people have connected or installed, what each can reach, who approved it |
| **Alerts and awareness** | Microsoft Defender's incidents and alerts, service health, the message centre, Secure Score, phishing simulations and training |

New in 2.31:

- **One product instead of add-ons.** Nothing waits to be switched on. More is kept for every client from the first night, and you
  can switch it off for any of them. The audit log and Defender for Endpoint start once the client has approved them.
- **What's collected**, one page that shows how each client stands.
- **One sign-in sets up every Microsoft app**, and one link takes a client through everything they have to approve.
- **One client can differ** in many more ways: its alerts, tickets, laptop price, phone numbers and the answers on its forms.
- **Every PDF is new.** Each report comes as a Summary for the client's owner or a Detailed PDF for whoever does the work, with your
  own cover letter and legal wording.
- **One count of people without MFA** on every page, report and email.
- **A shorter menu**, Today, Planning, Clients, Reports and More, and tables, date boxes and reports that fit a tablet.

New in 2.30:

- **A new look on every page**: the answer first, one list on each page, and its counts are its filters. Pick how tall rows are.
- **Every client on one row**, with every figure in it, and each figure opens what it counts.
- **A client's Reports page says what every report found**, in a sentence, with the ones that need somebody a press away.
- **Custom reports show exactly what you want.** Hide any figure, mix figures from different reports, turn the page sideways, and go
  back to an earlier version.
- **A report library that's easier to search.** Reports that repeated each other are together, which leaves about 1,500.

New in 2.29:

- **More than 400 new reports in the library**, with ones about email, devices, files, Teams, phones, alerts and licences.
- **What changed overnight** in mailboxes, forwarding, inbox rules, sharing and mail protection, and who makes the changes.
- **More read, with nothing new to approve**: what Intune sends out, what kinds of file fill each site, how Defender rates each
  device, and what each email policy does.
- **Names behind the figures**, on for every client. You can switch them off for one, and delete what was kept. They cover the
  apps on each company computer, work apps on phones, what was behind each security alert, and who changed what in Intune, Windows
  365, Exchange and SharePoint.

New in 2.27:

- **The report library**: specific reports, each the answer to one question, found by search, by category or by the job
  you're doing.
- **Install with one command**, or from one form in Azure, down to the link that creates your admin account.
- **Who's in Exchange's own admin groups**, such as Discovery Management, without holding any role in Entra ID.
- **Sign-ins from unmanaged devices**, who can use each app and who owns the ones registered in the tenant.
- **Unused groups, team settings, mailbox limits and libraries without older versions**, and licence cost by department.

New in 2.26:

- **A setup guide for new installs.** It goes with you from the first sign-in to the first reports, and points at the button to
  press. One path for your own company, and two for an MSP: Microsoft partner access, or each client on its own.
- **Office Sentry for one company.** Say it's for your own company, and the menu and Settings leave out what's only for several
  clients. Change it back whenever you like: nothing is deleted.

New in 2.25:

- **Three places for what there is to do**: *Today*, *Coming up*, and *Plans and reviews*. Each page says how much is waiting,
  and a renewal and the finding about it are one job with one owner.
- **Old findings.** What's been open for over 90 days, together by problem across every client. Decide once for all of them.
- **Microsoft's changes** and **Renewals to prepare** turn a date into work you can hand on, with a note or a one-page PDF for the
  client.
- **Year plan.** What each client needs to spend, by quarter, with the prices you choose to show.
- **Checks of your own.** Filter any report down to the rows that shouldn't be there, and see which clients fail it after every
  collection.
- **Checks look at what happened**, not only at settings. A policy that blocks old sign-ins fails while somebody still gets past
  it.
- **A person's page opens with the answer**: can they sign in, what's wrong and what changed lately. Devices, mailboxes, groups
  and sites do the same.
- **Set a leaving date**, and hear about it if the account is still open the morning after.
- **What changed at each client, in a sentence**, and since when each problem has been there.
- **Email any report once**, as you see it, after looking at exactly what will be sent.
- **AI tools, backup products and Microsoft's own security baseline**, for each client and across all of them.
- **Is it Microsoft, or is it us?** One message when the same thing stops at most of your clients.
- **Quick with 150 clients.** Long pages open with their first rows, and *Every row* takes about a second.

New in 2.18:

- **My work.** Everything handed to you, at every client, on one page until it's done. Team leaders see the same list for each
  person, and can hand jobs on together when someone is off.
- **Our standard.** Choose the checks you promise at each service level, and see which clients are below them.
- **Distributors' bills.** Upload the bill, and see only where it differs from the licences each client really has.
- **Nearly every report opens with its answer**: what matters now and what changed, in a sentence or two. "Dylan still has a
  licence, access to other people's mailboxes and a device." Every number and name opens the rows it's about.
- **Graphs that say what moved a figure.** Select the small line beside a figure to see what joined the count and what left it,
  and why.
- **Follow one person, device, group or site** through the reports that name them, or compare two people, for "it works for them
  but not for me".
- **Findings by person, device or item.** Six findings on one account become one job, with one ticket.
- **One app, every client.** Type an app's name to see who has it and what it can reach, and get an alert when an app is given
  a new secret or powerful access.
- **"We expected this"** on Admin activity takes a change off the list to review, with why. Clients see that your company
  checked it, not who.
- **Microsoft's outages** where the team works, and new sign-ins through the day for clients with Entra ID P1.
- **A client's first report is a starting point**, with three things to do first and your plan for each. Clients are asked fewer
  questions too, and answer yes or no.

New in 2.15:

- **Security data through the day.** Risky users, Defender alerts and risky admin changes show and alert usually within half
  an hour, not the next morning.
- **Three reports open with their answer.** *Devices*, *MFA coverage* and *Secure Score trend* say what matters now and what
  changed in the last 30 days. Every number opens the rows it counts.
- **Last read and Refresh now** on every report: how old its data is, and a button to read it again.
- **A fuller Timeline** for each person: risk detections, dangerous links clicked, quarantined phishing, security alerts and
  phishing tests, oldest first.
- **A check for device code sign-in**, which attackers use to get past MFA, and a warning about the OneDrives Microsoft puts
  back to a smaller limit in January 2027.

New in 2.14:

- **A person's page** now has what the newer reports say about them: why they need a look, what a new starter still needs, a
  route to admin rights, and whether their computers are protected.
- **A page for each device**, from its name anywhere: who uses it, its encryption, updates, antivirus, known weaknesses and
  what changed.
- **Select any row to see what it's about.** A blocked email or a risky sign-in opens its own details, with a button to the
  person, instead of taking you to the person.
- **A new client's checklist** carries on after Microsoft's approval, with what's left in your own tools: its ticket company,
  documentation record and agreed seats. One page shows which clients were missed.
- **Six new checks**: antivirus on Windows computers, software with a known attack or past its support date, data loss
  policies left in test mode, and Azure servers without a backup or open to the internet.

New in 2.13:

- **New starters, fully set up** lists everyone who joined in the last 90 days, with what's still missing before they can
  work and before their account is safe.
- **Outside organisations** shows which other companies can still reach something here, company by company: guest accounts,
  files, teams, sites, mail and admin roles.
- **Routes to admin** shows who could give themselves admin rights, how, and how to close each route.
- **Conditional Access in practice** shows what each policy did over 30 days, and who a report-only policy would stop if you
  switched it on.
- **Domain names** shows when each client's names run out. It's off until you turn it on, as below.

New in 2.11, for the clients you switch [Azure](v2/docs/azure.md) on for. These three are built from Microsoft's
documentation and haven't been tried on a real Azure account yet:

- **Azure on a page** shows each subscription and what's in it, what's spent against its budget, and the services Microsoft is
  retiring that the client still uses.
- **Azure backup and updates** shows which servers have no backup, when each last backed up, and which updates are waiting.
- **Azure security and access** shows what's open to the internet, and who can change things there.

New in 2.10:

- **People to look at first** shows whose account would worry you most if it were stolen, and why.
- **Leavers, fully closed** lists everyone who has left, with what's still open on their account.
- **Laptop replacement plan** shows which laptops to replace now and over the next few years, why, and what to budget.
- **Laptop protection** shows whether Microsoft Defender Antivirus is on, up to date and scanning on every Windows computer.
- **Microsoft deadlines** shows which of Microsoft's dated changes affect this client, who and what is affected, and what to
  do before the day.
- **What email protection stopped** shows the phishing, malware and spam Microsoft caught over 90 days, and the email settings
  weaker than Microsoft recommends.
- **Data protection** shows whether anything stops sensitive data from leaving by email, files or Teams, who can use which
  sensitivity label, and how long things are kept.
- **Ready for Copilot** shows what people could suddenly find if Copilot were switched on: sites and files open to everyone,
  sites nobody looks after, and what keeps sensitive files out of its answers.
- **Software weaknesses** shows which updates would close the most known weaknesses on a client's devices, which ones already
  have a published attack, and which software is no longer supported. It needs Defender for Business or Defender for Endpoint
  Plan 2.
- **Teams phone numbers** lists every number a client has in Teams, the ones nobody uses, and the people paying for a Calling
  Plan without a number.
- **Teams phone calls** shows what calls cost each month, who made them, where they went and which numbers nobody rings. It
  keeps monthly totals only, and opens only for the roles you choose.

**Lost the server?** Install Office Sentry on a new one, choose *Restore from a backup instead* on its first page, and
everything but the clients' certificates comes back from your cloud storage. Backups can also go to **Azure Blob Storage**.

**Domain names** shows when each client's domain names run out, before their email and website stop, and which ones only look
renewed. It asks the public registries, so it's [off until you turn it on](v2/docs/domain-names.md).

The **Reports** page finds any report by name or by the question you have, such as "Who can access client data?" or
"What will the insurer ask for?". The [catalogue](v2/docs/checks.md#detail-reports) lists every one with the data it reads, and the
[technical reference](v2/README.md#reports) describes them by group.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/mfa.png" alt="MFA coverage"><br>MFA coverage: who has set up MFA, who is required to, and where the two don't match</td>
    <td width="50%"><img src="docs/screenshots/mail-forwarding.png" alt="Mail forwarding"><br>Mail forwarding: every forward outside, by admin setting or inbox rule</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/mailbox-permissions.png" alt="Mailbox permissions"><br>Mailbox permissions, with leavers and outside accounts flagged</td>
    <td><img src="docs/screenshots/licence-rightsizing.png" alt="Licence right-sizing"><br>Licence right-sizing: who could move to a cheaper licence, and the saving</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/sign-ins.png" alt="Sign-in activity"><br>Sign-in activity: password guessing, unusual countries, sign-ins without MFA</td>
    <td><img src="docs/screenshots/subscriptions.png" alt="Licences and subscriptions"><br>Licences and subscriptions: cost, renewals, trials and assignment errors</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/conditional-access.png" alt="Conditional Access coverage"><br>Conditional Access in plain words, and who each policy really covers</td>
    <td><img src="docs/screenshots/devices.png" alt="Devices"><br>Devices: Windows support dates, compliance, encryption, check-ins</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/licence-changes.png" alt="Licence changes"><br>Licence changes: who was given or lost a licence, and licences bought and assigned month by month</td>
    <td><img src="docs/screenshots/mail-flow.png" alt="Mail flow by domain"><br>Mail flow by domain: mail received and sent, quarantined and failed mail, top spam and phishing recipients</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/teams.png" alt="Teams channels, guests and apps"><br>Teams: private and shared channels, the guests in them and the apps added</td>
    <td><img src="docs/screenshots/admin-units.png" alt="Administrative units"><br>Administrative units: membership and who administers each unit</td>
  </tr>
</table>

![The Reports page: every report in short groups, with a search](docs/screenshots/reports-library.png)

### A page for every person, mailbox, group and site

Everything about one account on one page: sign-in, MFA, admin roles, licences, forwarding, devices and sharing, with what
needs attention first and how it has changed over time. It's made for offboarding checks and "was this account compromised?"
questions. Mailboxes, groups and teams, and SharePoint sites each get a page of their own too.

Follow one person, device, group or site through the reports: their page says which reports name them and which were checked
and don't, and each opens showing only them, with a link to the next. An app you're worried about shows which of your other
clients have it too.

Select a row to see since when it's been like this, what else happened to that person in the 3 days before
and after, and whose network a sign-in came from. If someone switched off a Conditional Access policy, it says for how long, and
who signed in without MFA meanwhile. Each policy has a strip of its last 12 months, and evidence packs show an assessor that
the policies requiring MFA were on all year, not only on the day they looked.

On a person's page and a device's, the first screen answers the call: can they sign in, what's wrong, what they use and what
changed lately. Each problem is listed once, and the rest is folded to a line that says what's inside.

A mailbox's, a group's and a site's page do the same: how full the mailbox is, whether anyone active owns the group, and
who outside can open something on the site.

![An account page: needs attention, MFA, admin roles, licences and devices](docs/screenshots/person.png)

<table>
  <tr>
    <td width="33%"><img src="docs/screenshots/mailbox-page.png" alt="A shared mailbox's page"></td>
    <td width="33%"><img src="docs/screenshots/group-page.png" alt="A team's page"></td>
    <td width="33%"><img src="docs/screenshots/site-page.png" alt="A SharePoint site's page"></td>
  </tr>
  <tr>
    <td>A shared mailbox: size, rules, who can open it</td>
    <td>A team: owners, members and what membership gives</td>
    <td>A site: storage, sharing, the team behind it and its findings</td>
  </tr>
</table>

### Acting on a finding

Open a finding and a sheet appears beside the table with the evidence, its history, where else the same check fails, and the
fix as numbered steps. From there you can copy a ready-made ticket, open an email to the client's contact in your own mail
app, accept the risk, or hand it to a colleague with a note. Notes and hand-offs stay inside your team, and nothing is ever
written to the client's tenant.

Everything handed to you, at every client, stays on *My work* until it's done, and team leaders see the same list by person.

Told that someone leaves on Friday? Set the date on their page. It goes on *Coming up* with what they'll leave behind, and the morning after, Office Sentry tells whoever looks after it if the account can still sign in.
A renewal and the finding about it are one job. Hand it on anywhere, and every page names the same person.

Findings nobody has touched for three months? *Old findings* puts them together by problem, across all your clients. Decide once: plan a project, hand them to someone with a date, accept the risk, or say it isn't part of your service. That last one stays an open problem everywhere, and never counts as fixed.

Group the findings by person, device or item, and an account with six findings becomes one job with one ticket. Where one
piece of work closes several, it says so: "A security key on this account answers 3 of the 6." For a setting left open, such
as SMTP AUTH, the sheet says who used it in the last 30 days, so you know who to ask before you turn it off.
**Open in Microsoft** takes your team from a finding, a person, a device, a group or a Conditional Access policy to the same
thing in Microsoft's admin centres, in the right client. It's only a link: you sign in to Microsoft with your own access.

![A finding's sheet beside the Findings table: evidence, history, where else it fails, the fix and the ticket text](docs/screenshots/finding-sheet.png)

### Across all clients, and what changed

- **Clients** puts every client side by side, worst first. Pick any report to compare it across all of them.
- **What changed** lists new and fixed findings, and changes to admins, accounts, Conditional Access, forwarding, apps,
  devices and groups since last month.
  Each client has a sentence that says what matters first, such as "Sam became a Global Administrator", and each part of
  it opens those changes. On a client's own page, one set of dates covers what changed, the days it happened on and the
  sign-in and admin logs, and everything that changed about one person, device or setting is together,
  or you can read it by day.
- **Every report for all clients** says which few clients have most of what's to review, and has a **Since** column: how
  many more or fewer each client has than 30 days ago.
- **Over time** shows one measure for every client, month by month over the last year, with the ones that slipped first.
- **Our work this quarter** shows what your team got done: findings fixed, risks accepted, Secure Scores raised and unused
  licences cut. Download it as a branded PDF, with names left out if it's for a prospect.
- **Checks look at what happened, not only at settings.** If a policy blocks old sign-ins and somebody still signed in that way, the check fails and says who.
- **Our standard** shows each client against the checks you promise at its service level: met, missing, slipped or agreed.
- **Our own checks** turn a rule of yours into a check. Filter a report down to the rows that shouldn't be there, name it, and see which clients fail it after every collection. It never passes on missing data, and never changes a grade.
- **Microsoft's baseline** shows which clients meet the security settings Microsoft recommends, setting by setting. A setting that couldn't be read never counts as met.
- **One app, every client** takes an app's name or Microsoft app ID and lists every client that has it: what it can reach, when it last signed in, and any secrets or certificates added to it.
- **Microsoft's changes** plans the work for what Microsoft is switching off: each change by date, the clients it affects, how many people or devices, who has it, and a note to copy for each client.
- **Backup products** shows which backup product each client has connected to Microsoft 365, when it last signed in, and the clients with none. It can't tell you whether a backup worked.
- **Copilot Business extra charges** lists every client with the licence and the most Microsoft's new pay-as-you-go charges could add in a month at its standard limit.
- **Office board** puts every client on one dark screen for the office TV.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/all-tenants.png" alt="The Clients page showing MFA coverage for every client"></td>
    <td width="50%"><img src="docs/screenshots/what-changed.png" alt="What changed across all clients"></td>
  </tr>
  <tr>
    <td>Clients, with MFA coverage picked: one report for every client (the monthly review's figures as a <a href="examples/all-clients-monthly-review.pdf">PDF</a>)</td>
    <td>What changed in the last 30 days, most important first (<a href="examples/what-changed-all-clients.pdf">PDF</a>)</td>
  </tr>
</table>

### Emailed reports and alerts

- **Reports by email,** weekly, monthly or quarterly, at a time in the client's timezone. The client's people get the email
  and your team a hidden copy. Failed sends are retried and every send is logged.
- **Alerts** by email, Teams, Slack or webhook when a scan finds something new and critical.
- **Risky changes** in a client's tenant, noticed at each collection: a new Global Administrator, a Conditional Access policy
  turned off, a sign-in method removed from an admin. From the audit log you also hear about forwarding rules, mass
  deletions and admins opening other people's mailboxes.
- **Apps that gain access:** a new secret or certificate on an app, or an app given an admin role or powerful access across the organisation.
- **A morning email** for your team every weekday with what happened across your clients, worst first.
- **Only when there's something new:** email a filtered list, such as guests or files shared outside, only when something is added to it.
- **Tickets in Autotask PSA** for the alerts you choose, one per problem, with a note added when it clears
  ([Connecting Autotask](v2/docs/autotask.md)).
- **Tickets in ConnectWise PSA and HaloPSA** too, not yet tried on a real account
  ([ConnectWise PSA](v2/docs/connectwise.md), [HaloPSA](v2/docs/halopsa.md)).
- **Each client's Microsoft 365 documentation in Hudu or IT Glue**, kept up to date: domains, licences, mail routing and, if
  you choose, admins and sign-in protection. New, and not yet tried on a real account
  ([Connecting them](v2/docs/hudu-and-it-glue.md)).

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/emailed-reports.png" alt="A client's emailed reports"></td>
    <td width="50%"><img src="docs/screenshots/email-schedule-form.png" alt="Scheduling an email"></td>
  </tr>
  <tr>
    <td>Schedules, alerts, contacts and the delivery history</td>
    <td>Choosing what to send and when</td>
  </tr>
</table>

### Evidence and certifications

Pick the scheme a client is going for, and Office Sentry judges each control from the data: *Pass*, *Fail*, *Partly*, or
*Your evidence* where Microsoft 365 can't show it, such as firewalls. Each comes with the figures, the fix and a text to
paste. A control is never a Pass while something it rests on couldn't be checked.

| For | Packs |
|---|---|
| UK certification | **Cyber Essentials** and **Cyber Essentials Plus** (with answers for the IASME portal), **IASME Cyber Assurance** |
| Insurance and suppliers | **Cyber insurance proposal**, **supplier security questionnaire** |
| Data protection | **UK GDPR**, **HIPAA Security Rule** for US healthcare clients and their business associates |
| Frameworks | **ISO/IEC 27001 Annex A**, **CIS Microsoft 365 benchmark**, **NIST CSF 2.0**, **SOC 2**, Australia's **Essential Eight** |
| Microsoft | **Microsoft's security baseline**: the settings Microsoft recommends for every plan (Baseline Security Mode), who each one would affect, and the ones Office Sentry can't read |

An answer you write once fills every pack that asks for it. Download a pack as PDF, Word, text, XLSX or CSV.

Answers about your own service, such as backups, need writing only once: choose the clients each is true for, and their
forms open with it in place, with who wrote it and when ([Standard answers](v2/docs/standard-answers.md)).

![The Evidence page: each pack's verdict, grouped by UK certification, insurance and supplier questionnaires, data protection and frameworks](docs/screenshots/evidence.png)

<table>
  <tr>
    <td width="60%"><img src="docs/screenshots/cyber-essentials.png" alt="Cyber Essentials evidence"></td>
    <td width="40%"><img src="docs/screenshots/pdf-evidence.png" alt="Cyber Essentials evidence PDF"></td>
  </tr>
  <tr>
    <td>Cyber Essentials: what to fix, each control's verdict and the text to paste</td>
    <td>The pack as a PDF (<a href="examples/cyber-essentials-evidence.pdf">open it</a>; the <a href="examples/insurance-evidence-pack.pdf">insurance pack</a>)</td>
  </tr>
</table>

### Recommended projects

**Projects** turns findings into work an account manager can sell. No Conditional Access becomes an *Identity and Conditional
Access* project; unencrypted laptops become a *Device management* one. Each has what was found, how big the job is, a rough
estimate and where it stands, agreed work first, and a branded proposal PDF to send. It drops off the list once its findings are fixed.

**Seats to bill** counts the people and computers at each client for MSPs that charge for them, beside the number agreed. It
names everyone counted and everyone left out, with the reason, keeps each month as you billed it, and says when a number isn't
known instead of showing a lower one. Only your team sees it.

**Distributors' bills** compares the bill your distributor sends with the licences each client really has. Upload the CSV and
see only the differences: licences you pay for that nobody has, ones that were never billed, and prices that aren't what you
entered. It asks once what a name on the bill means and never guesses. Only the people you choose see it.

**Renewals to prepare** gives each licence renewal in the next 90 days a page of its own: what's renewing, how many aren't
used, who could move to a cheaper licence, how many to renew and what that costs at your prices. Change the number, say why,
and download one page without prices for the client to approve.

**Year plan** answers what a client will need to spend next year. Laptops to replace, licences that renew, Microsoft's
deadlines, recommended projects and your own lines are on one page, by quarter. Move them, price them, mark what's agreed, and
download one page for the client with only the lines and prices you choose.

**Check a prospect** does the groundwork for a company that isn't a client yet. Type its domain, and Office Sentry reads only
what anyone on the internet can see, such as its mail records and how its people sign in. You get what to raise in the
meeting, what's already good, and a PDF to leave behind.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/projects.png" alt="Recommended projects for every client"></td>
    <td width="50%"><img src="docs/screenshots/tenant-projects.png" alt="One client's recommended projects"></td>
  </tr>
  <tr>
    <td>Every client's recommended projects, worst first</td>
    <td>One client's projects with the findings behind them (<a href="examples/recommended-projects.pdf">proposal PDF</a>)</td>
  </tr>
</table>

### A grade for every client

Every client gets a **grade from A to E**, worked out the same way for everyone. The rules are published, so you can say
exactly why a client is a C and what would make them a B ([Client grades](v2/docs/client-grades.md)).

The grade's page also shows the last twelve month-ends and how the client compares with others of about the same size that you
look after. You can show clients that comparison too. It's off until you choose it, and it never names or counts another
client. Nothing about a client leaves your install.

Beside the letter it says how many problems were fixed, which parts got better and what stands between the client and the
next letter, so a client that's still a D can see what was done for it.

### Links for auditors

Give an auditor or insurer one client's evidence pack without an account. The link opens a copy with your branding, lasts 30
days at most, and you can revoke it at any time and see when it was opened. It's off until an administrator turns it on
([Auditor links](v2/docs/auditor-links.md)).

### A view for clients

Clients can sign in too, with their own work Microsoft account and their own organisation's MFA. They see only their own
organisation, and only the pages, reports and evidence you choose. They can mark a recommendation done or ask you about it,
and nothing they do changes Microsoft 365 ([Client portal](v2/docs/client-portal.md),
[Client sign-in](v2/docs/client-sign-in.md)).

They're only asked what Office Sentry can't tell. When all you need is a go-ahead, they answer yes or no.

![What a client sees when they sign in](docs/screenshots/client-view.png)

### Your team, each with the access they need

People see only the clients they're given, and their role decides what they can do there. Seven roles are built in:
Administrator, Team leader, Second line, First line, Account manager, Auditor and Client viewer. Change them, add your own, or
adjust one person's access, everywhere or on one client.

Staff can sign in with their Microsoft work account, under your own Conditional Access and MFA
([Staff sign-in](v2/docs/staff-sign-in.md)).

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/roles.png" alt="Roles"></td>
    <td width="50%"><img src="docs/screenshots/staff-sign-in.png" alt="Staff sign-in"></td>
  </tr>
  <tr>
    <td>Roles: what each kind of person can see and do</td>
    <td>Staff sign-in: one button sets up sign-in with Microsoft</td>
  </tr>
</table>

### Use the data in your own tools

Both of these are read-only, show each person only what they can already see, and are off until an administrator turns them on.

- **A [read-only API](v2/docs/api.md)** gives your scripts and reporting tools the same clients, findings, reports and evidence
  as the portal, as JSON.
- **An [AI assistant connection](v2/docs/mcp.md)** lets staff ask an assistant such as Claude or Microsoft Copilot about their
  clients. You choose which clients it may read.

### Managing clients

Adding a client shows a checklist that ticks itself off, from their approval to the first collection. After that, **Client
settings** shows every client's connection, worst first, and says in plain words what's wrong and where to click to fix it.

When a release asks for new permissions, **Update the app** adds them with one sign-in, and the Onboarding tracker lists the
clients still to approve them, with the email and link to send. Clients can be paused or archived, and **Offboard** walks you
through a final export before deleting everything stored for them.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/client-tenants.png" alt="Client settings: connection health for every client"></td>
    <td width="50%"><img src="docs/screenshots/manage-tenant.png" alt="A client's Manage page"></td>
  </tr>
  <tr>
    <td>Connection health for every client</td>
    <td>One client's connection, permissions and settings</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/onboarding.png" alt="The onboarding checklist for a new client"></td>
    <td><img src="docs/screenshots/dark-sharepoint-storage.png" alt="Dark mode"></td>
  </tr>
  <tr>
    <td>The checklist for a client being added</td>
    <td>Dark mode follows your system setting
    unless you choose Light or Dark on your My account page, where staff also pick a colour
    </td>
  </tr>
</table>

## Example reports

[`examples/`](examples/) has real exports from the demo data: the monthly review (PDF and XLSX) and its summary PDF,
a quarterly review, Cyber Essentials evidence, the insurance evidence pack, SharePoint storage, MFA coverage, mailbox
permissions, mail forwarding, licence right-sizing, sign-in activity, sign-in methods, subscriptions, Conditional
Access, an account page, What changed, the Clients page and a recommended projects proposal. All of it is fictional.

## Security model

Office Sentry holds read access to many clients, so it is built to do as little as possible with it.

- **Read-only by construction.** One multi-tenant Entra app asks only for read permissions (`*.Read*`, plus
  `Exchange.ManageAsApp` for Exchange and for Microsoft Purview). The Graph client has no write methods, and the Exchange
  and Purview clients refuse any cmdlet that isn't on a fixed allow-list of `Get-` cmdlets. It never creates or changes anything in a client's tenant.
- **The audit log is read by a second app with one permission** (`ActivityFeed.Read`), which each client approves. It keeps file, sharing and mailbox events, never what's in a file or an email.
- **The Defender app is another**, with four read permissions, approved only by the clients that have Defender for Endpoint.
- **Certificate sign-in, no credential files.** The app signs in with a certificate whose private key is encrypted
  in the database. Secrets and private keys are never downloadable; only the public `.cer` is, by admins.
- **Tenant isolation and roles.** Deny by default: people see only the clients they're granted, every client
  page goes through one access check, and anything else returns 404. What they may do there is a role made of
  capabilities ([Your team](#your-team-each-with-the-access-they-need)), narrowed or widened per person and per
  client by an admin. Clients see only their own reports.
- **The one thing it sends is your own email:** reports and alerts, through your mail server or a separate app in
  your own tenant that can only send mail (`Mail.Send`).
- **The portal itself:** staff can sign in with their own Microsoft account (Entra ID, under your Conditional
  Access and MFA; roles assigned in Entra), or with two-step sign-in, which is required for everyone on new
  installs, client accounts included; wrong passwords
  slow down the address they come from rather than locking the account, so nobody can lock a colleague out;
  server-side sessions, CSRF protection, a strict Content Security Policy with no external assets, and encrypted
  secrets with key rotation.

Details are in [SECURITY.md](SECURITY.md) and [Securing the portal](v2/docs/securing-the-portal.md).

## What it reads

[What Office Sentry reads](v2/docs/what-office-sentry-reads.md) is written for a client's owner or IT contact who
has been asked to approve access: every permission, what Office Sentry never opens (email, files and chats) and where
Microsoft's permissions would allow it, where the data is kept and how to remove access. Send it with the consent link.

## Quick start

You need a Linux server with [Docker](https://docs.docker.com/engine/install/), at least 2 CPUs and 4 GB of memory, and
a domain name such as `sentry.yourmsp.com`. No server or domain yet?
[Try it on your own computer](v2/DEPLOY.md#try-it-on-your-own-computer). Using Portainer, a NAS, Kubernetes, Azure, AWS
or another cloud? Start from [its own guide](v2/docs/deploy/README.md) instead.

### 1. Start Office Sentry

**The quick way**, on a new Ubuntu 24.04 server or one that already has Docker. It asks three questions, starts Office
Sentry with HTTPS and prints the link for step 2:

```bash
curl -fsSLo install.sh https://github.com/JackD99/OfficeSentry/releases/latest/download/install.sh
sudo bash install.sh
```

On Azure, [a form in the Azure portal](v2/docs/deploy/azure.md) makes the server too.

**By hand:**

Point the domain at the server and open ports 80 and 443, so it can get its HTTPS certificate. Then download
`docker-compose.yml`, `Caddyfile` and `env.example` from the newest
[release](https://github.com/JackD99/OfficeSentry/releases) into a folder on the server, and in that folder run:

```bash
cp env.example .env
nano .env
```

Change the two settings at the top, `OFFICESENTRY_DOMAIN` (such as `sentry.yourmsp.com`) and `OFFICESENTRY_TIMEZONE`
(such as `Europe/London`). Then start it:

```bash
docker compose up -d
```

**You should see** `web` *Healthy* and `worker` *Started*. If it says `web` is *unhealthy* instead, run
`docker compose logs --tail 5 web`: it names the setting to fix. Then run `docker compose up -d` again.

Already have a reverse proxy? Change `COMPOSE_PROFILES=https` to `COMPOSE_PROFILES=` in `.env`, and point your proxy at
`http://127.0.0.1:8000`.

### 2. Create your admin account

```bash
docker compose exec web python -m officesentry setup-link
```

This prints a link and checks that it will open. If it won't, it says what's missing: fix that and run it again. Open
the link, choose a password, then scan the QR code with an authenticator app and save the recovery codes.

**You should see** your home page, with **Get started** on it. If you closed the page before scanning the QR code, open
the portal and sign in with your new password: it carries on from there.

**The setup guide opens by itself** and takes you through steps 3 and 4. It first asks whether Office Sentry is for your
own company or for clients you look after, and, for clients, whether you reach them through Microsoft partner access
(GDAP). Press **Finish later** to put it away: **Get started** on your home page has the same steps, and **Walk me
through it** opens the guide again.

### 3. Connect it to Microsoft 365

Under **Get started**, press **Set up the app connection**, then **Sign in to Microsoft**. Enter the
code it shows on Microsoft's page, and sign in as an admin of **your own** tenant who can create app registrations.
Office Sentry creates its read-only app for you. You only do this once, for all your clients.

**You should see** **App created**, with the app marked **Ready**. If the code runs out first, press **Sign in to
Microsoft** again for a new one: nothing has been created yet, so trying again is safe.

### 4. Add your first client

Start with your own tenant: you can approve it yourself. Type its name and domain on the same page, then follow the
checklist. A Global Administrator approves the app and gives it one read-only role, and the first collection runs,
usually in a few minutes. [Adding a client](v2/docs/onboarding-a-client.md) goes through each step.

**You should see** the count on the client's page reach the end, and the checklist go away once every step is done. Then
press **Monthly review** for your first report. If some data couldn't be collected, the checklist says how much and
whether it's waiting for that role. The rest of the reports work in the meantime.

### 5. Save your keys

Do this before you rely on it. Two files unlock the passwords and certificates Office Sentry stores, and **a backup is no
use on a new server without them**. Print each one and save it in your password manager, away from the server and its
backups:

```bash
docker compose exec web cat /keys/secrets.json
docker compose exec worker cat /tenant-keys/tenant-keys.json
```

**You should see** one block of text from each, which starts with `{` and ends with `}`. Save all of it. If a command says
the service isn't running, run `docker compose up -d` and try again: printing the keys changes nothing.

Next, set up [a copy of your backups somewhere else](v2/docs/backups.md#keep-a-copy-somewhere-else). The nightly ones stay
on the same server.

**Settings → System status → Ready for real clients** then lists what else keeps your clients' data safe, and ticks what it can
see for itself.

**Stuck?** [Troubleshooting](v2/docs/troubleshooting.md) covers the usual causes, and
[Getting help](v2/docs/getting-help.md) says where to ask. The [install guide](v2/DEPLOY.md) covers everything else,
including [updating](v2/docs/updating.md) and [checking a release's signature](SECURITY.md#checking-a-release).

## Documentation

The same guides are on [officesentry.co.uk](https://officesentry.co.uk/docs/), with a menu.

**Install it**

- [Running it on your own server](v2/DEPLOY.md): a Linux server with Docker
- [Deploy guides](v2/docs/deploy/README.md): Portainer and other container managers, Unraid, Synology and TrueNAS,
  Kubernetes, Azure, AWS, other clouds and Cloudflare
- [Keep it off the internet](v2/docs/deploy/private.md): let only your team open it, and what stops working

**Add your clients**

- [Adding a client](v2/docs/onboarding-a-client.md): from a client's name to their first report
- [Adding many clients](v2/docs/onboarding-many-clients.md): a spreadsheet or Partner Center, and following approvals
- [Connection health and data collection](v2/docs/client-connection.md): every warning and error, and its fix
- [Pausing, archiving and offboarding](v2/docs/offboarding-a-client.md)
- [What Office Sentry reads](v2/docs/what-office-sentry-reads.md): for clients approving access

**Run your server**

- [Updating](v2/docs/updating.md), with the Update button or by hand
- [Backups](v2/docs/backups.md) and [Restoring a backup](v2/docs/restoring.md)
- [Keys](v2/docs/keys.md): where they are, and why to save a copy
- [Server size](v2/docs/server-size.md): how much disk, memory and time
- [Securing the portal](v2/docs/securing-the-portal.md): what's already done, what you have to do, reverse proxies
- [If someone gets in](v2/docs/if-someone-gets-in.md): security alerts, lockdown, and what to do about a compromised account, client or server

**Set up more**

- [Staff sign-in with Microsoft](v2/docs/staff-sign-in.md): let your team sign in with their work account
- [Client sign-in with Microsoft](v2/docs/client-sign-in.md): let your clients' people sign in with theirs
- [Renewals to prepare](v2/docs/renewals.md): how many licences to renew, what that costs, and a page for the client to approve
- [Year plan](v2/docs/year-plan.md): what each client needs to spend, by quarter, and a page for their yearly review
- [Client portal](v2/docs/client-portal.md): what clients see when they sign in
- [Distributors' bills](v2/docs/distributor-bills.md): compare what you're billed with what each client has
- [Report PDFs, covers and wording](v2/docs/report-covers.md): Summary and Detailed PDFs, the letter and legal wording
- [Defaults and overrides](v2/docs/client-overrides.md): settings for one client
- [How often clients are read](v2/docs/how-often-clients-are-read.md): what's read through the day, and how to change it
- [Our own standard](v2/docs/our-standard.md): the checks you promise at each service level, and who is below them
- [Our own checks](v2/docs/own-checks.md): turn a filtered report into a check of your own
- [Audit log](v2/docs/audit-log-addon.md): who deleted, shared or opened what
- [Autotask PSA](v2/docs/autotask.md): tickets in your Autotask for the alerts you choose
- [ConnectWise PSA](v2/docs/connectwise.md) and [HaloPSA](v2/docs/halopsa.md): the same in those
- [Hudu and IT Glue](v2/docs/hudu-and-it-glue.md): a record of each client's Microsoft 365 in your documentation tool
- [Standard answers](v2/docs/standard-answers.md): write what forms ask about your own service once
- [Auditor links](v2/docs/auditor-links.md), the [read-only API](v2/docs/api.md) and
  [AI assistants](v2/docs/mcp.md)

**Look something up**

- [Troubleshooting](v2/docs/troubleshooting.md): the common setup and collection errors and their fixes
- [Getting help](v2/docs/getting-help.md): where to look first, and the support package
- [Known problems](v2/docs/known-problems.md): what's known to be wrong in each version
- [Client grades](v2/docs/client-grades.md): how a client's A to E grade is worked out
- [Check catalogue](v2/docs/checks.md): every check, data source, detail report and permission
- [Technical reference](v2/README.md): every report by group, sign-in security and settings
- [How it compares](website/pages/compare/reporting-tools.md): Office Sentry next to Microsoft's admin centres,
  PowerShell, CIPP and AdminDroid
- [Roadmap](ROADMAP.md) and [Changelog](CHANGELOG.md)

## Development

All code is in [`v2/`](v2/): Flask, SQLite and WeasyPrint, with one background worker and no Redis or Celery.

```bash
cd v2
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
ruff format . && ruff check . && pytest
OFFICESENTRY_INSECURE_COOKIES=1 python -m officesentry web   # http://127.0.0.1:8000
```

`python scripts/demo_data.py --data-dir /tmp/officesentry-demo` builds demo clients to click around in.
The screenshots and example reports here are made by `python scripts/screenshots.py` from the same demo data;
re-run it when the UI or reports change. [DEVELOPING.md](DEVELOPING.md) is a short tour of the code and tests, and
[CONTRIBUTING.md](CONTRIBUTING.md) has the conventions.

## Getting help and contributing

[SUPPORT.md](SUPPORT.md) says where to go for what: [Troubleshooting](v2/docs/troubleshooting.md) for setup
errors, [Discussions](https://github.com/JackD99/OfficeSentry/discussions) for questions, and the
[issue forms](https://github.com/JackD99/OfficeSentry/issues/new/choose) for bugs (attach the support package
from the portal's Settings) and for report, check and feature requests. Issues are public: never paste a
client's data.

Pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) has the conventions and how every change is
checked, and [DEVELOPING.md](DEVELOPING.md) is the tour of the code. Everyone taking part agrees to the
[code of conduct](CODE_OF_CONDUCT.md).

## Security issues

Please report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md). Don't open a public issue.

## Licence

Office Sentry is free software under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only).
You can use, change and share it; if you run a modified version for others over a network, you must offer them
its source code under the same licence.

Part of the [Public Suffix List](https://publicsuffix.org) comes with it, in `v2/officesentry/public_suffixes.txt`, under its
own licence, the [Mozilla Public License 2.0](https://mozilla.org/MPL/2.0/).
