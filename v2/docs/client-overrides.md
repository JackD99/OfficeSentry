# Defaults and overrides

Most settings under **Settings** apply to all clients. When one client needs something else, give it its own value and leave the rest on the default.

Open the client, then **Settings → Defaults and overrides**. Each setting shows the value this client has, whether that's the **Default** or for **This client only**, and what all clients get. **Change for this client** gives it its own value. **Use the default** puts it back.

A setting you haven't changed for a client keeps following the default, so a later change to the default reaches it. One you have changed stays as it is. The page for all clients lists the clients that differ.

<!-- since 2.31.0 -->
To go straight there, open the page for all clients, choose a client under **Make an exception for** and press **Open**.
<!-- /since -->

## What can differ

| Setting | For all clients, on | Notes |
|---|---|---|
| What its people can see | Client portal | Set on the client's own **Client portal** page. A client group can have a choice too ([Client portal](client-portal.md)) |
| Who its people contact | Branding | Name, email and phone go together, so a client never sees half of each |
| How long its history is kept | Data retention | Every period except run logs and the activity log |
| Which new findings and changes send an alert | Alerts | Where alerts go is the same for all clients |
| Which new findings make a ticket | Autotask PSA | Shown once Autotask tickets are on |
| Which new findings make a ticket in ConnectWise or HaloPSA | ConnectWise PSA, HaloPSA | Shown once its tickets are on |
| What counts as a seat | What counts as a seat | Set on the client's own **Seats to bill** page ([Seats to bill](seats-to-bill.md)) |
| How often it's read | Data collection | Whether its security data is read through the day as well ([How often clients are read](how-often-clients-are-read.md)) |
| Its answers on insurance and supplier forms | Standard answers | Set on the client's own **Standard answers** page ([Standard answers](standard-answers.md)) <!-- since 2.31.0 --> |
| Alerts when its data can't be read, when that works again and when its report is ready | Alerts | Also when its files and mailbox alerts go out, and whether its changes are emailed to your team contacts too <!-- since 2.31.0 --> |
| Which alerts make a ticket, its priority, where it goes, when it's due and what it says | Autotask PSA, ConnectWise PSA, HaloPSA | The ConnectWise board is the same for all clients. If your PSA no longer offers a choice, the client goes back to the default <!-- since 2.31.0 --> |
| Price of a new laptop, and how old one is when it's replaced | Licence prices | For its laptop replacement plan and year plan <!-- since 2.31.0 --> |
| Whether phone numbers show in full | Data retention | In its reports, emailed copies and search <!-- since 2.31.0 --> |
| What its record in Hudu or IT Glue says | Hudu and IT Glue | Shown once one is connected <!-- since 2.31.0 --> |
| Whether auditor links can be used | Auditor links | A client can only be left out. That stops the links it already has <!-- since 2.31.0 --> |
| Licence margin | Licence prices | The same margin that page shows |
| Whether its domain names are looked up | Domain lookups | A client can only be left out ([Domain names](domain-names.md)) |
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
| Change what its people can see | *Manage clients* and *Security findings and reviews* on that client |

Every change is in the activity log, with the client, the setting and its new value. For the contact it says which lines were filled in, not whose details they are.
