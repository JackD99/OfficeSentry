# Azure

For a client who also has Azure, Office Sentry can report on their subscriptions. It's off for every client until you switch it on for one, and a client without it sees no difference.

> **New.** The Azure reports are built from Microsoft's documentation and tested against a stand-in for Azure, not a real one yet. Compare the first reports with the client's own Azure portal, and [tell us](getting-help.md) about anything that doesn't match. [What hasn't been tried](#what-hasnt-been-tried-on-a-real-azure) is listed below.

It adds three reports:

- **Azure on a page**: the subscriptions, what's in them, spending against budgets, ways to spend less, and services Microsoft is retiring that the client still uses.
- **Azure backup and updates**: every server, whether Azure Backup is really backing it up, which updates are waiting, and whether an attacker could delete the backups.
- **Azure security and access**: who can change things and how they got that, what anyone on the internet can reach, and what Defender for Cloud recommends.

<!-- since 2.14.0 -->
Two checks go with them, on Findings and in alerts: *Every Azure server is backed up*, and *No Azure server has remote control or a database open to the internet*. What they find the first time is listed without alerting anyone; after that a new one is news. A server in a subscription that couldn't be read keeps the findings it had. So does one in a subscription Azure no longer lists, since Azure answers the same whether it was deleted or Office Sentry's role was taken away. If it was deleted, switch Azure off and on again for the client to clear them.
<!-- /since -->

*Leavers, fully closed* also shows roles in Azure still on a blocked account, and *Microsoft deadlines* has the Azure services being retired. The leaver checklist on a person's page, and its PDF, list the Azure roles they hold as well. Anyone with the *People* permission for the client sees those, even if they can't open *Azure security and access*.

## Switch it on

Open the client, then **Settings → Azure**, and press **Switch on**. You need to be able to manage the client, and the client has to be connected already.

Then the client gives Office Sentry's app Azure's own **Reader** role. There's nothing new to approve in Microsoft 365. The page has the steps, and an email with them to send.

For every subscription at once, a Global Administrator of the client:

1. Signs in at [portal.azure.com](https://portal.azure.com) and opens **Microsoft Entra ID → Manage → Properties**. Under **Access management for Azure resources** they choose **Yes**, save, then sign out and in again.
2. Searches for **Management groups** and opens the one at the top, usually called *Tenant Root Group*.
3. Opens **Access control (IAM)** and chooses **Add → Add role assignment**.
4. Chooses the role **Reader**, then under **Members** selects the Office Sentry app by name.
5. Presses **Review + assign**.
6. As the same person, goes back to the setting in step 1, chooses **No** and saves. It gives control of every subscription, which nobody should keep.

For one subscription only, its Owner opens **Subscriptions**, the subscription, and does steps 3 to 5 there.

Office Sentry looks every hour for 30 days, and **Check now** looks straight away. Once it sees a subscription it reads everything for the first time, and after that every night with the rest.

If the client gives a role that can change things, such as Contributor, the client's Azure page and the security report both say so. Ask them to take it away and leave Reader. That's only seen when the role was given to the app itself: one that comes through a group the app is in isn't noticed, so ask the client not to add the app to groups.

## What it reads

The names and settings of subscriptions, servers, disks, addresses, network rules and backup vaults, the roles people hold, budgets, and what Azure Advisor and Defender for Cloud suggest.

It never reads what's stored: files, databases, disks, backups, keys or passwords. Reader keeps nearly all of that shut as well, but not quite: anyone with it can see a password typed into an ordinary setting, such as a deployment's, and a few kinds of read-only key. Office Sentry asks for neither.

It can't change anything. Every request to Azure is a GET, to an address on a fixed list (`AZURE` in `officesentry/endpoints.py`), and only for the client's own subscriptions: one that belongs to another organisation is left out.

## What the reports can't see

- **Spending without a budget.** What a client has spent comes from the budgets they set in Azure. Set a monthly one on each subscription: it's free, and without it the report says *Not known*. Azure takes a while to work out what's been spent against a new budget. Until then the report shows the budget as *Not worked out yet*. It can run a day behind the bill. A client who buys Azure through a partner may see list prices, or nothing.
- **Cost by service.** Azure only gives that in answer to a kind of request Office Sentry doesn't send.
- **Backups made with another product.** Such a server shows as having no Azure Backup.
- **Updates on a server that never checks.** Turn on periodic assessment in Azure Update Manager. Until then the report says *Never checked*, not *Up to date*.
- **What's behind a load balancer, gateway or firewall**, and the firewall inside each server. The report says what the network rules let through to a server's own public address.
- **Databases, storage accounts and web apps open to the internet.** Only servers' addresses are looked at.
- **Every retirement.** Azure Advisor doesn't list them all.

When something couldn't be read, the report says *Not known* and names the subscription. It never shows as none.

## Switch it off

On the same page. Nothing more is read, and the Azure reports go from the client's pages. Tick **Also delete everything collected from their Azure** to delete it too; otherwise it's kept, and shows again if you switch it back on.

<!-- since 2.14.0 -->
Findings about their Azure close without counting as fixed. Deleting what was collected deletes those findings too, with their notes and accepted risks.
<!-- /since -->

The Reader role stays in the client's Azure until they remove it, under **Access control (IAM) → Role assignments** where they gave it. Deleting the Office Sentry app from their Microsoft 365 ends it too.

## If it says Waiting or Can't read

| What it says | What to do |
|---|---|
| Azure shows Office Sentry no subscriptions | The Reader role isn't there yet, or was given a moment ago. Check it was given to the app, not to a person, and wait a few minutes. |
| Only shows subscriptions that belong to another organisation | The role was given on a subscription the client manages for someone else. Give it on their own. |
| This client's directory has never used Azure | There's no Azure here to read. Switch it off. |
| Azure refused Office Sentry | The role was taken away. The last reports are kept. |

## What hasn't been tried on a real Azure

These follow Microsoft's documentation, and tests answer as it says Azure does. No real Azure has answered them yet:

- signing in to Azure with the app's certificate, and what Azure answers an app with no role
- a role given on the *Tenant Root Group* reaching every subscription
- each list the reports read, and the version of it Office Sentry asks for
- how Azure answers for a service the client has never used, or a directory without Entra ID P2
- budgets on a subscription bought through a partner
- the national clouds (US Government and China)
- how long a large Azure takes to read
