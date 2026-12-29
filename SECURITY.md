# Security Policy

## Reporting a vulnerability

Please report vulnerabilities privately. **Don't open a public issue.**

Use GitHub's [private vulnerability reporting](https://github.com/JackD99/OfficeSentry/security/advisories/new) and include:

1. What the vulnerability is
2. Steps to reproduce it
3. The likely impact
4. A suggested fix, if you have one

If the private reporting form isn't available, email hello@officesentry.co.uk
with "Security" in the subject and no details. We'll reply with a private way
to send them.

We aim to acknowledge reports within 48 hours and give an initial assessment within 7 days.
Please give us time to release a fix before you talk about the problem in public; we'll agree a
date with you. The fix's GitHub security advisory says what was wrong and, if you'd like, credits you.

**In scope:** the code in this repository, the published images at `ghcr.io/jackd99/officesentry`, and the
public demo. For example: seeing a client you weren't given, reaching a secret or private key, changing
anything in a Microsoft 365 tenant, getting round sign-in or two-step sign-in, or changing anything on
the demo.

**Not in scope:** how one installation is set up (its server, its proxy, or a setting the docs warn
against), problems in Microsoft 365 itself (report those to Microsoft), and the demo's data being readable
by anyone: it's made up, and meant to be seen.

## Supported versions

Security fixes go into the latest release only. Run the newest `2.x`
release (the version is in the portal's account menu, or at the foot of the
menu in the Compact layout, and in `/health`);
older releases and the removed v1 portal get no fixes.

## Security model

Office Sentry reads data from many clients, so it is built to do as
little as possible with that access. For more, read
[Securing the portal](v2/docs/securing-the-portal.md),
[Users, roles and sign-in](v2/docs/users-and-roles.md),
[Running Office Sentry on your own server](v2/DEPLOY.md) and, for the code,
the [developer guide](DEVELOPING.md).

### How data flows

```text
 Each client's Microsoft 365 tenant
 Microsoft Graph, Exchange Online's admin API and
 SharePoint's REST API (and the Management Activity
 feed, for clients who approve that app)
      │
      │ HTTPS, signed in as your app with its
      │ certificate. Reads only: GET requests and
      │ Exchange Get- commands.
      ▼
 ┌─ Your server ─────────────────────────────────┐
 │ worker: collects every night, sends report    │
 │ emails and alerts, applies Data retention     │
 │   │ writes                                    │
 │   ▼                                           │
 │ data volume (/data): the database (snapshots, │
 │ findings, users, settings, and certificate    │
 │ keys, encrypted), activity history, logs,     │
 │ nightly backups                               │
 │   ▲ reads                                     │
 │   │                                           │
 │ portal: pages, PDFs and spreadsheets, from    │
 │ stored data only                              │
 │                                               │
 │ keys volume (/keys): secrets.json, the keys   │
 │ for stored passwords and secrets              │
 │                                               │
 │ worker's keys volume (/tenant-keys), which    │
 │ the portal never gets: the keys that open the │
 │ certificate keys and sign backups. Neither is │
 │ in /data, or in a backup you can open without │
 │ your recovery key                             │
 └──┬───────────────────────────┬────────────────┘
    ▲                           │
    │ HTTPS through Caddy       │ Out: report emails,
    │ or your own proxy         │ alert webhooks,
    │                           ▼ off-site backups
 Your staff and your              (encrypted by restic)
 clients' people
```

Only the worker reads a client's data from Microsoft; no page does. The portal talks to Microsoft to
sign people in, for setup steps an admin starts (creating or updating the app, testing a new
certificate) and to send an email someone sends from a page. Every permission the app asks for, why, and which reports use
it, is in [What Office Sentry reads](v2/docs/what-office-sentry-reads.md).

| What | Where it's kept | How it's protected |
|---|---|---|
| Collected data: snapshots, findings, reports sent to clients, users and settings | The database, `/data/officesentry.db` | Compressed, not encrypted by Office Sentry. Protect the server and its disk, and encrypt the disk if your policy asks for encryption at rest. |
| Sign-in and directory audit history | A file per month beside the database, `/data/events` | As the database. |
| The sign-in app's key, two-step secrets, mail passwords and secrets, the alert webhook and its signing secret, the Autotask API user's secret and tracking identifier | In the database | Encrypted with the encryption key (Fernet: AES with an integrity check). Never written to disk as a file, never sent to a browser; only an app's public `.cer` can be downloaded. Without Docker or Kubernetes, the app certificates' private keys are kept this way too. |
| The app certificates' private keys (Docker and Kubernetes) | In the database | Encrypted to the background worker's own key (X25519, HKDF-SHA256 and AES-256-GCM), instead of the encryption key. The portal can encrypt a new one but not open any. Each is tied to its app connection and certificate, so one moved to another row doesn't open. The staff sign-in app's and mail app's keys stay under the encryption key, because the portal uses them. |
| Keys for services you connect: a PSA or a documentation tool | In the database | Encrypted to the background worker's own key, like the certificates, so the portal can replace one but not open it. Each is tied to its service and address: a new address needs the key again. Where the worker has no key of its own (without Docker or Kubernetes), they're under the encryption key. |
| The worker's own keys | `tenant-keys.json`, in a volume only the worker is given (`/tenant-keys`) | Never in the data volume, a backup or the portal's container. Keep a copy apart. It also holds the key that signs backups. |
| Passwords, recovery codes, session tokens, staff API tokens | In the database | Only as hashes: scrypt for passwords, an HMAC under an encrypted key for recovery codes, SHA-256 for session and API tokens. An API token is shown once, when it is made. |
| Session key and encryption key | `secrets.json`, in its own volume (`/keys`), readable only by Office Sentry | Never in the data volume or the backups on the server. Each cloud copy has it, encrypted so that only your recovery key opens it. Keep a copy apart, in a password manager say. |
| Nightly backups | `/data/backups`, or a folder you give it | Compressed. They hold the encrypted keys but not the key that decrypts them. |
| Backup signatures | A `.sig` file beside each backup | Signed (Ed25519) by the background worker with a key the portal doesn't have. Each covers the backup's name, when it was made and its SHA-256. |
| Off-site backups (optional) | S3-compatible storage you choose | Encrypted by restic with your password before they leave the server. |
| Cloud copies of backups (optional) | S3-compatible storage you choose | Encrypted with age before they leave the server, to your recovery key and the worker's own. Signed by the worker. Locked for 30 days if the bucket has Object Lock. `secrets.json` goes with each, encrypted to your recovery key alone. |
| The recovery key for cloud copies | Only where you save it | Made in your browser. Only its public half is sent to Office Sentry, so nobody can recover it for you. |
| The cloud storage's secret key | In the database | Encrypted to the worker's own key, for that address and bucket only. The portal can't read it back. |

For the rest, see [Backups](v2/docs/backups.md), [Restoring a backup](v2/docs/restoring.md), which covers moving to a
new server too, and [The two key files](v2/docs/keys.md).

### Access to Microsoft 365

- **Read-only by construction.** One multi-tenant Entra app requests only
  read permissions: Graph's (`*.Read*`), `Exchange.ManageAsApp` for Exchange
  and for Microsoft Purview, and `Sites.Read.All` on SharePoint Online's own API. The Graph client has no
  write methods, and the Exchange client only runs an allow-list of `Get-`
  cmdlets.
