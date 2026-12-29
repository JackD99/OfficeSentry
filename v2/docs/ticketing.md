# Ticketing

Get a ticket in your PSA for the Office Sentry alerts you choose, in the client's own company. New findings, risky changes and
failing collections then land in the queue your technicians already work from. It works with
[Autotask](#autotask-psa), [ConnectWise](#connectwise-psa) and [HaloPSA](#halopsa).

It's off until you connect one, under **Settings → Ticketing**. It works with or without [Teams, Slack or webhook
alerts](alerts.md): each alert goes to every place that's set up.

## Which alerts make a ticket

**Settings → Alerts** decides which alerts exist at all. Your PSA's own page picks which of them make a ticket, and the least severe new
finding that does. Alerts from the [audit log](audit-log-addon.md) can too: tick *Files and mailbox alerts from the audit log*.

One client can have its own ticket fields, priorities, due time and ticket text (and its own queue in Autotask, though not its own
board in ConnectWise). Open the client, then **Settings → Defaults and overrides** ([Defaults and overrides](client-overrides.md)).

## What happens

- **One ticket per alert.** All of a client's new findings from one collection go in one ticket, and so do the risky changes. The
  title only says whose it is and how many ("Contoso: 3 new findings"). What was found is listed inside, with a link back. Choose *Only
  the title and the link* if you'd rather that nothing about the findings leaves Office Sentry.
- **The priority follows the severity.** A ticket takes the worst of its findings or changes. A failing collection is medium.
  Problems with Office Sentry are high, and an expired certificate is critical.
- **One ticket per problem, not one a day.** When a problem clears, Office Sentry adds a note saying so and leaves closing the
  ticket to you. For a failing collection, that needs *A failing collection works again* ticked under **Settings → Alerts**. If the
  problem comes back later, it's a new ticket.
- **Tried again if your PSA doesn't answer**: after 5 minutes, 30 minutes, 2 hours and 8 hours. A ticket it refused, because a field
  is missing say, isn't. The error shows on the settings page, with *Try again* for once you've fixed it.
- **A lost answer doesn't make two tickets.** Each ticket carries a reference of its own, which is looked for before the ticket is
  sent again. When that can't be checked, it isn't sent again, and the page says so.

## Matching clients to companies

A ticket in the wrong company shows one client's problems to another, so Office Sentry never decides a match by itself.

- A company with a fitting name is offered beside an empty box. It counts once you tick it and save.
- If the names differ, or the company already belongs to another client, you're asked again before it's saved.
- Before each ticket, the company is looked up again. If it was deleted, made inactive or renamed since, the ticket waits, marked
  *Waiting for you*, until you confirm the match or pick another. It never goes elsewhere instead.
- If you correct a match, the tickets already made in the old company are listed with links, and left as they are. Nothing more about
  what was found goes there.
- A client you haven't matched files its tickets in your own company, or gets none, as you choose. Problems with Office Sentry
  itself go to your own company.
- A client that you rename later is pointed out with *Not the same name*, once. Tick it if the match is still right.

## A PSA on your own network

