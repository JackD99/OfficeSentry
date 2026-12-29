# Office Sentry vs AdminDroid

AdminDroid and Office Sentry both report on Microsoft 365 and both run on your own server, so your clients'
data stays with you. They're built for different jobs. AdminDroid is a broad reporting, auditing and
management tool for one organisation's Microsoft 365, with MSP support added on. Office Sentry is a
read-only reporting tool built for MSPs from the start: every client side by side, history kept every night,
and reports written for clients.

Checked on 29 December 2026 from AdminDroid's own site, linked under the table. If something here is out of
date, [tell us](https://github.com/JackD99/OfficeSentry/issues/new/choose) and we'll correct it.

## Side by side

| | AdminDroid | Office Sentry |
|---|---|---|
| **Cost** | Free edition (over 140 Microsoft 365 reports and more than 10 dashboards); paid editions priced by licensed users, with managing several tenants as an add-on; "up to 50% off" for MSPs; a 15-day trial | Free, every feature |
| **Licence** | Commercial | Open source (AGPL-3.0) |
| **Runs on** | A Windows server, with PostgreSQL | Two Docker containers on a Linux server, with SQLite, or Windows without Docker |
| **Reports** | Over 3,600 in all, some of them in paid add-ons, plus dashboards | 88 reports with filters, saved views and exports, over a thousand detailed ones behind them, 85 checks, and evidence for Cyber Essentials, ISO 27001, CIS, insurers and others |
| **Audit trail** | The unified audit log: file, sharing, mailbox and Teams activity, kept for as long as you choose (its release notes give a limit of 10 years), with alerts on events | Entra sign-ins and admin changes kept beyond Microsoft's 30 days; file, sharing and mailbox activity from the audit log of clients who approve it, kept 2 years by default, with alerts on forwarding, mass deletes and mailbox exports |
| **Changes tenants** | Yes: management actions, bulk changes and workflows | Never: it only reads |
| **Several clients** | Switch between tenants, run one report across a group of them, see where their policies have drifted apart, connect through GDAP. A central portal for MSPs is listed as upcoming | Every report across every client, worst first, and what changed this month across all of them |
| **Month-over-month** | Not stated on the pages we checked, beyond audit records over time | Every report compared with last month, and findings with when they were first seen and fixed |
| **Reports for clients** | Reports with your branding, exported (PDF, Excel, CSV, HTML) or emailed on a schedule. Its page for MSPs also offers it as a client portal under your brand | A branded monthly review you approve before it goes, Cyber Essentials, CE Plus, ISO 27001 and insurance evidence, quarterly reviews and project proposals, emailed on a schedule, and a sign-in for the client's own people |

Sources: [AdminDroid for MSPs](https://admindroid.com/microsoft-365-management-tool-for-msp),
[licensing FAQ (PDF)](https://admindroid.com/resources/pdf/product/microsoft365-management/licensing-faq.pdf),
[general FAQ (PDF)](https://downloads.admindroid.com/resources/pdf/product/microsoft365-management/general-faq.pdf),
[release notes](https://admindroid.com/office-365-reporter-release-notes).

## Where AdminDroid is stronger

- **Breadth.** If a report exists for Microsoft 365, AdminDroid probably has a version of it, across more
  services (Power BI and Stream, for example) and on-premises Active Directory.
- **Activity auditing.** It reads the unified audit log for every service, Teams included, keeps it for
  as long as you choose and alerts on it. Office Sentry reads only SharePoint, OneDrive and Exchange
  activity, through the day and every night.
- **Following one person.** Since October 2026 it can put a user's sign-ins and their Microsoft 365 activity together
  for an investigation.
- **Making changes.** Its management actions, bulk operations and workflows let you fix what a report finds
  from the same screen.

## Where Office Sentry is stronger

- **Built around several clients.** The Clients page shows any report for every client, one row each, and every figure
  opens the rows behind it. Clients can be grouped by tier, sector or region.
- **History is the product.** Each day's results are kept for 30 days and each month's for a year by default
  (longer if you choose), so every report says what changed since last month and every finding records when
  it appeared and when it was fixed.
- **Reports a client will read.** The Monthly Security & Licensing Review leads with a verdict and plain
  English, carries your branding, and can email itself once you've approved it. Cyber Essentials and insurance
  questionnaires are answered from the data, control by control. A client's own people can sign in to see
  their reports.
- **Read-only by construction.** It only reads clients' tenants and has no code path that changes their
  settings, which makes it an easy yes for clients and insurers.
- **Free and open.** No editions, no per-user pricing and no telemetry. It checks GitHub's list of
  releases once a day, which an admin can turn off. The source code is public.

[See an example monthly review (PDF)](../../../examples/monthly-security-licensing-review.pdf) ·
[Every example report](../../../examples/README.md)

## Which to choose

Choose AdminDroid if you need the widest report catalogue, a file and mailbox audit trail with alerts, or the ability to change things from your reporting tool.

Choose Office Sentry if your job is monthly reporting to many clients, with history, evidence and a view
across all of them, from a tool that can only read.

[Try the Office Sentry demo](https://demo.officesentry.co.uk) ·
[All the tools compared](reporting-tools.md) · [Install Office Sentry](../../../README.md#quick-start)