- **What the permissions would allow.** Some cover more than Office Sentry uses. `Sites.Read.All` would let the app
  open every file, page and list in SharePoint and OneDrive, and the Global Reader role would let it open mail held in
  quarantine. Office Sentry needs them for files' names, sizes and sharing, and for mailbox settings, and never opens either:
  `tests/test_never_opened.py` fails if a call that would is added. Microsoft doesn't say whether Global Reader may
  also run Exchange's calendar troubleshooting command, so count meetings as within reach too: Office Sentry refuses to
  run it. It has no permission for mailboxes' email or contacts, or for Teams chats and channel messages.
- **Certificate sign-in, no stored user passwords.** The app signs in with a
  certificate. Its private key is encrypted in the database and is never
  written to disk as a file or sent to the browser. Only the public `.cer`
  can be downloaded, by admins. Certificates last two years; admins are
  warned on every page, and the MSP's team by email and the alert webhook,
  60, 30 and 7 days before one expires, and it can be replaced without a gap
  (see [If a certificate leaks](#if-a-certificate-or-key-leaks)).
- **Extra access is shown, not hidden.** Each client's connection check
  lists any permission the tenant granted beyond the read-only set, and any
  admin role besides Global Reader. Both are warnings on the client's Manage
  page and the Client settings list.
- **Tested both ways.** `tests/test_no_writes.py` fails if an HTTP call
  other than GET appears outside a short list of named exceptions, and runs
  a full collection to check every request is a read. The exceptions are the
  mail app, Exchange's `Get-` cmdlets, alert webhooks, the live test's
  recording (which passes on a GET), the updater's calls to the server's own
  Docker engine, and three that only touch the MSP's own tenant: creating the
  app, updating its permissions (adding a release's new ones, and taking
  Defender's off), and sign-in with Microsoft
  (its token request, creating its sign-in app, and letting that app accept
  other organisations' accounts for client sign-in).
  The audit log app adds one more: starting and stopping a client's audit feed (below).
  Microsoft Purview's `Get-` commands are sent as Exchange's are, from a list of their own.
  Autotask PSA adds one more: creating tickets, and notes on them, in the MSP's own Autotask (below).
  ConnectWise PSA and HaloPSA add the same in those, through the one file that may call a connected service.
  `tests/test_isolation_walk.py` opens every tenant-scoped route with
  another client's IDs, as staff and as a client, and expects a refusal.
  `tests/test_roles.py` opens every route as every built-in role and expects
  a refusal exactly where the role lacks what the page needs.
- **Client text stays text.** `tests/test_injection_walk.py` ends every name, title and file name a client's tenant sends with markup, opens every page, report and PDF, and fails if any of them shows it unescaped.
- **The mail app is separate and can be fenced in.** Email through
  Microsoft 365 uses its own single-tenant app with `Mail.Send` in the MSP's
  tenant, signing in with a certificate (or a client secret). The settings
  page asks the admin to limit it to the one sending mailbox and shows a
  warning until they confirm it, because without that limit a leaked
  credential could send as anyone in the MSP's company.
- **The audit log is read with an app of its own, which has one permission.** Each client approves it separately. Its app has only `ActivityFeed.Read` on the Office 365 Management APIs and its own certificate, and Office Sentry keeps only a fixed list of file, sharing and mailbox events from it, without email subjects. With the extra detail (below), it also keeps a fixed list of admin changes in SharePoint and Exchange. Its only requests other than GET start and stop a client's audit feed: they tell Microsoft whether to make that client's audit records available to the app, and change nothing in the tenant. The feed starts by itself, but only once Office Sentry has signed in to that client as the app, which can't work until the client's administrator has approved it. If somebody on your team switches it off for a client, it stays off, even if the client approves again. It can be switched off for every client too.
- **The extra detail is kept for every client unless it's switched off.** Some reports name what others only count: the 14 kinds listed in [What Office Sentry reads](v2/docs/what-office-sentry-reads.md#the-extra-detail). They need no permission the client hasn't approved, and the approval pack lists them. Until 2.31 they were off until somebody ticked that the client had been told. An update to 2.31 switches them on for clients nobody had ticked, which the changelog and What Office Sentry reads both say. A client that was switched off before the update stays off. Whoever manages a client can switch it off and have what was kept deleted, and the activity log says who did and when. The reports made from it are for staff only and are never emailed. Of a changed setting, usually only its name is kept: a value only where a fixed list allows it. Restoring a backup on the same server keeps today's choice for every client you still have, and deletes again what had been deleted. A client you deleted and bring back from a backup is as it was in the backup. Backups themselves, and files already downloaded, aren't changed.
- **One sign-in creates the apps, and one link leads a client through them.** Creating an app takes a sign-in by an administrator of the MSP's own tenant. That one sign-in creates the main app, the audit log's and Defender's if they're missing, and isn't kept. Each app has its own certificate and asks only for its own permissions. The page a client's administrator comes back to after approving one offers the next, and can be opened by anyone who has that client's link. It names no client and shows no data, though whether it offers Defender says whether the client has a licence for it. Coming back to it is only noted: an approval counts once Office Sentry has signed in as that app.
- **The Defender app is its own app too, with four read permissions.** Only clients with a licence for Defender for Endpoint are led to it. It has its own certificate, no role in the client's tenant and no other permission. Its token is only asked for and sent to Defender for Endpoint's own addresses, and an approval only counts once Office Sentry has signed in and Microsoft's token names the permissions. If somebody gave its four permissions to the main app too, updating that app takes exactly those four off it, in the MSP's own tenant only. A client that already granted them there keeps the grant until somebody removes it. They only read, so its page mentions them and no alert is sent. Any other permission the main app was never meant to have still raises one.
- **Microsoft Purview is read with nine named commands.** Purview's permission is one Microsoft calls "manage", so what keeps it read-only is a list of nine `Get-` commands, separate from Exchange's, and the client's Global Reader role. Purview may send a request on to the client's region: Office Sentry only follows to Microsoft's own Purview addresses, and never sends the token anywhere else.
- **Azure is opt-in for each client, and only ever read.** It's off until someone who manages the client switches it on, and nothing is read until the client gives the shared app Azure's Reader role. Every request is a GET to a path listed in `officesentry/endpoints.py`; anything else is refused before it's sent. The token for Azure is only sent to the client's own cloud's Azure address: redirects aren't followed, and from a link to the next page only the query is used. Subscriptions that belong to another organisation are left out. If the app was itself given a role that can do more than read, the client's Azure page says so; a role that comes through a group isn't noticed. The leaver checklist on a person's page, and its PDF, show their Azure roles to anyone with the *People* permission.
- **Security data is also read through the day.** Admin changes, risky users, risk detections and Defender alerts are read about every 15 minutes with the permissions the night uses, and only with GET. Each client is read with its own token and has its own bookmark, copy and alerts. A client that's paused, archived or deleted, or a lockdown that stops collecting, is noticed before the next request for a data source. Alerts go to the same places, by the same access rules, as the nightly ones; one that nothing took is tried again for three days, with who may get it asked each time, and a lockdown holds it. Turning this off, for one client or all, asks for confirmation.
- **Sign-ins are read through the day too.** New sign-ins are read the same way, for clients with Entra ID P1. A sign-in that's already stored is only filled in when Microsoft adds how it ended, whether MFA was used or its risk, matched on Microsoft's own ID within that client. What a read by day holds of them is deleted on the same time limit as the rest of the sign-in detail.
- **An outage at Microsoft is shown to the whole team.** Microsoft's open incidents are read the same way. Everyone on the team sees an open incident for the clients they're granted, without needing the *Service health* report: what Microsoft says of it, when it started and which of those clients it affects. Nothing else in that report shows, and a client's own people don't get it.
- **A page that joins reports asks for each of them.** A person's, mailbox's, group's or site's page shows what it is and has to whoever may open the page. What it repeats from a log (sign-ins, admin changes, the audit log) or from the shared files scan also needs the report it comes from, on that client, in the page and in its downloads.
- **Rows kept ready are one client's own report.** The worker keeps each client's report rows for *Every row*, never several clients' together. Who may see the report, and which clients they open, is checked each time before any is read, and somebody who can't open everything a report draws on never gets them: theirs is built for them. Rows from before a change to a setting that decides what a report may say, or more than two days old, are never shown. They're stored in the database as the snapshots are. They go when the client is archived or deleted, when its Azure data is deleted and once they're too old to show, and a backup and the support package leave them out.
- **What happened to a person comes from each report in turn.** A person's timeline also repeats risk detections, clicks on dangerous links, quarantined mail, security alerts and phishing tests, each only for someone who can open that report on that client. A report they can't open isn't read for them at all, so nothing from it is shown, counted or named.
- **Autotask PSA is the MSP's own Autotask, written to only with new tickets.** It's off until an admin connects an Autotask API user. Its secret and tracking identifier are encrypted, never shown again and only sent to Autotask's own hosts (`*.autotask.net`; a zone lookup that names any other host is refused). It reads the MSP's active companies (IDs and names) and the ticket fields' choices, and its only requests other than GET create a ticket for an alert and add a note to that ticket when the problem clears. It never changes, closes or deletes anything in Autotask, and its settings need *Manage settings*, which only counts for someone who sees every client.
- **Services you connect get only what's on a list.** A connected PSA or documentation tool is off until an admin sets it up, and every Administrator is told when one is connected, or its address or key changes. Each has a fixed list of requests and of the fields in them, and anything else is refused before it's sent. Its address must be https with a valid certificate. It's looked up for every request, refused if it's internal, and connected to at exactly the address that was checked. Redirects aren't followed. One on your own network has to be named in `OFFICESENTRY_PRIVATE_SERVICES` on the server, and the container Office Sentry runs in and the addresses clouds keep for themselves are refused even then. Only the background worker makes these requests, and none go out during a lockdown or the pause after a restore: work that's under way stops at its next request.
- **ConnectWise PSA and HaloPSA are the MSP's own, and are only added to.** Each is off until an admin connects it, and its requests other than GET (and signing in) add a ticket for an alert and a note to a ticket Office Sentry made. ConnectWise has a permission for just that. HaloPSA doesn't: its `edit:tickets` can also change tickets, so the list of fields leaves out every one that names something to change (`id`) or sets a note's status, and `tests/test_psa_tickets.py` tries them. Use a role made for this with no more than it needs. A ticket's title only counts. What was found goes in ConnectWise's internal analysis or a hidden HaloPSA note, or nowhere if the admin chooses only the link.
- **A person's page says no more than the reports behind it.** What it quotes from a report, such as Routes to admin or People to look at first, is only there for someone who can open that report on that client, on the page and in its PDF and Excel copies. Staff are told which reports were left out. A client's own people are told that the page covers the reports shared with them, not which others there are.
- **A device's page follows the *Devices* report.** Whoever opens that report for a client opens its devices' pages, and their PDF and Excel copies need *Download files* too. What a page says about antivirus, known weaknesses, replacement or Autopilot is only there for someone who can open that report on that client, and open findings only for someone who can open findings. It says whether a recovery key and a local admin password are saved, never the key or the password: neither is read. Selecting a row of a report shows that row from the report as the reader has it, and its address holds no name or email address.
- **A client is matched to its company in a PSA by a person, never by a guess.** That's so for Autotask, ConnectWise and HaloPSA. Saving a match asks for *Confirm it's you*, asks again when the names differ or two clients would share a company, and is in the activity log with both companies. Before each ticket the company is read again, and the ticket is held if it's gone, inactive or renamed. Once a match is put right, nothing about what was found goes to a ticket that's in the old company, and restoring a backup doesn't bring the old match back: after a break-in, a match that isn't the same in the backup and today is taken out.
- **A standard answer goes only on the forms of the clients somebody chose.** *Standard answers* are what the MSP says about its own service. They're kept apart from what's saved for one client, read when a form is built and never copied, and nothing turns one client's answer into a standard one. Writing, confirming and deleting them, and using one for another client, needs someone who sees every client and holds *Accept risks and annotate* and *Security findings and reviews* on all of them. A client's own answer and what Microsoft 365 shows both come first. The clients it's used for, and their auditors, read its words and the username of whoever wrote and confirmed it, so an answer that names a client is pointed out when it's saved. The activity log has the question and the client, never the words.
- **Hudu and IT Glue get one record per client, in the MSP's own account.** Off for every client until someone who can open all of what's sent switches it on, after a preview. It holds the tenant's details, domains, licences and mail routing, and, only if an admin ticks them for all clients or for that one, who holds which admin role and which sign-in protection is on. It never holds passwords, keys, findings, who has no MFA, which accounts are break-glass, or that a policy is off or leaves anyone out. Office Sentry reads its record before each write, and writes only if it's still in the right company, has its reference and says what Office Sentry left there. It deletes nothing. IT Glue's API keys can't be limited to that, so there the limit is Office Sentry's own list of requests ([Hudu and IT Glue](v2/docs/hudu-and-it-glue.md)).
- **An emptied Hudu or IT Glue record only goes back to the client it was.** The tool keeps a record's earlier versions, so one that was emptied is never used for anybody else. Office Sentry remembers three IDs for it: the record's, the client's and the company's. It's used again only when the same client is matched to the same company, and only if it's read again first and still says exactly what emptying left there. Otherwise a new record is made.
- **What a distributor charged stays with Administrators.** Distributors' bills saved before 2.32 hold the MSP's cost prices and name many clients. Only an Administrator can download them, from *Data retention*, and the activity log says who did. No other role gets them, whatever it's given. No client page, scheduled email, auditor link, API answer, AI assistant or support package includes a bill or a price from one. They're kept for 25 months unless you change that. Lines matched to a client go when the client is deleted.
- **What a renewal costs stays with staff.** *Renewals to prepare* needs *Seats to bill* and the client's tenant and licence reports, and saving needs *Agree seats and record months*. No client role can hold either. The numbers, the reasons and who saved them are on that client's page only: not in the client portal, the API, AI assistants, emails or the support package, and the activity log has only who and which date. The one thing made for the client is a PDF that's given the licences, numbers and reasons, and has no field for a price. Reasons are typed by staff, so anything in one that reads as money is refused. That can't catch every wording, so read the page before sending it.
- **What a plan costs the MSP stays with staff.** *Year plan* needs *Seats to bill* and the client's tenant and licence reports, and changing it needs *Agree seats and record months*. No client role can hold either. A cost worked out from the MSP's prices is only on that page. The client's PDF is made from a list with no field for one: it has the lines staff ticked, and only prices staff typed for the client and ticked. Its total adds up the prices it shows and nothing else, and says how many items have none. The words of a line staff add are refused if they read as money, which can't catch every wording. Nothing of the plan is in the client portal, the API, AI assistants, emails or the support package, and the activity log has no price.
- **Links into a client's Microsoft 365 are only in the MSP's own PDFs.** A PDF that staff download, or that's emailed to nobody but the team, links the names in it to Microsoft's admin pages. Those addresses hold the client's tenant ID or domain and the IDs of the people, devices and other things named, and give nobody access: Microsoft asks for a sign-in. PDFs made for people at a client, emails that reach any of them, reports about several clients and the public demo have none. A PDF somebody on the team passes on by hand keeps its links.
- **A setting for a client group reaches only that group's clients.** A client's own value comes first, then its groups in an order an admin keeps, then the setting for all clients. Making one needs *Manage clients* and *Manage settings*, seeing every client, and *Confirm it's you*. Moving a client between groups, deleting a group and changing the order can change the same settings. So Office Sentry compares every client before and after, shows what would change before it's saved, and refuses somebody who couldn't make that change for each of those clients. Nobody can start sending parts of a client's record that they can't open. A group can leave its clients out of auditor links and domain lookups, but can't let them in where they're switched off. A new client added straight into a group starts with that group's settings, which somebody who may change settings chose; its record isn't sent anywhere until it's switched on for that client. After a backup is restored, clients a group leaves out stay left out, and part-hidden phone numbers stay part-hidden. <!-- since 2.32.0 -->
- **One client's letter, logo and wording are only on its own reports.** Changing them needs *Manage settings*, and *Manage clients* too for one client. Text is escaped, and a picture has to be a PNG or JPEG of a limited size. The signature is only shown on the settings page and inside PDFs. A copy shared through an auditor link has no letter, and the activity log says which parts changed, never what they say.
- **Bound consent links.** The admin-consent link's signed state carries a
  one-time nonce, stored server-side with the admin and the signed-in
  browser that opened it, and expires after an hour. A client added by
  domain only takes the tenant ID that comes back with the consent if
  Microsoft's public sign-in metadata gives the same ID for that domain; a
  client that already has its tenant ID never changes it on consent.
  A link opened from the Approve page names the clients on it in the same signed state, so Microsoft's answer comes back to that page; only the client the nonce belongs to is recorded, and the clients it goes back to are checked against what the person may see, each time.

### The portal

| Control | Implementation |
|---|---|
| Tenant isolation | Deny by default. Users see only clients granted to them; others return 404. One gate (`web/access.py`) loads every client. |
| Roles | A role is a set of capabilities and a scope (every client, or those granted). Seven built-in roles (Administrator, Team leader, Second line, First line, Account manager, Auditor, Client viewer), custom roles, and per-person capabilities added or taken away, everywhere or on one client; taking away wins. Every page and download checks on the server. Someone who manages users without being an Administrator can only give out what they hold on every client they see, can't change an account, or a role held by one, that sees or does more, and isn't shown client accounts of other clients. A role limited to some clients manages clients, users and the activity log within those clients only; client groups, Settings, System status and installing updates need every client. A report area someone can't open on a client stays closed wherever that client's data goes: scheduled emails and their previews, the report history, custom reports, the home pages and What changed. Clients see only their own organisation's reports. |
| Client contacts and alerts | New contacts get a client's report plan emails, so only someone who can open everything the plan sends adds a contact. New-finding alerts name the findings, so choosing who gets them needs security findings. |
| A report sent once | Whoever sends one manages that client's emails, downloads files and can open all of that report there. It goes only to contacts already saved for that client or the team; an address can't be typed in, and somebody whose account can't open the report is left out. What was looked at is what goes: the files are kept as they were made, and if who it goes to or how the email looks has changed, nothing is sent until it has been looked at again. A check left out of the client's copy since then means making it again. The draft opens only for staff with the same rights, and is deleted once it's sent, a day after it was made or when a backup is restored. |
| Somebody leaving | A leaving date, its note and what follows from it are only for staff who can open *People* on that client. Client accounts, client reports, shared links, scheduled emails, the office board, the API and AI assistants never have them, and a download of the person's page doesn't say so unless the leaver checklist was asked for. The activity log says who set which day for whom, but not to somebody who can't open *People* there, and a support package without client identifiers leaves the names out. The one email goes after the last day, to whoever looks after it or else the team's contacts, never to a channel; its subject doesn't name the person. |
| Checks an MSP makes | Only staff who manage client groups, and can open the whole report at every client, can make, change or delete one. What it finds is shown, and emailed to an account, only where that person can open every report it draws on at that client. A client sees it only when it's shared, and never your team's notes on it. A check that couldn't read everything it needs says so and never passes. Adding an alert address with no account here takes someone who can open all of those reports. |
| Peer comparison | Off for clients until the MSP picks it. A client's figures are set beside the middle half of the MSP's other clients and their median. A figure needs five other clients that have it; no client is named or counted, no lowest or highest is given, and the range is rounded, percentages to the nearest 5. It's worked out once a month, and only the rounded range and which clients are behind it are kept, so archiving or deleting a client changes nothing until the next month. Someone who can open some of the clients behind a figure sees its range only if they can open all of them, or if at least five are ones they can't. A report file made to be sent has the range whoever opens it, limited staff in Report history included. |
| Auditor links | Off until an admin turns them on, and never on the public demo. A link opens one evidence pack of one client, for 30 days at most, with no account. Its 256-bit secret is shown once and stored only as a SHA-256 digest; the client and pack come from the link's record, never the address. It serves the copy frozen when it was shared, never live data. The session cookie is ignored and none is set. Every open checks that the link isn't revoked or expired, the client isn't archived or left out of auditor links, and the person who made it could still make it; otherwise the answer is one 404. After 20 refusals from an address in 15 minutes, further links that don't work get a 429. Opens are counted in the activity log, and link addresses are left out of the portal's logs and kept from referers, caches and search engines. |
| Page a client reads before approving | `/approval/…` opens without an account, and never on the public demo. Its address is signed with a key made from the session key and names one client and the last day it works, 90 days after it was copied. It can't be guessed, or changed to another client or a later day. It shows the client's name, tenant and app, the consent link, how long things are kept and who to contact, and nothing collected from the client. It stops when the client is archived or deleted, and is closed during a lockdown. The session cookie is ignored and none is set, and the address is left out of the portal's logs and kept from referers, caches and search engines. |
| Approved reports | Where a client's reviews wait for approval, its people see the last approved one, whole, on their pages, in its downloads and in their scheduled emails, custom reports included. What's found, written or left out afterwards reaches them only with the next approval or a new version, and before the first approval nothing of the review shows. What the reviewer left out is stored with it and taken out each time it's shown; so is what the MSP has stopped showing that client since. If the approved copy can't be read, today's isn't shown instead. Findings, What changed, single reports and evidence packs show today's data to clients who've been given those pages, and so do the parts of a custom report drawn from them, or from the quarter. |
| Sign in with Microsoft | Optional, off until an admin sets it up. OpenID Connect against a single-tenant app in the MSP's own tenant with no API permissions, authorization code with PKCE, a certificate-signed client assertion (`private_key_jwt`; the private key is encrypted in the database) and the ID token verified against the tenant's published keys: signature, audience, issuer, tenant, lifetime and nonce. Roles are app roles assigned in Entra (one per built-in role, and values an admin gives custom roles) and read at every sign-in; client access is still granted in Office Sentry. Passwords stay as the break-glass route until an admin signed in with Microsoft turns them off; `python -m officesentry staff-sign-in --passwords on` turns them back on from the server. An account with no password confirms a security change by signing in to Microsoft again (`prompt=login`, the same Microsoft account), which counts for ten minutes on that session. |
| Client sign-in with Microsoft | Optional, off until an admin turns it on. The same sign-in app accepts other organisations' accounts (`AzureADMultipleOrgs`; changed in the MSP's tenant only, by device sign-in with `Application.ReadWrite.All` or by hand), and the button signs in through `organizations`. The ID token's issuer must be the tenant in its own `tid`. A token from the MSP's tenant takes the staff path above; any other tenant can only reach an existing client account, matched on the token's `tid` and `oid` together and never on `preferred_username` or `email`, and only when the account is granted (directly, never through a group) a client whose Directory ID is that `tid`, in the sign-in app's cloud and not archived. Staff connect a client's person to their object ID when they add them, from the client's directory as Office Sentry last collected it (members only, not guests). Accounts are never created this way, a client's account never becomes staff (nor a staff account a client's), the same object ID from another tenant is refused, and app roles in a client's token are ignored. A client account connected this way only ever sees clients whose Directory ID is its own tenant's, whatever it is granted; disconnecting it removes its grants of clients in any other organisation, and staff limited to some clients can't change an account that holds a client outside them, even one it can't see now. Microsoft sign-in, staff or client, doesn't ask for Office Sentry's own two-step code, whatever `OFFICESENTRY_REQUIRE_MFA` says; it relies on Entra's MFA and Conditional Access. Refusals don't say whether an account exists, and strangers' sign-ins are counted per address without their names. A client's administrator can approve the sign-in scopes (`openid profile email`, no API permissions) from a signed link; its public return page records nothing for the client (the approval is noted at the first sign-in from that client's tenant) and never shows Microsoft's text. |
| Partner Center customers | Optional, from Onboarding (needs *Manage clients*). The setup wizard's device sign-in, in the MSP's own tenant, asks only for the delegated, read-only `DelegatedAdminRelationship.Read.All` and reads the GDAP relationship list from Microsoft Graph (GET only, and a next page is only followed on Graph's own host). The token stays in the memory of the one request that receives it; no refresh token is asked for. The list (customer names, tenant IDs, relationship status and end date, whether the roles include Privileged Role Administrator or Global Administrator) is kept on that person's sign-in row until they forget it, or a day. It isn't added to the client-facing app, nothing is read from or written to a customer's tenant, and Partner Center's own API is never called. A client already added that the person doesn't see is said to be there, never named. |
| AI assistants (MCP) | Optional: `POST /mcp`, off until an admin turns it on in Settings → AI assistants, which turns the API on too, and never there on the public demo. It takes the API's tokens, with the same limits and access checks. Tools are fixed text, all read-only, and each calls the API's own endpoint as its token's owner; none takes a URL, a file or a recipient, and the server asks nothing of the assistant (no sampling, elicitation, roots or resources). A request a browser sends from another website is refused by its `Origin`, before its token is looked at. Bodies over 64 KB, batches and headers that don't match the body are refused. Text from a client's tenant stays in the fields each answer names as untrusted, without characters that don't show, cut to 500 characters, in answers of 64 KB at most; that limits prompt injection, but no server can rule it out ([what to do about it](v2/docs/mcp.md#text-written-by-strangers)). An admin chooses which clients assistants may read, and what happens to clients added later. One left out, not chosen yet or whose choice can't be read doesn't exist for any tool, from the next request: the access functions every tool reads clients through drop it, and an answer about every client says only that some are missing. The read-only API isn't covered, and another client's own data can still mention one left out. What an assistant reads goes to its provider. The activity log counts each token's requests with the latest tool and client. |
| AI assistant connections | A connection made for an assistant under *AI assistants* has a token of its own (`os_mcp_`, or `os_team_` for one a team shares) that only works at `/mcp`; the API answers it like a token that doesn't exist. A team connection is made only by an Administrator, after Confirm it's you, and reads only the kinds of report and the clients ticked for it, never settings or accounts, whatever the access of the people who use it. Its requests run as the connection, not as an account, and the choice of which clients assistants may read applies to it as to every other. It stops when its holder is disabled, deleted or no longer an Administrator, and with everything that ends that person's tokens, lockdown and a reset of every sign-in included. Making one, letting one read more and replacing its token are in the activity log and raise a security alert; letting it read more asks for confirmation again. Restoring a backup ends every team connection, since the backup may have it reading more. Nobody is given a token or an address while AI assistants are off. A connection's page tells an Administrator who may read the activity log whether a request with a wrong token, or with none, reached `/mcp`; a request with no token is noted as one setting, at most once a minute. On the project's own server Caddy can let listed addresses reach `POST /mcp` and nothing else, rewritten to that exact path, without cookies ([how](v2/deploy/public/README.md#letting-an-ai-assistant-in)); a provider's addresses are shared by its customers, so the token is still what lets an assistant read. When both places for an API request are taken, one more waits up to three seconds, and a tool call past that is told to ask again instead of getting a 503. |
| Two-step sign-in | Authenticator-app codes (TOTP) with ten one-time recovery codes. New installs require it for everyone; installs made before the first release (2.0.0) keep requiring it for staff (everyone but client accounts) until `OFFICESENTRY_REQUIRE_MFA=all` is set (the Users page recommends it). A code or recovery code works once, even when sent twice at the same moment. Recovery codes are stored as an HMAC under a random key that is itself encrypted with the encryption key, so a copy of the database alone can't be used to guess them; codes made before 2.2.0 (a plain SHA-256) are put under the key when the portal starts. Adding an authenticator from the account page, turning it off and replacing recovery codes ask for the password, and an admin resetting someone else's password, two-step sign-in or sessions gives their own password too. |
| Passwords | At least 12 characters, not one of the 20,000 most commonly used passwords of that length (from the public list of 10 million leaked passwords), and not containing the username or the product's name; scrypt hash (Werkzeug). A password an admin set (new user or reset) has to be replaced at the next sign-in. |
| Sign-in limits | Wrong passwords never lock an account. They slow down the address they come from: 5 per username or 20 in all per 15 minutes, counted before the password is checked so parallel requests can't get past them. A spread-out attack on one account slows only addresses that haven't signed in to it before. Five wrong two-step codes lock that step for 15 minutes. Five wrong passwords where a signed-in browser is asked for it again sign that browser out, and never lock the account, so a stolen session can't keep its owner from signing in to end it. The client address comes from `X-Forwarded-For` only behind `OFFICESENTRY_TRUSTED_PROXIES`. |
| Sessions | Server-side: the cookie holds a random token, stored as a hash. 2 hours idle and 8 hours in total by default (`OFFICESENTRY_SESSION_IDLE_MINUTES`, `OFFICESENTRY_SESSION_HOURS`); ended on sign-out, disable, delete, role, password or two-step change. `__Host-` cookie, HttpOnly, SameSite=Lax, Secure over HTTPS. Same-site redirects only. |
| Confirm it's you | A signed-in browser alone can't make the changes an intruder would want: accounts, roles, who can see a client, email and alert recipients, API tokens, which clients AI assistants may read, auditor links, sign-in settings, app connections and certificates, retention, updates, deleting a client, a lockdown. They ask for the password and two-step code again (or a fresh Microsoft sign-in), once every ten minutes per browser. Confirming gives that browser a new session cookie, so a copy taken earlier stops working. A test walks every form and fails when a new one neither asks nor says why not. |
| Confirm it's you with Microsoft | Someone with no password here signs in to Microsoft again in another tab. What they typed waits in the first tab, never on the server, in an address or in the browser's storage. Passwords and keys aren't kept even there: they're typed again. The tab only says that it's done. Whether it is, the server decides from its own record of that browser when they press Continue. |
| Security alerts | Administrators are emailed, and the alert webhook posted to, about sign-ins from new addresses, Administrators added or removed, resets, API tokens, shorter retention, many refused pages and unusual downloads. A change to where alerts go is sent the old way first, and someone who stops getting them is told. If a part of them stops working, Administrators are told, and *System status* shows it. They need the worker running, and email or a webhook set up. What is still to be sent is in the worker's own record, which the portal can't write, so someone who can change the database can't take one back. They can still change which alerts are ticked, who gets them, or the mail settings. |
| Lockdown | Signs everyone out and lets only Administrators (or one) in; downloads, the API, AI assistants, auditor links and everything sent but security alerts stop. Its state is a file in the data folder, so a restored database can't lift it and an unreadable file keeps it on. It falls back to every Administrator if the one it names can't sign in, takes out anything in the database that Office Sentry didn't put there, and `lockdown --off` on the server always lifts it. |
| Read-only API | Off until an Administrator turns it on, and never on the public demo. A staff member's personal token stands for them: every request is checked against their role, clients and overrides as they are then, and a client account can't have one. Tokens are 256-bit random values, sent only in the `Authorization` header, stored as SHA-256 hashes, shown once, and expire within a year. Making one asks for the password again. An address that sends 20 bad tokens in 15 minutes is refused for the rest of that time, each token gets 120 requests a minute, and every bad token gets the same answer. Only GET is answered, with no cookies, no CORS and `no-store`. Report data also needs *Download files*. An admin resetting someone's password or two-step sign-in, signing them out everywhere or disabling them revokes their tokens for good. |
| Client portal | A client account opens only the pages, reports and evidence schemes its MSP chose for that client, and only where its role and grants allow them; the choice narrows access and never adds to it. A page that isn't named as a client page is refused, so a new page is staff only until someone lists it. *See as this client* is read-only and limited to what the staff member may open on that client themselves. A client's replies are kept as plain text in Office Sentry and change nothing in Microsoft 365. |
| CSRF | Flask-WTF on every form. |
| Headers | Nonce-based CSP with no external assets, HSTS over HTTPS, X-Frame-Options DENY (the portal's own email and design previews may be framed by the portal, under a stricter CSP), nosniff, Referrer-Policy, Permissions-Policy, Cross-Origin-Opener-Policy and Cross-Origin-Resource-Policy `same-origin`, `X-Permitted-Cross-Domain-Policies: none`. `Cache-Control: no-store` on everything but the static files and the brand colours and logo, which only the visitor's own browser may keep. Behind a proxy, the visitor's address, scheme and host come from the forwarded headers of `OFFICESENTRY_TRUSTED_PROXIES` hops; a path prefix never does. The bundled Caddy drops the `Server` header. |
| Activity log | Sign-ins, every change, and every refusal (a page or tenant someone wasn't allowed, a form sent with a stale token), with the client address; admins read, filter and export it under *Settings → Activity log*. Failed sign-ins with unknown usernames and refusals are counted per address and hour, without storing what was typed, and sign-in noise is removed after 90 days. Someone given the activity log who doesn't see every client reads only the entries about their own clients. |
| Copy of the activity log | Off until an Administrator turns it on, for storage that cloud backups already go to. The worker sends new entries once a minute, encrypted to the recovery key alone and locked for 90 days with Object Lock, so what has gone can't be changed or read by whoever takes over the server. Each file is signed by the worker and holds its number and the hash of the one before, so `cloud-log` finds missing, replaced and false ones. How far it got is in the worker's own record, which the portal can't write. Nothing written to the database holds up the entries after it, and Office Sentry tells Administrators when copied entries were changed or the copy stops for a reason nobody foresaw. A named list of columns goes, with anything that looks like a secret taken out. |
| Secrets | Session key and encryption key are separate. `python -m officesentry rotate-keys` re-encrypts every encrypted value (the app's certificate keys, the staff sign-in certificate key, two-step secrets and the recovery code key, mail credentials, the alert webhook and its signing secret, and the setup wizard's sign-in code while it waits) and refuses if it finds one it doesn't know. Generated secrets are written with mode `0600`. |
| PDFs | Rendered by WeasyPrint with a URL fetcher that only loads the app's own static files and `data:` URIs: no other files, no network. |
| Outbound requests | Webhooks and MTA-STS fetches are HTTPS only, refuse internal addresses and connect to the address that was checked (no DNS rebinding), through a proxy (`HTTPS_PROXY`) too. Signed webhooks cover a timestamp (a copied request can't be sent again) and need a signing secret of at least 16 characters. The SMTP server is looked up once and reached at that address; a link-local (cloud metadata), multicast or reserved address is refused, while this machine and the local network are allowed, since mail relays live there. The SMTP password is never sent without TLS, except to a relay on the same machine. |
| Domain lookups | Off until someone who manages settings turns them on and confirms it's them, and never on the public demo. One GET per name to the registry's own address, which comes from a list shipped with the release, so neither a domain name nor an answer can choose where a request goes. Only names Microsoft has verified as the client's are sent, after strict checks, as the registered name alone, without saying which software asks. The switch and the client's own choice are read again before every request, and nobody is asked during a lockdown, or after a restore until an Administrator has finished the list it gives them. Putting a client back in is confirmed too. The rules for other outbound requests apply: HTTPS only, no internal addresses, the checked address, no redirects, one time limit for the whole request and a size limit. Answers are read as untrusted and their contacts dropped, and names and answers stay out of the log and the support package. A restore never turns on lookups that are off now. |
| Updates | The portal reads the list of releases from GitHub's API once a day (an admin can turn it off) and never installs anything. The optional **updater** container (`updater.py`, off until turned on in `.env`) installs a release when someone with *Install updates* presses Update. It is the only container given the Docker socket and the folder with `docker-compose.yml`, has no ports, and takes one thing from the portal: the release number asked for, in a file on the data volume, ignored once ten minutes old. Its own record of an update in progress is in a volume the portal can't reach. It installs only a published release of this repository (not a draft or pre-release) that is newer than the one running, at most one major version ahead (3.0.0 on 2.x) and not published before it, since a higher version that came out earlier can lack fixes the running one has. Its tag must be on a commit in `main`'s history, or for a fix to a long-term version on its maintenance branch (below). It installs it only once cosign has verified the image's build provenance was signed by this repository's `release.yml` (GitHub's OIDC issuer, run from `main`, that version's own tag or that maintenance branch, and no other) for the commit the release's tag points at, and it pulls and runs exactly that digest. So the most a compromised portal can do is ask for a newer, genuine release. Its helpers, Docker's command line (with no network) and cosign (read-only, every capability dropped), are pinned by digest. |
| Fixes to a long-term version | A fix to a long-term version (3.0.1) may also come from its maintenance branch, `maintenance-3.0`, but only while GitHub reports that branch as protected: no creating it, deleting it or rewriting it, and every change through a pull request with its tests passed. Which versions are long-term is written in the code of the release already running (`release_lines.py`), so neither the portal nor the new release can add one. |

### Data retention

Admins choose how long personal data is kept under *Settings → Data
retention*. By default:

- snapshots: one a day for 30 days, then one a month for 12 months, with the
  sign-in detail in them (IP addresses and locations);
- the daily history of how each item changed: 25 months;
- the activity history: every sign-in for 180 days, daily sign-in summaries
  for 25 months and directory audit events for 7 years;
- with each of those sign-ins, its session, device, browser and network, and Microsoft's number for the token it gave (never the token): deleted with it;
- Microsoft's IDs with each admin change, and who set up each device: with the snapshots and the daily history;
- each earlier time a finding was open: as long as resolved findings;
- admin changes somebody was alerted to: 45 days;
- the audit log's file and mailbox events: 2 years, and the admin changes
  kept with them as part of the extra detail: as long;
- unless the extra detail is switched off, changes in Intune, Windows 365 and the
  accounts Entra creates in other apps: 12 months, with no setting, and the
  rest of the extra detail: only the latest reading;
- the numbers and reasons saved for a renewal, with who saved them: until they're cleared or the client is deleted;
- what's said about the lines of a year plan, with who said it: until it's cleared or the client is deleted;
- phone call totals per person: 3 months;
- run logs: 90 days, after which only their warnings and errors stay;
- resolved findings, the activity log and issued reports: until an admin
  sets a period.

Set shorter periods to match your own policy. Neither the activity log nor
issued reports can be set below 365 days. The worker deletes once a day in
small batches with `secure_delete`; changes to the settings are audited.
Details in `v2/DEPLOY.md`.

A client can have its own periods, longer or shorter. The activity log and
run logs always follow the setting for all clients, so one client's terms
never shorten the record of who opened its data. Shortening a period shows
what would be deleted and asks before it saves.

### Offboarding a client

Deleting a client removes everything stored for it in one transaction and
checks nothing tenant-scoped is left. Activity log entries keep who did what
and when, but details naming the client's people are removed, and client
accounts deleted with it are anonymised. Deleted rows are overwritten in the
database file (`secure_delete`). The worker then erases what's left on disk
in the background: it removes the client's activity history, compacts the
database file when there's enough free space for the copy that takes, and
empties its write-ahead log. If that fails, *Settings → System status* shows
it under *Deleted clients* (and system alerts tell the team, when they're
on), and the worker tries again every hour.
If the client's audit log was being read, its audit feed is stopped too.
**Backups made before the delete keep the data until they rotate out**: with
the Docker setup's nightly jobs, after two weeks on the server, and after a
year in off-site copies if you keep them.

### What should never be committed

- Certificates and keys: `*.pfx`, `*.cer`, `*.pem`, `*.key`, `*.p12`
- `.env` files and any credential, key or token
- The data directory (`data/`, or the `/data` Docker volume): it holds the
  database, encrypted keys and client snapshots
- Report exports: `*.csv`, `*.xlsx`

## If a certificate or key leaks

One certificate signs in to every client tenant of its cloud, so treat a
leak of its private key as urgent. It can leak with the database together
with the worker's `tenant-keys.json`, with a backup from before 2.8.0
together with `secrets.json`, or with access to the server.
Rotating the encryption key alone (`rotate-keys --new`) does **not** help:
whoever has the key can still sign in as the app until Entra stops trusting
the certificate.

1. **Make a new certificate.** *Settings → App connection*, open the
   connection and press *Replace certificate*. Download the new `.cer`.
2. **Add it to the app registration.** In your own tenant's Entra admin
   centre: *App registrations →* the Office Sentry app *→ Certificates &
   secrets → Certificates → Upload certificate*. Collection keeps working on
   the old certificate meanwhile.
3. **Test it and switch.** Back in Office Sentry press *Test new certificate*
   (it signs in and reads the tenant's name, nothing else), then *Switch to
   the new certificate*.
4. **Delete the old certificate from the app registration**, straight away.
   Its thumbprint is shown on the App connection page until you confirm with
   *I've removed it*. From this moment the leaked key can't sign in.
5. **Look for misuse.**
   *Something's wrong → Is anyone else using our app?* lists sign-ins that weren't Office Sentry's.
   In each client tenant's Entra sign-in logs, filter
   *Service principal sign-ins* by the app's ID for sign-ins from addresses
   other than your server's. The app is read-only, so the risk is data being
   read, not changed. That includes the contents of SharePoint and OneDrive
   files, which the app's permissions allow although Office Sentry never
   opens them. Tell affected clients if you find any.
6. **Then rotate the encryption key** if the database or a backup leaked:
   `rotate-keys --new` (see [The two key files](v2/docs/keys.md)), and treat the mail app's
   certificate or secret and the alert webhook URL as leaked too (make a new
   mail certificate under *Settings → Email delivery*, and a new webhook URL
   in Teams or Slack).

If you can't wait for the steps above, deactivate the app first: *App
registrations →* the app *→ Deactivate*, as a Cloud Application Administrator
or Application Administrator
([Microsoft's guide](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/deactivate-app-registration)).
Entra then gives it no new tokens for any client, and keeps its settings and
your clients' approvals. Tokens it already gave out work until they expire,
usually within 90 minutes, and collection stops. Add the new certificate and
delete the old one before you press *Reactivate*, then test and switch as in
step 3. If you don't see the button, delete the certificate from the app
registration instead: collection stops for every client until a new one is in
place, but nobody can sign in with the old one.

**If the recovery key for cloud copies leaks**, make a new one (*Settings → Backups*) and say that someone else may have
the old one. Change the storage key at your provider too: the copies already there still open with the old recovery key,
and locked ones can't be deleted early. If someone may have read the bucket as well, treat the database and
`secrets.json` as leaked, and follow the steps above.

## Deployment

- Run it with Docker (`v2/docker-compose.yml`) behind a TLS-terminating
  reverse proxy such as Caddy, nginx or Traefik. The compose file only binds
  to `127.0.0.1`, and runs the portal and worker read-only, as a non-root
  user, with every capability dropped and a process limit. Set `OFFICESENTRY_TRUSTED_PROXIES` to the number of proxies
  in front (1 for the bundled Caddy) so sign-in limits and the activity log
  see real client addresses.
- The Update button's updater container is given the Docker socket, which is as good as root on the
  server. It's off unless you turn it on (`COMPOSE_PROFILES=updater`); leave it off, and update by hand,
  if your policy rules out a container with the socket ([The Update button](v2/docs/updating.md#the-update-button)).
- The updater also installs a release's new `docker-compose.yml` and `Caddyfile`. It reads them from the
  release's image, after checking the image's signature, never from the portal or a separate download, and
  replaces only a copy that is exactly the one the running release came with.
- Going back after a failed update puts back the copy of the database made with everything stopped, or
  nothing. The updater keeps that copy's fingerprint where the portal can't write, so a copy that was changed
  or left there by someone else is refused.
- Only use `OFFICESENTRY_INSECURE_COOKIES=1` for local development over HTTP.
  [Securing the portal](v2/docs/securing-the-portal.md) has the full list of
  what the portal does by itself, what the person running it has to do, and
  proxy configurations for Caddy, nginx, Traefik and a CDN.
- Back up the database, ideally encrypted and off the server (restic to
  S3-compatible storage, [Off-site backups](v2/docs/backups.md#off-site-backups)), and run the
  restore drill. Keep a copy of `secrets.json` apart from the backups, in a
  password manager say: losing the encryption key means the stored
  certificate can't be decrypted and must be replaced. The Docker setup keeps
  `secrets.json` in its own volume (`/keys`), so the data volume and the
  backups on the server never hold it.
- Keep a copy of the worker's `tenant-keys.json` as well, and never mount `/tenant-keys` in the portal's
  container or put `OFFICESENTRY_TENANT_KEYS` in its environment or in `.env`, which both containers are given
  ([The worker's own keys](v2/docs/keys.md#the-workers-own-keys)). *Settings → System status* warns if the portal can see them.
  Backups from before 2.8.0 hold the certificate keys encrypted with `secrets.json` alone. Once the
  certificate is replaced and the old one removed from the app registration, the certificate keys in those
  copies can't sign in to anything. The copies still hold your clients' collected data, so protect or delete
  them as before.
- The worker signs its backups, so one that was changed, or left there by someone else, is found and isn't
  restored unless you insist. A signature says who made a copy and when, not that the data in it was good: after
  a break-in, restore a copy from before it. Someone who controls the portal can still delete backups on the
  server, so keep a copy off it.
- A cloud copy and your recovery key together open everything except the certificates that sign in to your clients, which
  need the worker's own `tenant-keys.json`. So keep the recovery key and `tenant-keys.json` away from the storage account's
  password, and never keep all three in one place.
- Nothing is sent for a day after cloud storage or a recovery key is set or changed, and every Administrator is told. If it
  wasn't one of you, turn cloud backups off, then lock the portal down and find out who was signed in.
- When cloud backup storage or its recovery key is changed, the alert to every Administrator has a button that stops
  cloud backups without signing in, for one day. It can do nothing else. Anyone who can read that alert can press it,
  so send security alerts only to places your Administrators read.
- Review the Entra app's permissions and sign-in logs in your own tenant
  from time to time.

## How security is checked

What Office Sentry promises, who might attack it and what stops them is in the [assurance case](v2/docs/assurance-case.md). <!-- since 2.32.0 -->

Every change goes through the same checks, whoever wrote it, and isn't merged until they pass
([CONTRIBUTING.md](CONTRIBUTING.md#how-changes-are-checked)). The ones that guard security (the tests are
in `v2/tests/`):

- **Access control.** `test_roles.py` opens every page as every built-in role and expects a
  refusal exactly where the role lacks what the page needs (`test_limited_roles.py` does the same for
  roles limited to some clients). `test_isolation_walk.py` opens every page and download that
  names a client with another client's IDs, and posts every form with them, as staff and as a client,
  and fails if anything of the other client shows. `test_access.py` checks every page needs a sign-in,
  and `test_report_areas_everywhere.py` that a report someone can't open stays closed inside every
  other page that shows it.
- **API and client portal.** `test_api.py` and `test_api_attacks.py` try bad, expired and revoked tokens,
  tokens of people who lost access, and another client's IDs, and check each endpoint needs what its page
  does. `test_client_portal.py` opens pages, reports and evidence a client's portal leaves out, and checks
  the preview is read-only and never shows more than the staff member may see.
- **Sign-in.** `test_login_security.py` covers two-step codes, sign-in limits, sessions and cookies;
  `test_client_sign_in_attacks.py` tries to reach another client, a staff account or a new account
  through client sign-in with Microsoft, with tokens a client's own administrator could make.
- **Read-only.** `test_no_writes.py` fails on any request other than GET outside its named exceptions,
  and runs a whole collection to check every request is a read.
- **Secrets.** `test_no_secrets_downloadable.py` plants one of every kind of secret and searches every
  page and download for it, as an admin, an analyst and a client; `test_support.py` does the same for
  every byte of the support package; `test_key_rotation.py` fails on an encrypted value `rotate-keys`
  wouldn't re-encrypt.
- **Injection.** `test_injection_walk.py` puts markup in every name a client's tenant sends and fails
  if any page, report or PDF shows it unescaped.
- **Code scanning.** GitHub's CodeQL scans the code on every pull request, on every change to `main`
  and every week.
- **Dependencies.** Python packages come from hash-pinned lock files, which `pip-audit` checks for known
  vulnerabilities on every pull request and every Monday. Dependabot proposes updates weekly, and
  security fixes as soon as GitHub publishes them. GitHub Actions are pinned to commit hashes and base
  images by digest.
- **Releases.** A release is built from a commit on `main` that passed the full CI run (its pull request's
  tests count only when they ran in this repository on exactly the same files), scanned for known
  vulnerabilities, and signed (below). The Update button installs only a release whose signature
  checks out.
- **The public demo.** `test_public_demo.py` opens every page as the demo's visitor, who can't change
  anything: the demo refuses every request but GET, HEAD and OPTIONS, except choosing a look, which only
  sets that browser's cookie. Visitors can read a fixed list of settings pages, filled with fictional
  settings, and the tests check that nothing else opens, nothing changes and nothing about the server shows.

## Checking a release

Every image at [`ghcr.io/jackd99/officesentry`](https://github.com/JackD99/OfficeSentry/pkgs/container/officesentry)
is built by this repository's [release workflow](.github/workflows/release.yml) from a tagged commit on
`main` that passed the full CI run, and scanned before it gets a version tag (a fixable vulnerability rated
high or critical stops the release). Each one carries an SBOM and a build provenance saying which workflow,
commit and tag made it, and the provenance is signed through GitHub's artifact attestations (Sigstore). To
check an image before running it, with the [GitHub CLI](https://cli.github.com) and the version you're
installing in place of `<version>`:

```bash
gh attestation verify oci://ghcr.io/jackd99/officesentry:<version> --repo JackD99/OfficeSentry
```

It passes only for an image this repository's workflow built; anything else, or a copy changed since, fails.
Releases up to 2.2.0 signed each platform's build but not the multi-platform image the version tags point at,
so for those, check the digest the release notes list instead (`oci://ghcr.io/jackd99/officesentry@sha256:…`).

From 2.32.0, the files attached to a release (`install.sh`, `docker-compose.yml`, `Caddyfile`, `env.example` and
`jobs.sh`) are signed the same way. To check one you've downloaded:

```bash
gh attestation verify install.sh --repo JackD99/OfficeSentry
```

That says this repository's workflow made the file, not which release it's from. `install.sh` names its release near the
top, on the line that starts with `RELEASE=`. It downloads the other files over HTTPS from that release and checks neither
their signatures nor the image's, so a first install that skips these commands trusts GitHub. The Update button checks the
signature every time.

What goes into the image is pinned too: Python packages from hash-pinned lock files that CI audits for known
vulnerabilities on every change and every week, and the base image by digest. The image runs as an
unprivileged user and leaves out pip, which nothing needs once it's built. The GitHub Actions the workflows
use are pinned to full commit hashes, and the jobs that can publish or deploy don't keep their token where
the code they build could read it.

A fix to a long-term version, such as 3.0.1, can come from its maintenance branch (`maintenance-3.0`) instead of
`main`. The same release workflow builds it, after the same full CI run and scan, and the same command checks it.

## Known limitations

- SQLite suits one server; it isn't built for several web servers sharing a database.
- Staff can sign in with Microsoft once an admin sets it up
  ([Staff sign-in with Microsoft](v2/docs/staff-sign-in.md)), and so can a
  client's people, from their own company's tenant, once an admin turns client
  sign-in on ([Client sign-in with Microsoft](v2/docs/client-sign-in.md)).
  Clients in another Microsoft cloud than the sign-in app, or whose tenant ID
  isn't known yet, keep using a password and two-step code.
- An account that signs in with a password gets it from an admin, shared out
  of band. Whoever uses it first must replace it, so a leaked one is noticed
  (the real user can't sign in), but one-time invitation links would be
  better. Accounts that sign in with Microsoft don't need one: staff accounts
  are made at their first sign-in, and a client's people are found in their
  own directory and added with no password.
