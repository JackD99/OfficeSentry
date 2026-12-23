# Adding many clients

Import your clients from a spreadsheet or from Partner Center, then follow each one through approval on a single
page. Adding just one? Start with [Adding a client](onboarding-a-client.md).

## Import and follow

*Settings → Client settings → Onboarding* (needs *Manage clients*) is for adding clients in
bulk and following each one through consent.

If you manage your clients through Partner Center with GDAP, you can pick them from your customer list instead, and approve the ones your roles allow yourself, one after another: see [Adding clients from Partner Center](#adding-clients-from-partner-center-gdap) and [Approving several clients yourself](#approving-several-clients-yourself) below.

1. **Import from CSV.** One row per client with column names on the first
   row: `name` and `tenant` (the tenant ID or any domain the tenant uses), and
   optionally `group` (several separated by `;`; missing groups are created),
   `contact` (`jane@contoso.com` or `Jane Smith <jane@contoso.com>`, also added
   to the client's email contacts) and `cloud` (empty for Commercial, or GCC
   High, DoD, China). Excel's *Save as CSV* works, comma or semicolon, and so
   do Excel's *Unicode Text* and Windows PowerShell's `ConvertTo-Csv > clients.csv`
   (UTF-16). Up to 1,000 rows at a time; **Download a template** has the
   layout. You see every row first, with its line in the file and what's
   wrong with any of them, which app connection each
   cloud uses, any groups the import creates and who will see the new
   clients through a group. Nothing is added until you press **Import**.
   Clients already in Office Sentry are skipped, never changed.
2. **Send.** Each client's **Send link** page has its link, an email to paste and the consent pack PDF ([Sending the link to the client](onboarding-a-client.md#sending-the-link-to-the-client)). For a mail merge, **Consent links (CSV)** lists every client with
   something to approve (Office Sentry itself, or new permissions) with its contact and link. Tick clients and
   press **Mark as sent**.
3. **Follow.** The list shows each client's state. **Check consent now** checks the clients you tick straight
   away, rather than waiting for the next scheduled check:

| State | Meaning | What to do |
|---|---|---|
| Not sent | No link marked as sent yet. | Send the client their link, then press **Mark as sent**. |
| Sent | Waiting for the client's Global Administrator. Office Sentry signs in to check every hour, for 30 days. | Nothing. If you know the client has approved (through GDAP, say), press **Check now** on the client's page rather than wait for the next check. |
| Approved, confirming | Someone came back from the consent page through the client's link; Office Sentry is signing in to confirm, every 2 minutes for an hour, then every 30 minutes for 7 days (with Microsoft's reason while that fails). | Usually nothing. If Microsoft's reason doesn't go away, fix what it says, then press **Check now**. |
| Consented | Office Sentry signs in, and the first collection is queued. Global Reader is read by the first collection. | Make sure the client assigns Global Reader. |
| Global Reader missing | Consented, but the app doesn't hold Global Reader, so mailbox reports can't be collected. | The client assigns it ([Assign Global Reader](onboarding-a-client.md#3-assign-global-reader-for-mailbox-data)). |
| New permissions to approve | Connected, but a newer release asks for new read-only permissions the client hasn't approved. Everything else keeps working. | Send the client the link from the client's *What's new* page and press **Mark as sent** ([Re-consent when permissions change](client-connection.md#re-consent-when-permissions-change)). |
| New permissions sent | Waiting for the client to approve the new permissions. Or the client came back from Microsoft's page but they're still not granted, usually because your app registration doesn't ask for them yet. | Wait. If the client has already approved, check your app registration asks for them (*Settings → App connection* offers **Update the app** when it doesn't), then send the link again. |
| Approved, re-checking | The client came back from Microsoft's page, and Office Sentry is reading which permissions the tenant now grants. | Nothing: reload the page in a minute. |
| Connected | Consent and Global Reader in place, and no new permissions to approve. | Nothing. |

The **Audit log** column says whether the client's Microsoft 365 audit log is recording, read from
Exchange Online with each collection (`Get-AdminAuditLogConfig`, under Global Reader). **Off** means
nobody can search who deleted or shared files, opened someone else's mailbox or created an inbox rule: the
client's admin turns it on in Microsoft Purview (*Audit*, then *Start recording user and admin activity*),
and the check *The Microsoft 365 audit log is on* stays failed until they do. **Not known yet** means
it hasn't been read: the client isn't connected, has no Exchange Online, the app doesn't hold Global Reader, or
Exchange didn't answer.

While the [audit log add-on](audit-log-addon.md) is switched on, the column also says where each client has got
with it (*Not asked*, *Sent*, *Approved, confirming* while Office Sentry hasn't signed in to confirm the approval
yet, *Approved*, *On* or *Off*), linking to the client's **Audit log add-on** page once the client has
consented. The add-on reads the audit log, so it has nothing to read while the log is off.

Imported clients are ordinary clients: people whose role covers every client
(Administrators and Team leaders) see them; everyone else only once they're
given access, one by one or through a group (someone given a group sees the
imported clients in it).

### Adding clients from Partner Center (GDAP)

If you're a Microsoft partner with GDAP relationships, Office Sentry can read your customer list so you don't
type any tenant IDs. *Onboarding → Add from Partner Center* (or *Use GDAP? Add from Partner Center* on *Add
client*):

1. **Sign in to Microsoft** with your own partner account, in your MSP's tenant: someone who sees your GDAP
   relationships in Partner Center, such as an Admin agent. It's the same device sign-in as *Settings → App
   connection*: Office Sentry shows a code, and you enter it on Microsoft's page. The first time, Microsoft may
   ask a Global Administrator of your tenant to let *Microsoft Graph Command Line Tools* (Microsoft's own app)
   read your GDAP relationships for you.
2. **Tick the customers to add.** Office Sentry lists every customer you have a GDAP relationship with: its
   name and tenant ID, the relationship's status and end date, and **who approves** Office Sentry for it:
   *You can* when an active relationship includes Privileged Role Administrator or Global Administrator,
   otherwise *The client*. Customers with an active relationship start ticked. Customers already in Office
   Sentry are listed apart (also ones you added by a domain, which Office Sentry looks up), and a customer with
   the same name as a client added by a domain is left unticked with a note, in case it's the same one. You
   can put the new clients in client groups as you add them.
3. **Add the ticked customers.** They're added like a CSV import, with their tenant IDs, in the cloud you
   signed in to. Office Sentry then opens the **Approve** page for them (below): you approve the ones your GDAP
   roles allow one after another, and send the others' Global Administrators their links.

What Office Sentry asks for and keeps:

- One delegated, read-only permission, `DelegatedAdminRelationship.Read.All`, used once in your own tenant to
  read `tenantRelationships/delegatedAdminRelationships` from Microsoft Graph. It isn't added to Office
  Sentry's app, so no client is asked to approve anything new.
- The access token is never stored, and no refresh token is asked for. The list it read (names, tenant IDs,
  relationship status, end date and whether you can approve) is kept with your sign-in until you press
  *Forget this list*, or for a day. *Read the list again* signs in again for a fresh one.
- Nothing is read from, or changed in, any customer's tenant, and Office Sentry never calls Partner Center's
  own API.

If your Conditional Access blocks device sign-in, export the list instead: in Partner Center, *Customers →
Export customers*, then *Import from CSV* with the file as it is. Office Sentry reads its *Company name* and
*Microsoft ID* columns.

### Approving several clients yourself

When you can approve Office Sentry for clients yourself, as a Global Administrator of each or because your GDAP
roles there include Privileged Role Administrator, tick them in the Onboarding list and press **Approve them
myself**. Adding customers from Partner Center opens the same page with the ones you just added. It lists up to 50
clients and where each one has got:

- **Approve for** *client* opens Microsoft's consent page for the next client, in the same tab. Sign in, accept,
  and Microsoft sends you straight back. Office Sentry records the consent as in [Get admin
  consent](onboarding-a-client.md#2-get-admin-consent), and after one that worked it opens the next client's page by itself five
  seconds later, unless you press **Stop**. After one that didn't, it says why and waits for you. **Skip this
  one** moves on without it, and each client also has its own **Approve** button.
- A customer on your Partner Center list whose active GDAP roles don't include Privileged Role Administrator (or
  Global Administrator) has no button, since Microsoft would refuse: **Send link** is for sending its Global
  Administrator their link. For clients not on the list, Office Sentry can't tell, so it offers the button.
- **Global Reader**: each approved client has a link to its own Microsoft Entra admin centre and the steps
  (*Roles and admins → Global Reader → Add assignments*, then the app). Privileged Role Administrator can assign
  it through GDAP too.
- **Check again** signs in to each client: it confirms approvals given another way, and reads whether the app
  now holds Global Reader.

Each consent link works once, for an hour, in the browser that opened it, as on the client's own page. Reload
the page for fresh links.

## How GDAP approval works

What Microsoft documents means for Office Sentry (its own words are quoted under this list):

- **Cloud Application Administrator or Application Administrator isn't
  enough** for Office Sentry, although the GDAP FAQ names them: Office Sentry
  asks for Microsoft Graph application permissions, and Entra only lets
  Privileged Role Administrator or Global Administrator approve those.
- **Partner Center's consent API doesn't help**: it grants delegated (app +
  user) permissions, and Microsoft says explicit application-only consent
  through it "isn't supported for third-party application developers who use
  GDAP". Office Sentry never calls Partner Center.
- A technician holding only Global Reader or Security Reader through GDAP
  can get "No Access" on *Roles and admins* in a tenant with PIM turned on
  (a known GDAP issue), so they can't assign Global Reader either.
- The consent appears in the client's audit log under the technician's
  partner account, which is the traceability GDAP is meant to give the
  client. Tell the client before you approve on their behalf.

<details><summary>Microsoft's own words on GDAP and consent</summary>

| Microsoft says | Source |
|---|---|
| An app with application-only permissions "must be manually consented to, either by the partner or customer ... using tenant-wide admin consent URL." | [GDAP FAQ](https://learn.microsoft.com/en-us/partner-center/customers/gdap-faq), "What action must a partner perform moving from DAP to GDAP regarding consent?" |
| "If you have the Global Administrator role in a customer's tenant, you can consent to the app yourself", with the URL `https://login.microsoftonline.com/{customertenant}.onmicrosoft.com/adminconsent?client_id={appid}`. | [Migrate your CPV/CSP applications to GDAP](https://learn.microsoft.com/en-us/partner-center/developer/gdap-and-secure-application-model), "Manually requesting app consent" |
| Privileged Role Administrator can grant consent "for apps requesting any permission, for any API"; Cloud Application Administrator and Application Administrator can't for "Microsoft Graph app roles (application permissions)". | [Grant tenant-wide admin consent](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent), "Prerequisites" |
| "All Microsoft Entra tasks are supported" through GDAP except a short list; the only application items on it are consenting "inline with sign-in" and enterprise app "User settings". | [Workloads supported by GDAP](https://learn.microsoft.com/en-us/partner-center/customers/gdap-supported-workloads), "Microsoft Entra ID tasks" |
| Adding someone to a directory role needs Privileged Role Administrator. | [Least-privileged GDAP roles by task](https://learn.microsoft.com/en-us/partner-center/customers/gdap-least-privileged-roles-by-task) |

</details>

Office Sentry hasn't been tried against a live GDAP relationship yet (its
test tenant has none). It doesn't need to know how consent was given: the
[sign-in check](#import-and-follow) records it either way. If you try it, press **Check now** on the client's **Send link** page
(or tick the client in the Onboarding list and press **Check consent now**), then reload the page after a minute:
the client shows *Consented* once Office Sentry has signed in.
