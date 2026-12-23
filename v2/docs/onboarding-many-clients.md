# Adding many clients

Import your clients from a spreadsheet or pick them from Partner Center, then follow each one through approval on one
page: *Settings → Client settings → Onboarding*. Adding just one? Start with [Adding a client](onboarding-a-client.md).

You need to be allowed to manage clients. Administrators and Team leaders are.

## Import and follow

### 1. Import a spreadsheet

Press **Import from CSV**, then **Download a template**. Each row is one client:

| Column | What goes in it |
|---|---|
| `name` | The client's name, as it should read on reports |
| `tenant` | Their tenant ID, or any domain they use in Microsoft 365 |
| `group` (optional) | A client group. Separate several with `;`. Missing groups are created |
| `contact` (optional) | Who gets the consent link: `jane@contoso.com` or `Jane Smith <jane@contoso.com>`. They're also added to the client's email contacts |
| `cloud` (optional) | Leave empty for Commercial, or put GCC High, DoD or China |

You can import up to 1,000 rows at a time. Excel's *Save as CSV* and *Unicode Text* both work, and so does
PowerShell's `ConvertTo-Csv`.

Office Sentry shows you every row first, with anything that needs fixing, which app connection it will use and who
will be able to see the new clients. Nothing is added until you press **Import**. Clients you already have are skipped,
never changed.

Administrators and Team leaders see the new clients straight away. Anyone else sees them once you give them access,
or if they already have access to a group you imported into.

### 2. Send the links

