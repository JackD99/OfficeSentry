# Connection health and data collection

Something red on a client? This page explains what their **Manage** and **Data collection** pages say, and how to fix
it. Both are under the client's **Settings**.

To see every client at once, with the ones that need fixing first, open *Settings → Client settings*.

## Connection health

The **Manage** page has one line for each thing that can go wrong, with the fix beside it. After fixing something, press
**Check connection now** and reload the page in a minute.

| Line | If it isn't OK |
|---|---|
| App connection | Choose one under *Name and connection* on the same page, or finish it under *Settings → App connection*. |
| Admin consent | [Get admin consent](onboarding-a-client.md#2-get-admin-consent). |
| Sign-in | Usually the certificate or the client's approval. The line says which ([Errors on failed runs](#errors-on-failed-runs)). |
| Permissions | A Global Administrator of the client opens the consent link again. It grants everything at once. |
| Extra permissions | The app can do more than Office Sentry needs. Remove the ones it names, in your own app registration and in the client's tenant. |
| Global Reader role | [Assign Global Reader](onboarding-a-client.md#3-assign-global-reader-for-mailbox-data), or remove any stronger role it names. |
| App enabled | The client switched the app off. In their Entra admin centre: *Enterprise applications → (the app) → Properties → Enabled for users to sign in: Yes*. |
| Licences found | Nothing to fix. It lists what the client's licences include. |
| Collection | Some data is missing or more than 36 hours old. Check the [worker is running](troubleshooting.md#the-background-worker-isnt-running). |
| Data sources | Some failed last time. Open **Data collection** to see which. |

The client's overall status is **Healthy**, **Needs attention**, **Onboarding** (approval or the first collection isn't
done), **Paused** or **Archived** ([Pausing and archiving](offboarding-a-client.md#pausing-and-archiving)).

### Changing a client's details

People who can manage clients can edit these in the **Settings** card on the same page. Two changes need care:

- **A different app or Microsoft cloud** means the client has to approve again.
- **The tenant ID** can't change once data has been collected, except from a domain to that domain's own ID. To report
  on a different tenant, add it as a new client.

**Test sign-in** only checks that Office Sentry can sign in. It doesn't check permissions or roles.

## Data collection

This page lists every data source, with the ones that need a look first. **Refresh** collects one again, and **Refresh
all data** collects everything. Click a run to see its log and what it collected.

| Status | What it means |
|---|---|
| Queued or Running | Waiting for the worker, or being collected now. |
| Succeeded | Everything was collected. |
| Partial | Most of it was collected. The warning says what's missing. Reports use what's there. |
| Failed | Nothing new was stored. Reports keep using the last good collection. |
| Truncated (on a run's own page) | A list was too long to read to the end, so some items are missing. |

### Warnings on partial runs

Most of these are about licences or very large clients, and need nothing from you.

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
| `Microsoft didn't answer for N groups` (or teams, sites, apps or accounts) / `N sites couldn't be read, so what was read last is kept` | Microsoft was busy or out of reach for part of the list. Nothing counts as removed or fixed because of it, and *What changed* compares the last collection that was read in full. Before 2.14.0 some of these said *Succeeded*, so you may see *Partial* more often: it's more accurate, not a new problem. |
| `Intune managed devices need an Intune licence` | Entra ID device records were collected; Intune devices weren't. |
| `Intune managed devices weren't readable (…)` | `DeviceManagementManagedDevices.Read.All` isn't consented, or Intune isn't set up in the tenant. |
| `Why devices aren't compliant wasn't readable: …` / `Which devices fail … wasn't readable: …` | <!-- since 2.16.0 --> Microsoft's reason follows. The reports say a device isn't compliant without saying why, or give only some reasons. |
| `Sync clashes weren't readable: …` | <!-- since 2.16.0 --> Microsoft's reason follows. *Hybrid identity* says the clashes haven't been read. |
| `Result was truncated by the page limit` | Very large list; see *Truncated* under [Data collection](#data-collection). |
| `Get-Mailbox returned more than 200 pages of results; the rest were left out` (or another `Get-` command) | An exceptionally large Exchange answer. Office Sentry keeps the first 200 pages (Exchange sends up to 1,000 results a page) and leaves out the rest; see *Truncated* under [Data collection](#data-collection). |

### Errors on failed runs

If Microsoft was busy or out of reach (`429`, `503`, `network_error`), or the worker restarted, there's nothing to do.
Office Sentry tries again after about 20 minutes, and once more two hours later. The page says when.

<!-- since 2.20.0 -->
If the page says *This is probably Microsoft, not your setup*, the same thing stopped at most of your clients. There's
nothing to fix at this one. Look at the [known problems](known-problems.md).
<!-- /since -->

For anything else, find the error here:

| Error | Fix |
|---|---|
| `client has no app connection with a client ID` | Finish the app under *Settings → App connection*. |
| `AADSTS700016` | The client hasn't approved yet, or the tenant ID or domain is wrong. [Get consent](onboarding-a-client.md#2-get-admin-consent). |
| `AADSTS700027` | The certificate has expired or isn't on your app registration. *Settings → App connection* shows its expiry date and has the `.cer` file to upload. |
| `Graph 403 Authorization_RequestDenied` | The client hasn't approved a permission, usually a new one. [Ask them to approve](#re-consent-when-permissions-change). |
| `Reading inbox rules was refused for every mailbox` | Ask the client to approve again. If they limit apps to certain mailboxes with an Exchange application access policy, ask them to include the ones to report on. |
| `Exchange refused access` (`Exchange 401` or `403`) | [Assign Global Reader](onboarding-a-client.md#3-assign-global-reader-for-mailbox-data), and make sure they approved `Exchange.ManageAsApp`. |
| `network_error` that keeps coming back | The server can't reach Microsoft. Check its internet access, proxy and DNS. |
| `The worker stopped before the run finished` | It tries again by itself. Press **Refresh** if you'd rather not wait. |
| `unknown client or collector` | Left over from an older version. Safe to ignore. |
| Anything else | Open the run's log, and [report it](getting-help.md) with what it says. |

## Checks that show "not checked"

It means Office Sentry couldn't tell, so the check neither passes nor fails. The reason is always beside it. Either the
data hasn't been collected yet, which the next collection fixes, or the client's licence doesn't include it:

| Without | What you won't see |
|---|---|
| Entra ID P1 | Last sign-in dates, so no inactive accounts. No Conditional Access policies, so MFA enforcement and legacy sign-in blocking are judged by Security Defaults alone. |
| Entra ID P2 | Admins who can activate a role when they need it. Only active roles show. |
| Intune | Device compliance, encryption, check-in and enrolment. Windows versions still show. |
| Exchange Online | Mailboxes, inbox rules and the email checks that need them. |
| SharePoint Online | SharePoint sharing settings, so no check for anonymous links. |

The [check catalogue](checks.md) says which licence each check needs.

## Re-consent when permissions change

Some releases ask for new read-only permissions. The release notes list them under **New Microsoft permissions**, and
each client approves them once. Until then, only the reports that need them wait. Everything else keeps working and the
client stays *Healthy*.

1. **Update your own app, once.** Open *Settings → App connection*, press **Update the app** and sign in as a Global
   Administrator, Application Administrator or Cloud Application Administrator of your own tenant.
2. **Ask each client.** *Settings → Onboarding* lists them under *New permissions*. Each one's *What's
   new* page has the email, the link and a PDF that says what each permission reads. Press **Mark as sent**.
3. **Wait for the next collection**, or press **Refresh all data**, and the waiting reports fill in.

Defender for Endpoint isn't in this list. Its permissions are in [an app of their own](defender-app.md), with their own
link, for the clients that have it.

> Don't create the app again. That makes a second app, and your existing clients stay on the first one.

Can't use the button? `python -m officesentry update-app` on the server does the same, or add the permissions by hand:
**Add them by hand instead** on the page lists them, and **I've added them** finishes it.

If a client removes a permission they had already approved, that's a problem to fix rather than something new. Use
**Re-grant consent (after new permissions)** on their **Manage** page.
