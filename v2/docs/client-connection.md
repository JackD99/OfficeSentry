# Connection health and data collection

What a client's **Manage** and **Data collection** pages say, and what to do about each warning or error.

## 5. Connection health: the Manage page

Every client's **Manage** page (under **Settings**, for your team, not client accounts) has a **Connection
health** list, one line per thing that can go wrong, each with what to do:

| Line | What it checks | Typical fix |
|---|---|---|
| App connection | The client has an app connection with a client ID. | Choose it under *Settings*, or add the client ID under *Settings → App connection*. |
| Admin consent | Consent is recorded. | [Get admin consent](onboarding-a-client.md#2-get-admin-consent). |
| Sign-in | Office Sentry can sign in to the tenant. Failures are explained in plain words ([Errors on failed runs](#errors-on-failed-runs)). | Usually the certificate or consent. |
| Permissions | Which of the app's permissions the tenant actually granted, read from the app's own enterprise app in the tenant. Missing ones are listed by name. | A Global Administrator opens the consent link again; it grants every permission at once. |
| Global Reader role | Whether the app holds Global Reader (and nothing more powerful). | [Assign Global Reader](onboarding-a-client.md#3-assign-global-reader-for-mailbox-data). |
| App enabled | Shown only when the client disabled the app. | *Enterprise applications → (the app) → Properties → Enabled for users to sign in: Yes*. |
| Licences found | The licence features the tenant profile found. | Nothing to fix; unlicensed checks show as not checked. |
| Collection | Every data source has been collected, and none is older than 36 hours. | Check the worker is running. |
| Data sources | Data sources whose latest run failed, with the first error explained. | See *Data collection* for each one. |

Permissions and Global Reader are read by the **Connection and permissions**
data source (`connection`), which runs with every collection using only GET
requests and the permissions the app already has (`Application.Read.All`,
`RoleManagement.Read.Directory`). **Check connection now** queues it on its
own; the result appears within a minute or so (reload the page).

The client's overall status is one of:

| Status | Meaning |
|---|---|
| Onboarding | Consent isn't recorded yet, or the first full collection isn't done. The checklist says what's next. |
| Healthy | Every line is fine. |
| Needs attention | Something needs fixing: the first line marked *Fix* or *Check* says what. |
| Paused | Collection and emailed reports are paused ([Pausing and archiving](offboarding-a-client.md#pausing-and-archiving)). |
| Archived | Hidden from lists and reports until restored. |

**Every client at once**: *Settings → Client settings* (also *Connection
health* on the Clients page) lists every client with its status, consent,
missing permissions, Global Reader, last good collection and failing data
sources, the ones that need fixing first. Click a client to open its Manage
page.

People who can manage clients also edit it in the **Settings** card on the Manage page: its name, notes for the
team, its app connection (moving to an app with a different client ID needs consent again), its **Microsoft
cloud** (changing it needs an app connection in the new cloud and consent again, since consent in one cloud says
nothing about another), and its tenant ID or domain. The tenant ID can't change once
data has been collected, except from a domain to the tenant ID it stands for
(checked against Microsoft's public sign-in metadata for that domain):
to report on a different tenant, add it as a new client. *Test sign-in* there
signs in straight away without checking permissions.

## 6. Read the Data collection page

The **Data collection** page (under **Settings**, for anyone who can *Refresh data*) has four parts:

- **Connection**: tenant ID, app, whether consent is recorded, the status
  and the top problems from the Manage page, with a link to it.
- **Licences found**: the licence features the tenant profile found (Entra ID
  P1 and P2, Intune, Defender for Office 365 P1 and P2, Exchange Online,
  SharePoint Online). Unlicensed features are greyed out.
- **Data sources**: every collector with its latest status, when it last
  finished, the error or warnings, and a *Refresh* button for that source.
- **Recent runs**: the last 50 runs. Click one to see its log, the numbers it
  recorded and the raw items it collected.

Run statuses:

| Status | Meaning |
|---|---|
| Queued / Running | Waiting for, or being processed by, the worker. |
| Succeeded | Everything was collected. |
| Partial | Collected, but part was skipped or limited. The warnings say what. Reports use the data. |
| Failed | The run didn't finish. Reports ignore it and keep using the last successful run, if there is one. |
| Truncated (on the run page) | A list was longer than the paging limit, so not every item was read. |

### Warnings on partial runs

| Warning | What it means |
|---|---|
| `Sign-in activity needs Entra ID P1; collected users without it` | Users were collected without last sign-in dates. The inactive accounts check shows as not checked. |
| `Conditional Access needs Entra ID P1` | Microsoft refused Conditional Access policies for licence reasons. |
| `Expanded the first 200 of N groups used by Conditional Access` | Only the first 200 groups in Conditional Access policies were expanded to their members. |
| `Checked the first 2000 of N enabled members` | MFA registration without Entra ID P1 is checked user by user, up to 2,000. |
| `Microsoft returned no Secure Score for this tenant yet` | Microsoft hasn't calculated a Secure Score for the tenant yet, which is common for new tenants. |
| `Read application permissions for the first 1000 of N apps` | Very many third-party apps; only the first 1,000 were read. |
| `SharePoint sharing settings unavailable: …` | Microsoft's reason follows. The sharing check shows as not checked. |
| `Checked the first 100 of N domains` / `DNS lookups failed for <domain>: …` | Domain checks are limited to 100 domains; a DNS lookup failed from the Office Sentry server. |
| `Checked mailbox permissions for 2000 of N mailboxes this run (2000 per run, so each mailbox is checked about every 2 runs)` / `Checked inbox rules for 2000 of N mailboxes this run …` | Mailbox permissions and inbox rules are read one mailbox at a time, up to 2,000 a run, taking the mailboxes checked longest ago first. The rest show their results from an earlier run, and the warning says when they were checked and how many haven't been checked yet. |
| `Could not read permissions on N mailboxes` / `Could not read inbox rules for N of M mailboxes` | Some mailboxes didn't answer, usually because they aren't set up yet or are on-premises. |
| `Intune managed devices need an Intune licence` | Entra ID device records were collected; Intune devices weren't. |
| `Intune managed devices weren't readable (…)` | `DeviceManagementManagedDevices.Read.All` isn't consented, or Intune isn't set up in the tenant. |
| `Result was truncated by the page limit` | Very large list; see *Truncated* above. |
| `Get-Mailbox returned more than 200 pages of results; the rest were left out` (or another `Get-` command) | An exceptionally large Exchange answer. Office Sentry keeps the first 200 pages (Exchange sends up to 1,000 results a page) and leaves out the rest; see *Truncated* above. |

### Errors on failed runs

Errors start with the service, the HTTP status and Microsoft's error code, for
example `Graph 403 Authorization_RequestDenied: …`. Where the text below comes
from Microsoft rather than Office Sentry, it is marked *typically*.

A run that failed because Microsoft was busy or out of reach (`Graph 429`, `503`,
`network_error` and the like), or because the worker was restarted mid-run, is
tried again by itself about 20 minutes later, and once more two hours after that.
The *Data collection* page says when, and there is nothing to do unless the last
try fails too.

| Error | Cause and fix |
|---|---|
| `client has no app connection with a client ID` | The app connection is missing its client ID. Add it under *Settings → App connection*. |
| `Graph 401 …` with `AADSTS700016` (typically *Application … was not found in the directory*) | No consent in this tenant yet, or the tenant ID or domain is wrong. [Get consent](onboarding-a-client.md#2-get-admin-consent). |
| `Graph 401 …` with `AADSTS700027` (typically about the client assertion or certificate) | The certificate isn't on the app registration, or it has expired. Check *Settings → App connection* for the expiry date, and that the `.cer` is uploaded to the app. |
| `Graph 403 Authorization_RequestDenied: …` | A permission isn't consented in this tenant, usually after the app gained a permission. [Re-consent](#re-consent-when-permissions-change). |
| `Graph 403 Authorization_RequestDenied: Reading inbox rules was refused for every mailbox; check MailboxSettings.Read consent and any Exchange application access policy` | Inbox rules only. Re-consent, or, if the client restricts apps to certain mailboxes with an Exchange application access policy, ask them to include the mailboxes Office Sentry should read. |
| `Exchange 401 …` or `Exchange 403 …` ending *Exchange refused access. In this tenant, assign the Global Reader role to the Office Sentry app …* | Only the data sources that read Exchange Online. [Assign Global Reader](onboarding-a-client.md#3-assign-global-reader-for-mailbox-data), and make sure consent included `Exchange.ManageAsApp`. |
| `Graph 0 network_error: …` / `Exchange 0 network_error: …` | The Office Sentry server couldn't reach Microsoft after several retries. Check its internet access, proxy and DNS. |
| `worker stopped before the run finished` | The worker was stopped or restarted mid-run. Refresh that data source. |
| `The worker stopped before the run finished (a restart or an update).` | The worker was stopped or restarted mid-run. It's tried again by itself; Refresh the data source if you'd rather not wait. |
| `unknown client or collector` | The run refers to a data source that no longer exists, usually after an upgrade. Safe to ignore. |
| Any other `SomeError: …` | An unexpected error in Office Sentry. The run's log has the full details; report it with that log. |

## Checks that show "not checked"

A check that can't be evaluated isn't passed or failed: it appears under *Not
checked* in the monthly review, with the reason. Two kinds of reason:

- **The data hasn't been collected yet**, for example *Conditional Access data
  hasn't been collected yet*. Refresh the data source, or wait for the nightly
  run.
- **The tenant's licence doesn't include the feature.** Office Sentry reads
  the licences first and doesn't ask Microsoft for what the tenant can't have:

| Missing licence | Effect |
|---|---|
| Entra ID P1 | No last sign-in dates, so *No inactive accounts* is not checked and the inactive accounts figure says *Needs Entra ID P1*. No Conditional Access policies, so MFA enforcement and legacy sign-in blocking are judged by Security Defaults alone. MFA registration is read user by user instead of from Microsoft's report. |
| Entra ID P2 | Admin roles show active assignments only, not PIM-eligible ones. |
| Intune | Device compliance, encryption, check-in and enrolment checks are not checked. Entra ID device records and Windows versions still are. |
| Exchange Online | Mailboxes and inbox rules aren't collected, and the email checks that need them are not checked. |
| SharePoint Online | SharePoint sharing settings aren't read, so the anonymous links check is not checked. |

The [check catalogue](checks.md) lists the licence note for each check.

## Re-consent when permissions change

A release that adds permissions adds them together (a batch, listed in the
release notes under **New Microsoft permissions**), so each client approves
once. Until a client does, its Manage page shows the new permissions as *To
do*, reports that need them say they're waiting for the client's approval, and
the client stays *Healthy*; everything else keeps working. *Settings → Client
settings* shows "N new to approve" next to each such client.

1. **Update the app registration** in your own (MSP) tenant, once: *Settings
   → App connection → Update the app*, and sign in as a Global Administrator,
   Application Administrator or Cloud Application Administrator. Office
   Sentry adds the new permissions and keeps everything else
   (`python -m officesentry update-app` does the same). Or add them by hand:
   *App registrations → (the app) → API permissions → Add a permission*,
   application permissions (*Permissions the app asks for* on the same page
   lists them, marked *New*), then press *I've added them*. Don't create
   the app again (with *Sign in to Microsoft* or `create-app`): that makes a
   second app, and existing clients stay on the first. Office Sentry refuses
   a second app for a cloud that already has one from the App connection page.
2. **Ask each client to approve**: *Settings → Client settings → Onboarding*
   lists them under *New permissions*. Each client's *What's new* page has the
   email to send, the approval link (the same one as before) and a PDF saying
   what each new permission reads and adds. Mark it sent; when the client
   comes back from Microsoft's page, Office Sentry re-reads its permissions.
3. Reports that were waiting fill in with the next collection, or press
   **Refresh all data** on the Data collection page.

A permission from before the batch that a client removed is still a problem,
not a *To do*: re-consent with *Re-grant consent (after new permissions)* on
the Manage page.

