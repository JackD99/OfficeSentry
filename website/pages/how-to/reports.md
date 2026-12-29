# Microsoft 365 reports: where to find each one

Microsoft 365 has plenty of reports, but they're spread across half a dozen admin centres, and each keeps its history for a
different length of time. This page lists the ones people ask for most: where each is, how far back it goes, and what it
needs. You may still see some of them called Office 365 reports.

Each one covers a single tenant. If you look after several, [every client at once](#every-client-at-once) is further down.

## Who uses what

| What you want to know | Where it is | How far back | What to watch for |
|---|---|---|---|
| **Who uses Teams, email, OneDrive and SharePoint** | [Microsoft 365 admin centre](https://admin.microsoft.com): **Reports → Usage** | 180 days | People show as codes instead of names until a Global Administrator changes a setting. [How to show names](#names-show-as-codes) |
| **How big mailboxes are** | The same place, under **Exchange** | 180 days | Usually a day or more behind |
| **How full SharePoint is** | The same place, under **SharePoint** | 180 days | It doesn't say what fills a site. [Find what's using the space](sharepoint-storage.md) |
| **Which licences are spare** | Microsoft 365 admin centre: **Billing → Licenses** | Today only | It counts a leaver's licence as used. [Find wasted licences](unused-licences.md) |

## Who can sign in

| What you want to know | Where it is | How far back | What to watch for |
|---|---|---|---|
| **Who has set up MFA** | [Entra admin centre](https://entra.microsoft.com): **Entra ID → Authentication methods → Activity** | Today only | Needs Entra ID P1. It doesn't say who is made to use it. [Make a full MFA report](mfa-report.md) |
| **Who signed in, and from where** | Entra admin centre: **Monitoring & health → Sign-in logs** | 30 days, or 7 without Entra ID P1 | After that it's gone. [Keep it longer](sign-in-logs.md) |
| **Who changed an admin role or a policy** | Entra admin centre: **Monitoring & health → Audit logs** | 30 days, or 7 without Entra ID P1 | The same |
| **Who hasn't signed in for months** | Entra admin centre: **Users**, with the last sign-in column added | The last sign-in, however old | There's no ready-made report. [Make one](inactive-users.md) |

## Email

| What you want to know | Where it is | How far back | What to watch for |
|---|---|---|---|
| **Whether one message arrived** | [Exchange admin centre](https://admin.exchange.microsoft.com): **Mail flow → Message trace** | 90 days | Past 10 days, it comes as a file you wait for |
| **How much mail is forwarded outside** | Exchange admin centre: **Reports → Mail flow → Auto forwarded messages** | 90 days | It counts mail already forwarded, so a rule that hasn't been used yet isn't there. [Find every forward](mail-forwarding.md) |
| **What spam and phishing was stopped** | [Defender portal](https://security.microsoft.com): **Reports → Email & collaboration** | 90 days on the chart, 30 in the table | Some reports need Defender for Office 365 |
| **Who can open someone else's mailbox** | Each mailbox's **Delegation** settings, one at a time | Today only | There's no report for all of them. [Make one](mailbox-permissions.md) |

## Files, devices and security

| What you want to know | Where it is | How far back | What to watch for |
|---|---|---|---|
| **What a site shares outside** | In the site: **Settings → Site usage → Shared with external users** | Today only | One site at a time, and it leaves out "Anyone" links. [Report on external sharing](external-sharing.md) |
| **Who deleted or downloaded a file** | [Purview portal](https://purview.microsoft.com): **Audit** | 180 days on most plans | The audit log has to be on first. [Search it](audit-log.md) |
| **Which computers don't comply** | [Intune admin centre](https://intune.microsoft.com): **Reports → Device compliance** | Today, when you generate it | Only devices enrolled in Intune |
| **How secure the tenant is overall** | Defender portal: **Secure Score** | A graph over time, on the **History** tab | It's a count of settings, not a measure of how likely a break-in is |

## Names show as codes

Microsoft hides people's names in the usage reports unless you ask for them. A Global Administrator can show them:

1. In the Microsoft 365 admin centre, open **Settings → Org settings**.
2. On the **Services** tab, choose **Reports**.
3. Untick the box that conceals user, group and site names, and save.

It takes a few minutes. Microsoft records the change in the tenant's audit log, and it applies to PowerShell and Graph too.

## What Microsoft's reports don't do

- **Compare with last month.** Most show today, or a trend for one figure. To say "MFA went from 81% to 94%", you have to
  have kept the old number.
- **Cover several tenants.** Microsoft 365 Lighthouse gives partners some views across clients. For the rest, you sign in to
  one tenant after another.
- **Explain themselves to a client.** They're lists for an administrator, not something to send.

You can fill those gaps with PowerShell and a schedule, or with a reporting tool.
[Microsoft 365 reporting tools compared](../compare/reporting-tools.md) covers both, including the free ones.

## Every client at once

Office Sentry is a free, open-source reporting tool that collects most of this every night, for every client you look after,
and keeps the history. It doesn't trace single messages, and who deleted or downloaded a file needs the client to
approve reading [the audit log](../../../v2/docs/audit-log-addon.md). It has 79 detail reports. Each opens for one client or for all of them side by side, shows what changed
since last month, and exports to PDF and Excel. It only reads, so it can't change a tenant.

![The report library: every report, grouped by what it's about](../../../docs/screenshots/reports-library.png)

[Try the live demo](https://demo.officesentry.co.uk) · [The full list of reports](../../../v2/docs/checks.md#detail-reports) ·
[Example reports](../../../examples/README.md) · [Install Office Sentry](../../../README.md#quick-start)

Checked on 24 December 2026 against Microsoft's pages on
[usage reports](https://learn.microsoft.com/en-us/microsoft-365/admin/activity-reports/activity-reports),
[how long Entra keeps logs](https://learn.microsoft.com/en-us/entra/identity/monitoring-health/reference-reports-data-retention),
[message trace](https://learn.microsoft.com/en-us/exchange/monitoring/trace-an-email-message/message-trace-faq),
[mail flow reports](https://learn.microsoft.com/en-us/exchange/monitoring/mail-flow-reports/mail-flow-reports),
[email security reports](https://learn.microsoft.com/en-us/defender-office-365/reports-email-security),
[sharing reports](https://learn.microsoft.com/en-us/sharepoint/sharing-reports),
[device compliance](https://learn.microsoft.com/en-us/intune/device-security/compliance/monitor-policy) and
[Secure Score](https://learn.microsoft.com/en-us/defender-xdr/microsoft-secure-score-history-metrics-trends).