Open each client's **Send link** page for their link, an email to copy and the consent pack PDF
([Sending the link to the client](onboarding-a-client.md#sending-the-link-to-the-client)). Then tick the clients in the
list and press **Mark as sent**.

Prefer a mail merge? **Consent links (CSV)** has every client with something to approve, their contact and their link.

### 3. Follow each client

Office Sentry checks for approval by itself. Tick clients and press **Check consent now** if you don't want to wait.

| State | What it means | What to do |
|---|---|---|
| Not sent | You haven't marked a link as sent. | Send it, then press **Mark as sent**. |
| Sent | Waiting for the client. Office Sentry checks every hour for 30 days. | Nothing. Press **Check now** if you know they've approved. |
| Approved, confirming | Someone came back from Microsoft's page. Office Sentry is signing in to make sure, every 2 minutes for an hour, then every 30 minutes for 7 days. | Usually nothing. If Microsoft's reason stays on the page, fix what it says and press **Check now**. |
| Consented | Office Sentry can sign in, and the first collection is queued. | Make sure the client assigns Global Reader. |
| Global Reader missing | Approved, but mailbox reports can't be collected yet. | [Assign Global Reader](onboarding-a-client.md#3-assign-global-reader-for-mailbox-data). |
| New permissions to approve | Connected, but a newer release asks for more read-only permissions. Everything else keeps working. | Send the link from the client's *What's new* page ([Approving new permissions](client-connection.md#re-consent-when-permissions-change)). |
| New permissions sent | Waiting for the client, or they came back and the permissions still aren't there. | Wait. If they have approved, your own app probably isn't asking for them yet: look for **Update the app** under *Settings → App connection*, then send the link again. |
| Approved, re-checking | Office Sentry is reading which permissions the client granted. | Reload the page in a minute. |
| Connected | All done. | Nothing. |

### The Audit log column

This says whether the client's Microsoft 365 audit log is recording.

- **Off** means nobody can look up who deleted or shared a file, opened someone else's mailbox or made an inbox rule.
  The client's admin turns it on in Microsoft Purview: *Audit*, then *Start recording user and admin activity*.
- **Not known yet** means Office Sentry hasn't been able to read it. The client may not be connected, may have no
  Exchange Online, or may not have assigned Global Reader.

If you use the [audit log add-on](audit-log-addon.md), the column also shows how far each client has got with it.

## Adding clients from Partner Center (GDAP)

If you're a Microsoft partner, Office Sentry can read your customer list, so there are no tenant IDs to type.

1. Press **Add from Partner Center** on the Onboarding page, then **Sign in to Microsoft**. Enter the code it shows on
   Microsoft's page.
2. Use your own partner account, one that can see your GDAP relationships, such as an Admin agent. The first time,
   Microsoft may ask a Global Administrator of your tenant to approve *Microsoft Graph Command Line Tools*, which is
   Microsoft's own app.
3. Tick the customers to add. Each one says who can approve it: **You can**, or **The client**. Customers you already
   have are listed separately. One with the same name as a client you added by domain is left unticked, in case it's the
   same one.
4. Press **Add the ticked customers**. Office Sentry opens the [Approve page](#approving-several-clients-yourself) for
   them.

What this reads and keeps:

- It uses one read-only permission, `DelegatedAdminRelationship.Read.All`, once, in **your** tenant. It isn't added to
  the app your clients approve, and nothing is read from or changed in their tenants.
- Your sign-in isn't stored. The customer list is kept for a day, or until you press **Forget this list**.

If your Conditional Access blocks signing in with a code, use *Customers → Export customers* in Partner Center and
import that file as it is.

## Approving several clients yourself

You can approve for a client if you're a Global Administrator there, or if your GDAP roles there include Privileged Role
Administrator. Tick those clients in the Onboarding list and press **Approve them myself**. It takes up to 50 at a time.

1. Press **Approve for** *client*, sign in and accept. Microsoft sends you straight back.
2. The next client's page opens after five seconds. Press **Stop** to pause, or **Skip this one** to move on.
3. If one doesn't work, Office Sentry says why and waits for you.
4. Assign Global Reader for each client. The page links to each one's Entra admin centre.
5. Press **Check again** to confirm approvals and Global Reader.

A client with no **Approve** button is one your GDAP roles don't cover. Send their Global Administrator the link
instead. Each link works once, for an hour, in the browser that opened it, so reload the page if they go stale.

## How GDAP approval works

Office Sentry hasn't been tried on a live GDAP relationship yet. This is what Microsoft documents, and what it means
here:

- **You need Privileged Role Administrator or Global Administrator.** Microsoft's GDAP FAQ also names Cloud Application
  Administrator and Application Administrator, but those can't approve the Microsoft Graph application permissions
  Office Sentry uses.
- **Partner Center's own consent API can't do this.** It doesn't cover apps like this one, so Office Sentry never calls
  it.
- **Global Reader or Security Reader alone isn't enough to assign roles.** In a tenant with Privileged Identity
  Management turned on, they can also show "No Access" on *Roles and admins*, which is a known GDAP issue.
- **The client can see it was you.** The approval is in their audit log under your partner account, so tell them first.

Office Sentry confirms approval by signing in, so it doesn't matter who gave it or how.

<details><summary>Microsoft's own words on GDAP and consent</summary>

| Microsoft says | Source |
|---|---|
| An app with application-only permissions "must be manually consented to, either by the partner or customer ... using tenant-wide admin consent URL." | [GDAP FAQ](https://learn.microsoft.com/en-us/partner-center/customers/gdap-faq), "What action must a partner perform moving from DAP to GDAP regarding consent?" |
| "If you have the Global Administrator role in a customer's tenant, you can consent to the app yourself", with the URL `https://login.microsoftonline.com/{customertenant}.onmicrosoft.com/adminconsent?client_id={appid}`. | [Migrate your CPV/CSP applications to GDAP](https://learn.microsoft.com/en-us/partner-center/developer/gdap-and-secure-application-model), "Manually requesting app consent" |
| Privileged Role Administrator can grant consent "for apps requesting any permission, for any API"; Cloud Application Administrator and Application Administrator can't for "Microsoft Graph app roles (application permissions)". | [Grant tenant-wide admin consent](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent), "Prerequisites" |
| "All Microsoft Entra tasks are supported" through GDAP except a short list; the only application items on it are consenting "inline with sign-in" and enterprise app "User settings". | [Workloads supported by GDAP](https://learn.microsoft.com/en-us/partner-center/customers/gdap-supported-workloads), "Microsoft Entra ID tasks" |
| Adding someone to a directory role needs Privileged Role Administrator. | [Least-privileged GDAP roles by task](https://learn.microsoft.com/en-us/partner-center/customers/gdap-least-privileged-roles-by-task) |

</details>