Its address is refused until you name it on the server, in `OFFICESENTRY_PRIVATE_SERVICES`
([When things run](../DEPLOY.md#when-things-run)). It still needs a valid certificate.

## What's kept, and who sees it

- **The keys** are encrypted, never shown again after saving, and never in the activity log or the support package. ConnectWise's
  and HaloPSA's can only be opened by the background worker and are tied to the address: a new address needs them again. *Remove the
  connection* deletes them here. Delete them in your PSA as well.
- **Your company list** (IDs and names) and each client's match.
- **A record of each ticket**, for 400 days: when, which client, the ticket as sent, and its number or the error. Deleting a client deletes
  its match and its records. The tickets themselves stay in your PSA.
- **In the activity log:** every ticket created or failed, and each change to the settings or a match.

Office Sentry only ever adds tickets and notes, in your own PSA. It never changes, closes or deletes anything there. A
[lockdown](if-someone-gets-in.md#lockdown) stops all of it. The settings pages need *Settings*, for someone who sees every client.

## Autotask PSA

### Set up Autotask

1. **Add an API user in Autotask.** In *Admin → Account Settings & Users → Resources/Users*, choose *New API User* (not a
   normal resource: an API user doesn't take a licence).
   - Security level: **API User (system)**.
   - *API Tracking Identifier*: *Integration vendor: Custom (Internal Integration)*. Copy the identifier it shows.
   - Set a secret, and copy that too.
2. **Connect it.** In Office Sentry, open *Settings → Autotask PSA*, enter the API user's user name, its secret and the
   tracking identifier, and save. Office Sentry then reads your active companies and the choices for a ticket.
3. **Choose the ticket defaults.** Your default status is picked for you, and a priority for each severity where yours are
   called Critical, High, Medium and Low. A queue, a ticket type (*Alert* suits) and a source (*Monitoring Alert*, if you
   have one) are optional. Without them the ticket category decides. If your category needs a due date, give one in hours.
4. **Match clients to companies.** Under *Clients and their companies*, tick the ones that are right, pick the rest, and press
   *Save matches* ([how matching works](#matching-clients-to-companies)).
5. **Test it.** *Create a test ticket* makes one in your own company, so you see straight away whether Autotask accepts
   your choices.
6. **Tick *Create tickets* and save.**

**Added a company or a queue in Autotask later?** Press *Check connection* to read them again.

**Changing the API user?** No tickets are created until you say whether it's still the same Autotask, because in another one the
same numbers are other companies. If the new user is in another Autotask zone, the matches are forgotten without asking.

### When Autotask doesn't take a ticket

| What you see | What to do |
|---|---|
| *Autotask doesn't know that user name* | Enter the API user's user name exactly as Autotask shows it (it looks like an email address) |
| *Autotask refused the API user (HTTP 401)* | Check the secret and the tracking identifier, and that the user is active and an API user |
| *Autotask didn't let the API user do this (HTTP 403)* | Give the API user the API User (system) security level |
| *Missing Required Field: dueDateTime* (or another field) | Your ticket category needs it: set *Due in*, or the queue, then *Try again* |
| *Autotask's limit on requests was reached (HTTP 429)* | Another integration is using your database's hourly limit; the ticket is tried again later |
| *Not the same name* | The client's Autotask company is called something else, and nobody has said that it's right. Tick it and save, or choose another |
| *Couldn't look for a ticket an earlier try made* | Look in Autotask whether the ticket is there. If it isn't, *Try again* |
| *Waiting for you* | The client's company was renamed or made inactive in Autotask. Confirm the match or choose another |
| No ticket for a client | Check which alerts make a ticket and the severity, that the alert is on under *Settings → Alerts*, and whether clients without a company get tickets |

### What it sends to Autotask

**It only ever creates tickets and notes, in your own Autotask.** Nothing is changed, closed or deleted there, and nothing
about Autotask reaches a client's Microsoft 365.

Every request goes to Autotask's own servers (`webservices*.autotask.net`), with the API user's name, secret and tracking
identifier in the request headers:

| Call | What it does |
|---|---|
| `GET /atservicesrest/v1.0/zoneInformation?user=…` | Finds which Autotask zone your database is in. Needs no sign-in |
| `GET /v1.0/Tickets/entityInformation/fields` | The choices for a ticket's status, priority, queue, type and source |
| `GET /v1.0/TicketNotes/entityInformation/fields` | The choices for a note's type and who sees it |
| `GET /v1.0/Companies/query` | Your active companies: their IDs, names and types, nothing else. Before a ticket, only the one it's for |
| `GET /v1.0/Tickets/query` | Looks for a ticket by its reference, before sending it again |
| `POST /v1.0/Tickets` | Creates a ticket for an alert, or the test ticket |
| `GET /v1.0/Tickets/{id}` | Reads the new ticket's number (T20261024.0001) to show beside it |
| `POST /v1.0/TicketNotes` | Adds a note to a ticket when its problem clears |

Autotask allows 10,000 requests an hour for your whole database. Office Sentry makes a handful per alert.

## ConnectWise PSA

> **New, and not yet tried on a real account.** It's built from ConnectWise's own API definition, version 2026.11, and
> tested against a stand-in made from it. Start with a test ticket, and please
> [tell us](https://github.com/JackD99/OfficeSentry/issues) how it goes. [What we couldn't confirm](#what-we-couldnt-confirm-with-connectwise)
> is listed below.

Every Administrator is told when somebody connects it.

### Set up ConnectWise

1. **Make a security role for it** in *System → Security Roles*, with only these permissions:

   | Module | Permission | Level |
   |---|---|---|
   | Companies | Company Maintenance | Inquire: All |
   | Service Desk | Service Tickets | Add: All, Inquire: All |
   | System | Table Setup | Inquire: All, customised to allow only Service Board, Priority and Source |

2. **Add an API member** in *System → Members → API Members* with that role. On its *API Keys* tab, make a key and copy both
   halves. The private key is shown once.
3. **Get a client ID**, which ConnectWise wants from everything that uses its API. It's free: sign in at
   [developer.connectwise.com](https://developer.connectwise.com/ClientID) and register an integration for your own use.
4. **Connect it.** In Office Sentry, open *Settings → ConnectWise PSA* and enter:
   - **Address**: `api-na.myconnectwise.net` in North America, `api-eu` in Europe, `api-au` in Australia. If you run
     ConnectWise yourself, enter your server's address.
   - **Company**: the one you type to sign in to ConnectWise.
   - The **public key**, **private key** and **client ID**.

   Save, and Office Sentry reads your companies, boards, priorities and sources.
5. **Choose the ticket defaults.** Pick a service board and save. Its statuses, types and teams are read then. Use a board that
   your clients can't see in the portal, if you can. Pick your own company too, for problems with Office Sentry itself.
6. **Match clients to companies**, as described [above](#matching-clients-to-companies).
7. **Create a test ticket.** Look at it in ConnectWise, and if your clients have a portal, check what they'd see.
8. **Tick *Create tickets* and save.**

### What a ConnectWise ticket says

What was found goes in the ticket's **internal analysis**,
never in its discussion, which is what clients see. No contact is set and nobody is emailed. The note added when a
problem clears is internal analysis too.

### When ConnectWise doesn't take a ticket

| What you see | What to do |
|---|---|
| *ConnectWise refused the API member (HTTP 401)* | Check the company, both keys and the client ID |
| *ConnectWise didn't let the API member do this (HTTP 403)* | Compare its security role with step 1 |
| *ConnectWise's API wasn't found at that address (HTTP 404)* | Check the address. In the cloud it starts with `api-` |
| *HTTP 400*, and a field that's required | Your board needs it: choose a type, status or team, then *Try again* |
| *Waiting for you* | The client's company was renamed, deleted or taken off. Confirm the match or choose another |
| *Couldn't look for a ticket an earlier try made* | Look in ConnectWise whether the ticket is there. If it isn't, *Try again* |

### What it sends to ConnectWise

It adds tickets and notes in your own ConnectWise. It never changes, closes or deletes anything there. Only these requests
can be made, with only these fields. Anything else is refused before it's sent.

| Call | What it does |
|---|---|
| `GET company/companies` | Your companies' IDs and names |
| `GET service/boards`, and a board's `statuses`, `types` and `teams` | The choices for a ticket |
| `GET service/priorities`, `GET service/sources` | The same |
| `GET service/tickets` | Looks for a ticket by its reference, before sending it again |
| `POST service/tickets` | Adds a ticket |
| `POST service/tickets/{id}/notes` | Adds an internal note to a ticket Office Sentry made |

### What we couldn't confirm with ConnectWise

ConnectWise's documentation doesn't say, and we had no account to look:

- Whether internal analysis is hidden from clients in every portal and every setup. A board they can't see is safest.
- Which status a ticket gets when you leave it to ConnectWise.
- Whether the *Add* level is enough for the note on a ticket.
- Whether tickets can be searched by external reference on every version. If not, a lost answer leaves the ticket
  for you to look at, and never makes two.
- How many requests ConnectWise allows. A refusal for that reason is tried again later.
- That the link beside a ticket opens it on servers you run yourself.

## HaloPSA

> **New, and not yet tried on a real account.** It's built from Halo's own API documentation, as it was in December 2026, and
> tested against a stand-in made from it. Start with a test ticket, and please
> [tell us](https://github.com/JackD99/OfficeSentry/issues) how it goes. [What we couldn't confirm](#what-we-couldnt-confirm-with-halopsa)
> is listed below.

Every Administrator is told when somebody connects it.

### Set up HaloPSA

1. **Make a role for it** in HaloPSA that can see your clients and add tickets, and no more. The application signs in as
   this role, so what the role can't do, a stolen key can't do either.
2. **Add an API application** in *Configuration → Integrations → Halo API → View Applications → New*:
   - Authentication method: **Client ID and Secret (Services)**. Copy both. The secret is shown once.
   - Agent to log in as: *Application identity*, with that role.
   - Permissions: `read:tickets`, `edit:tickets` and `read:customers`. Leave `all` off.
3. **Connect it.** In Office Sentry, open *Settings → HaloPSA* and enter the address you open HaloPSA at, the client ID and the
   client secret. Enter a tenant only if HaloPSA shows one beside its API details. Save, and Office Sentry reads your clients and the
   choices for a ticket.
4. **Choose the ticket defaults**: a ticket type, and a status and team if you want them. Pick your own company among
   the clients too, for problems with Office Sentry itself.
5. **Match clients**, as described [above](#matching-clients-to-companies).
6. **Create a test ticket.** Look at it in HaloPSA, and check what a client would see in the self-service portal.
7. **Tick *Create tickets* and save.**

### What a HaloPSA ticket says

HaloPSA's documentation has no way to hide a ticket's own text from the client. So the ticket only has a title that counts ("Contoso: 3 new
findings"), one neutral sentence and a link. What was found goes in a **private note** on it, hidden from the client. No
acknowledgement or email is sent.

If only the note fails, only the note is tried again.

### When HaloPSA doesn't take a ticket

| What you see | What to do |
|---|---|
| *HaloPSA refused the API application* | Check the client ID and secret, that the application is active, and its three permissions |
| *HaloPSA didn't let the API application read or add … (HTTP 403)* | Check its permissions, and what its role can see |
| *HaloPSA wasn't found at that address (HTTP 404)* | Enter the address you open HaloPSA at, without anything after it |
| *HTTP 400*, and a field that's required | The ticket type needs it: choose another type or a status, then *Try again* |
| *Waiting for you* | The client was renamed, deleted or made inactive in HaloPSA. Confirm the match or choose another |
| *Without its details* | The ticket is there, and its private note isn't. It's tried again, or press *Try again* |

### What it sends to HaloPSA

It adds tickets and notes in your own HaloPSA. **HaloPSA has no permission for adding tickets without being able to change
them**, so `edit:tickets` allows more than Office Sentry does. Office Sentry has a fixed list of the requests it may make and the
fields in them, and anything else is refused before it's sent. That list has no field that names an existing ticket or note to
change, and none that changes a status.

| Call | What it does |
|---|---|
| `POST /auth/token` | Signs in, asking for those three permissions only |
| `GET /api/Client`, `GET /api/Client/{id}` | Your clients' IDs and names |
| `GET /api/TicketType`, `Priority`, `Status`, `Team` | The choices for a ticket |
| `GET /api/Tickets` | Looks for a ticket by its reference, before sending it again |
| `GET /api/Actions` | Looks for the private note on a ticket Office Sentry made, before sending it again |
| `POST /api/Tickets` | Adds a ticket |
| `POST /api/Actions` | Adds a private note to a ticket Office Sentry made |

The access token is never stored.

### What we couldn't confirm with HaloPSA

Halo's documentation doesn't say, and we had no account to look:

- Whether those three permissions are enough to read ticket types, priorities, statuses and teams.
- Whether tickets can be searched by their third-party ID, and whether the answer includes it. If not, a lost answer leaves the
  ticket for you to look at, and never makes two.
- Whether clients can see a ticket's text in every setup. That's why what was found isn't in it.
- That the link beside a ticket opens it on every installation.
- HaloPSA on your own server with a separate address for signing in isn't supported.
