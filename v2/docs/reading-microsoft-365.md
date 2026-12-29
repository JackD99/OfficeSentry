# Reading Microsoft 365

How often each client is read, the app for Defender, domain names, and clients in Microsoft's national clouds. Every permission is in
[What Office Sentry reads](what-office-sentry-reads.md).

## How often clients are read

Office Sentry reads everything about every client each night. What can't wait until tomorrow is read through the day as
well, about every 15 minutes.

| What | When | A new one shows, and alerts |
|---|---|---|
| Changes admins make: roles given, Conditional Access and security defaults, sign-in methods removed | About every 15 minutes | Usually within half an hour |
| Risky users and risk detections (Entra ID P2) | About every 15 minutes | Usually within half an hour |
| Microsoft Defender alerts and incidents | About every 15 minutes | Usually within half an hour |
| Microsoft's own outages | About every 15 minutes | Shows usually within half an hour. An outage isn't alerted |
| Files and mailbox access, from [the audit log](audit-log-addon.md#alerts-through-the-day) | Every 30 minutes | Usually within about two hours |
| New sign-ins (Entra ID P1) | About every 15 minutes | See [Sign-ins through the day](#sign-ins-through-the-day) |
| Everything else: people, licences, mailboxes, devices, settings, sites | Every night, and when you press **Refresh now** on a report | After the next collection |

Most of that time is Microsoft's. It takes a few minutes to list a change, and now and then an hour or more. One it lists
late is still found, by the next night at the latest.

Reading by day needs no new permission and nothing from your clients. It starts for each client after its first nightly
collection, for what its licences and permissions let Office Sentry read.

### Sign-ins through the day

For clients with Entra ID P1, new sign-ins are read about every 15 minutes too. They reach you in two steps:

| Where | When |
|---|---|
| **Activity history**, and *Sign-in history* on a person's page | Usually within half an hour |
| **Sign-in activity**, **Conditional Access in practice**, *Recent sign-ins* on a person's page, and the check on risky sign-ins with its alert | Every 4 hours |

Reading sign-ins is quick, but working out a week of them for every report isn't, so that's done a few times a day. To have a
report up to date sooner, press **Refresh now** on it. **Last read** on these reports is when they were last worked out.

- **Sign-ins Microsoft lists late** are still found: most of them by day, the rest by the next night. Each is counted once.
- **What Microsoft adds afterwards**, such as how risky a sign-in was, is filled in when it's read again.
- **What alerts comes first.** When there's a queue, sign-ins wait for admin changes, risky users and Defender alerts. During the
  night's collection they aren't read by day at all, because the night reads them.
- **When Microsoft asks for fewer requests**, sign-ins are read every 30 minutes instead, then every hour, two and four, and more
  often again once it stops. That's for the one client, or for everyone if Microsoft holds back the whole app. *Settings →
  Data collection* shows it.

By a simulation with 1-second answers from Microsoft, 250 clients are each read every 15 minutes, 500 about every 20 and
1,000 about every 40. It hasn't been measured on real clients yet.

**Nightly only** covers sign-ins as well.

### See when a report was last read, and read it again

Each report says when its data was **last read**, under its name. When some of it is more than an hour older than the rest, it
says that too, and the foot of the report has the time for each part. Point at a time to see the exact one.

**Refresh now**, beside it, reads that report's data again and shows the new report when it's done. You see it if you have
*Refresh data*, on the clients and reports you can open. To keep within Microsoft's limits, each kind of data waits before it
can be read again, whoever asks:

| Data | Wait |
|---|---|
| Most of it | 5 minutes |
| What took more than 50 requests last time, such as mailboxes for a client with many people | An hour |
| People, because Microsoft gives their last sign-ins for all clients together only ten times a minute | An hour |

When only part of a report can be read again, that part is, and a message names the rest. If a refresh fails, the report stays
as it was and says so. A refresh is a full collection of that data, so it counts in history as one.

### Read clients at night only

- **All clients:** *Settings → Data collection*, choose **Nightly only** and save.
- **One client:** open it, then *Settings → Defaults and overrides → How often it's read*. A client's own choice stays when
  the one for all clients changes.

You need *Settings*, and for one client *Manage clients* too. The change counts from the next few minutes on.

<!-- since 2.32.0 -->
Several clients that need the same can get it from their client group instead: [Settings for a group of clients](client-overrides.md#settings-for-a-group-of-clients).
<!-- /since -->

### What stays nightly

- **History, trends and What changed** compare one night with another, so a busy day doesn't fill them with every step in
  between.
- **A report for a past date** shows what that night read.
- **Everything that takes a request for each person or mailbox.** Reading those every few minutes would use up what
  Microsoft allows, for a large client in particular.

### When a read by day fails

Nothing changes: what's shown stays, no finding closes, and nobody is alerted. Office Sentry tries again after 30 minutes,
then an hour, two and four. You're only told that collecting has failed if the night can't read it either.

An alert goes out once, whether the day or the night found the problem first. A risky user or Defender alert that goes and
comes back within 20 hours, no worse than before, isn't alerted again.

### With many clients

One round takes seven requests a client, or eight with Entra ID P1, whatever the client's size. *Settings → Data collection* shows how many your
clients take and how often each one is read at the moment.

- **The night goes first.** A client that's being collected isn't read by day, and while the night's collection is on only one
  client at a time is.
- **Microsoft's limits are shared with care.** Some cover all your clients together. Reads by day use a quarter of those at
  most, so a refresh or an emailed report never waits for them.
- **More clients than fit in 15 minutes?** Everyone is read a little less often, and the longest ago is always next. That
  isn't a fault, and nothing is missed.

By calculation, 250 clients take about 10 minutes a round. 1,000 take about 40, so each is read about every 40 minutes. That's
from Microsoft's published limits and a simulation, not measured on real clients yet.

## Exchange

Mailbox forwarding, permissions and mail settings come from Exchange Online, with a fixed list of `Get-` commands. In each client's
tenant that needs the **Global Reader** role assigned to the app ([how to assign it](onboarding-a-client.md)). Inbox rules
are read without it.

## The Defender app

The *Software weaknesses* report reads Microsoft Defender for Endpoint: the software on each device, its known
weaknesses and the updates that fix them. It uses an app of its own at Microsoft, which only clients who have it are asked to
approve.

### Why it's a separate app

Microsoft's approval page is all or nothing: it asks for everything an app lists. In a tenant that has never had
Defender for Endpoint it refuses the whole approval (error AADSTS650052). In the main app, Defender's permissions would
stop those clients approving anything, so they're apart. A client you don't ask, or who doesn't approve, keeps every
other report.

### What Defender needs

- A client with **Defender for Business** (Microsoft 365 Business Premium includes it) or **Defender for Endpoint Plan 2**
  (Microsoft 365 E5 includes it). Defender for Endpoint Plan 1 doesn't have this data.
- Defender for Endpoint in **your own** tenant too, because Microsoft only lets you add its permissions to an app where
  it's there. If your tenant has a licence for it but the app can't be created, open **security.microsoft.com** there
  once, choose **Assets → Devices**, and try again later.
- Commercial, GCC, GCC High or DoD. Microsoft doesn't offer it in China (21Vianet).

### Create the Defender app

On a new install there's nothing to do: the sign-in that connects Office Sentry to Microsoft creates this app too. If you
updated from 2.30 or earlier, do this once:

1. Open **Settings → What's collected**.
2. Press **Sign in to Microsoft** and enter the code shown, as someone who can create app registrations in your tenant.
3. Office Sentry creates **Office Sentry for Defender (read-only)** with a certificate of its own, and the
   [audit log](audit-log-addon.md)'s app if that's missing.

**Never add its permissions to the main app.** The main app doesn't use them, and a client without Defender for Endpoint
couldn't approve it any more. If they're there, *Settings → App connection* offers **Take it off**: sign in to Microsoft once
and Office Sentry removes them from the app in your own tenant. A client that already granted them has nothing to do: they
only read, and nothing uses them there.

If your Conditional Access blocks device sign-in, follow **Defender for Endpoint** on the same page and open **Create the app by hand instead**. Its
certificate is replaced on **App connection**, like the main app's.

### Ask a client for Defender

Office Sentry only asks clients who have a licence for it. It learns that from a client's first nightly reading, so a new
client is asked after that.

1. Open the client, then **Settings → What's collected**. **Still to approve** has one link for everything they haven't
   approved yet.
2. Send the message to their Global Administrator and press **Mark as sent**.
3. They open the link and press **Accept**, once for each app. There's no role to assign.
4. Office Sentry signs in to confirm, and reads Defender that night and every night after.

| It says | What it means |
|---|---|
| Not asked | Nobody has sent this client the link. |
| Sent | Waiting for the client. Office Sentry checks every hour. |
| Confirming | They came back saying they approved, and Office Sentry is signing in to check. |
| Approved | Microsoft says they granted every permission. |
| Partly approved | One or more permissions are missing. Send the link again. |
| Removed | They deleted or disabled the app. Send the link again if they want the report back. |

Office Sentry checks an approved client again once a week.

### What the Defender app reads

Four permissions on *WindowsDefenderATP*, all to read. It never reads files, emails or browsing history, and can't
change anything.

| Permission | What it reads |
|---|---|
| `Machine.Read.All` | The devices in Defender for Endpoint. |
| `Software.Read.All` | The software on each device, and when support for it ends. |
| `Vulnerability.Read.All` | Known weaknesses in that software. |
| `SecurityRecommendation.Read.All` | What Defender recommends updating. |

### Stop using the Defender app

There's no switch for one client in Office Sentry: the client takes the app away.

A Global Administrator of the client deletes **Office Sentry for Defender (read-only)** under *Enterprise applications*
in the Microsoft Entra admin centre. Their other reports carry on.

## Domain names and renewals

When a client's domain name runs out, their email and website stop. Microsoft doesn't know when that is, but the registry the
name was registered with does, and most publish the date. Office Sentry can look it up for every client and tell you in time.

> **New.** Lookups were tried on real names while they were built, but haven't yet run on a server in everyday use. If a date
> doesn't match what the company the name is registered with says, or a report keeps saying *Couldn't check*, please
> [tell us](getting-help.md).

It's off until you turn it on, because it tells the registries which names you look after. It needs no Microsoft permission.

### Turn domain lookups on

1. Open **Settings → Domain lookups**. You need *Settings*, which only people who see every
   client can have.
2. Read what a registry learns, and look through the list of registries that would be asked. Their terms are linked, and apply
   to you because your server asks.
3. Untick any client you want to leave out. Nothing is asked until you press the button, and a name can't be taken back once
   it's sent.
4. Press **Turn domain lookups on**.

The first answers come with that night's collection. A client with many names takes a few nights, because Office Sentry asks
about 25 names a day for one client.

Clients you add later are looked up too, unless you leave them out. To leave one out, untick it on the same page, or open the
client, then **Settings → Defaults and overrides**. What was already looked up stops showing, and goes with the client's other
history.

### Where domain names show

- **Coming up** lists each name that runs out in the next 90 days, and each one that needs somebody now.
- The **Domain names** report has every name: when it runs out, who it's registered with, its name servers, and the day those
  changed. A change in the last 30 days is marked, so you can check it was meant. *All clients* compares them.

| It says | What it means |
|---|---|
| In date | More than 90 days left. |
| Runs out soon | 90 days or less. It's high priority from 30 days. |
| Check it's paid for | It ran out, and the registry extended it by itself. Many registries add a year on the day a name runs out, whether or not anybody paid, and take it back within about 45 days if nobody does. The new date looks fine, and isn't yet. |
| Ran out | The date has passed, or the registry has taken the name back. |
| On hold | The registry or the company it's registered with has switched the name off. |
| No record of it | The registry has said twice, on different days, that it has no such name, and DNS has no name servers for it. |
| No date published | The registry doesn't publish one. Names in `.de`, `.ch`, `.li`, `.nl` and `.no` are like this, so nobody is asked about them. |
| No public lookup | There's nobody to ask, for example for names under some country endings. |
| Couldn't check | The registry didn't answer, or not in a way that can be read. The last known date stays, and it's tried again each night. |

Office Sentry never works a date out. If the registry gives none, the report says so.

Registries don't say whether a name is set to renew by itself, so a name that renews every year still shows as running out
soon. Check with the company it's registered with, or use it as a reminder.

### What a registry learns

- **The domain name, your server's address and the time.** Never a client's name, or anything from Microsoft 365. The request
  doesn't say it comes from Office Sentry.
- **Which names one server asks about**, so it could work out which ones you look after.
- **Which names belong to the same client**, on the first night, because they're asked about together. After that each name has
  its own day of the week.

Only names Microsoft has verified as the client's are asked about, never a subdomain, and never the `onmicrosoft.com` one.

Each name is asked about once a week, and every night once it has 30 days left or when the last try failed. Contacts in an
answer are thrown away: Office Sentry keeps the dates, the company it's registered with, the name servers and the states that
change what to do.

### If your server's outbound traffic is limited

Allow HTTPS to the addresses listed on **Settings → Domain lookups**. They depend on your clients' names: `rdap.verisign.com`
for `.com` and `.net`, `rdap.nominet.uk` for `.uk`, `rdap.publicinterestregistry.org` for `.org`.

Behind a proxy (`HTTPS_PROXY`), the proxy is asked for the registry's IP address, not its name, so one that only allows named
sites will refuse. The report then says *Couldn't check*.

### Turn domain lookups off

Press **Turn domain lookups off** on the same page. Lookups stop at once, including any that are under way, and the report and
its lines in Coming up go away.

They also stop during a [lockdown](if-someone-gets-in.md#lockdown), and after a restore until you've finished the list it
gives you. Restoring a backup never turns on lookups that are off now, and a client you've left out since stays out. On a new,
empty server there's no "now" to go by: lookups are as they were in the backup, so check them before you finish the list.

## GCC High, DoD and China

Each client has a **Microsoft cloud**, chosen when it's added, or later under **Settings → Manage**. GCC (moderate) tenants use the
commercial one, so leave them on Commercial.

**Each national cloud needs its own app registration**, because GCC High, DoD and China are separate Entra IDs:

1. Open **Settings → App connection → Create an app for another Microsoft cloud**, choose the cloud and **Sign in to Microsoft** with an
   account in your tenant *in that cloud*. Office Sentry creates that cloud's app and connection, with its own certificate. On the
   server, `docker compose run --rm worker python -m officesentry create-app --cloud gcc_high` (or `dod`, `china`) does the same.
2. Or register the app by hand in that cloud's own admin centre (entra.microsoft.us for GCC High and DoD, the 21Vianet Azure portal for
   China), with a certificate from *Other ways to create the app*, and save its client ID.
3. Add the client with the same cloud and that app connection. Its consent link opens on that cloud's sign-in page.

A client in a cloud with no app connection is added anyway, and collection starts once there is one.

If you filter outbound traffic, allow HTTPS to that cloud:

| Cloud | Addresses |
|---|---|
| Commercial (includes GCC) | `login.microsoftonline.com`, `graph.microsoft.com`, `outlook.office365.com` |
| GCC High | `login.microsoftonline.us`, `graph.microsoft.us`, `outlook.office365.us` |
| DoD | `login.microsoftonline.us`, `dod-graph.microsoft.us`, `webmail.apps.mil` |
| China | `login.chinacloudapi.cn`, `microsoftgraph.chinacloudapi.cn`, `partner.outlook.cn` |

- The audit log is also read from `manage.office365.us` (GCC High) or `manage.protection.apps.mil` (DoD).
- Data protection reports read Microsoft Purview at `ps.compliance.protection.office365.us` (GCC High), `compliance.dod.microsoft.com`
  (DoD) or `ps.compliance.protection.partner.outlook.cn` (China), or an address that ends with one of those.
- The Defender app reads `api-gov.securitycenter.microsoft.us` (GCC High and DoD).

**Microsoft doesn't offer everything in every cloud.** Secure Score, risky users and risk detections aren't in China, and the
Microsoft 365 Apps and Copilot usage reports aren't in any of the three. Those reports and checks say so instead of failing.

Report emails go from your own mailbox through the commercial cloud, whatever cloud the clients are in.
