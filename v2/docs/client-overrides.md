# Defaults and overrides

Most settings under **Settings** apply to all clients. When one client needs something else, give it its own value and leave the rest on the default.

Open the client, then **Settings → Defaults and overrides**. Each setting shows the value this client has, whether that's the **Default** or for **This client only**, and what all clients get. **Change for this client** gives it its own value. **Use the default** puts it back.

A setting you haven't changed for a client keeps following the default, so a later change to the default reaches it. One you have changed stays as it is. The page for all clients lists the clients that differ.

To go straight there, open the page for all clients, choose a client under **Make an exception for** and press **Open**.

<!-- since 2.32.0 -->
## Settings for a group of clients

When several clients need the same exception, set it once for their client group instead of on each client. Open **Settings → Client groups**, choose the group and press **Settings for this group**. The page works like a client's own: **Change for this group**, and **Use the default** to put it back.

A client can get a value from three places. The first one that has a value is used:

1. its own value
2. its groups
3. the setting for all clients

This is worked out for each setting by itself, so a client can take its retention from one group and its alerts from another. On the client's page, **From** and the group's name mark a value that comes from a group. **Follow** and the group's name put a client with its own value back on the group's.

### When two groups disagree

The group higher in your order comes first. **Which group comes first** on **Settings → Client groups** shows the order once two groups have settings, and **Move up** changes it. A group joins at the bottom with its first setting, so a new one never overrules a group you already use. The client's page also names the group that lost and what it says.

### What a group can set

Everything in the table below, except:

- the letter, logo and wording on reports, answers on forms and AI assistants, which are set for each client
- what clients' people can see, which has its own choice for a group on **Settings → Client portal**

A group can also leave its clients out of auditor links or domain lookups. To put one of them back in, use **Change for this client** on that client's page.

### Before it saves

Adding a client to a group, taking one out, deleting a group and changing the order can all change what clients get. Office Sentry lists each setting that would change and for which clients, and any history that would be deleted, before it saves. A new client added straight into a group starts with that group's settings.

<!-- /since -->
## What can differ

| Setting | For all clients, on | Notes |
|---|---|---|
| What its people can see | Client portal | Set on the client's own **Client portal** page. A client group can have a choice too ([Client portal](client-portal.md)) |
| Who its people contact | Branding | Name, email and phone go together, so a client never sees half of each |
| The letter, logo and wording on its reports | Report covers and wording | Set on a page of its own ([Report covers and wording](report-covers.md)) |
| How long its history is kept | Data retention | Every period except run logs and the activity log |
| Which new findings and changes send an alert | Alerts | Where alerts go is the same for all clients |
| Which new findings make a ticket | Autotask PSA | Shown once Autotask tickets are on |
| Which new findings make a ticket in ConnectWise or HaloPSA | ConnectWise PSA, HaloPSA | Shown once its tickets are on |
| What counts as a seat | What counts as a seat | Set on the client's own **Seats to bill** page ([Seats to bill](seats-and-renewals.md#seats-to-bill)) |
| How often it's read | Data collection | Whether its security data is read through the day as well ([How often clients are read](reading-microsoft-365.md#how-often-clients-are-read)) |
| Its answers on insurance and supplier forms | Standard answers | Set on the client's own **Standard answers** page ([Standard answers](evidence.md#standard-answers)) |
| Alerts when its data can't be read, when that works again and when its report is ready | Alerts | Also when its files and mailbox alerts go out, and whether its changes are emailed to your team contacts too |
| Which alerts make a ticket, its priority, where it goes, when it's due and what it says | Autotask PSA, ConnectWise PSA, HaloPSA | The ConnectWise board is the same for all clients. If your PSA no longer offers a choice, the client goes back to the default |
| Price of a new laptop, and how old one is when it's replaced | Licence prices | For its laptop replacement plan and year plan |
| Whether phone numbers show in full | Data retention | In its reports, emailed copies and search |
| What its record in Hudu or IT Glue says | Hudu and IT Glue | Shown once one is connected |
| Whether auditor links can be used | Auditor links | A client can only be left out. That stops the links it already has |
| Licence margin | Licence prices | The same margin that page shows |
| Whether its domain names are looked up | Domain lookups | A client can only be left out ([Domain names](reading-microsoft-365.md#domain-names-and-renewals)) |
| Whether AI assistants may read it | API | Every client has its own answer, so there's no default to go back to. Set on the client's **Manage** page ([AI assistants](mcp.md)) |

The activity log stays the same for all clients because it's the record of who opened each client's data. Your name, logo and colours, email delivery, sign-in rules and the collection schedule belong to you rather than to a client, so they have no override. Report schedules, email alerts and contacts are already set per client.

## Keeping less history

A shorter period deletes data. Before it saves, Office Sentry shows what would go: how much, from before which date, and what you lose by it. Nothing is saved until you press **Save and delete older history**. The same happens when going back to a shorter default, and when you shorten the default for all clients.

The data goes at the next daily clean-up, within a day. Changing the setting back before then keeps it. After that it can only come back from a backup, and backups made earlier hold it until newer ones replace them.

## Who can change it

| To | You need |
|---|---|
| Open the page | *Manage clients* on that client |
| Change a setting on it | *Manage clients* on that client, and *Settings* |
| Open or change a group's settings, or the order of groups | An account that sees every client, with *Manage clients*. To change anything, *Settings* too, and for what counts as a seat, *Agree seats and record months* | <!-- since 2.32.0 -->
| Change what its people can see | *Manage clients* and *Security findings and reviews* on that client |

Every change is in the activity log, with the client, the setting and its new value. For the contact it says which lines were filled in, not whose details they are.
