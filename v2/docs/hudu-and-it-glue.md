# Hudu and IT Glue

Office Sentry can keep **one record per client in Hudu or IT Glue** that says how their Microsoft 365 is set up: tenant ID,
domains, licences and mail routing, and their admins and sign-in protection if you choose. An engineer finds it beside the
rest of that client's documentation, and nobody has to update it by hand.

It's off until you connect it, and then off for every client until you switch that client on, after seeing exactly what
their record will say.

> **New, and not yet tried on a real account.** It's built from the vendors' own API documentation and tested against
> stand-ins for both. Start with one client, look at its record there, and [tell us](getting-help.md) about anything that isn't
> right. [What hasn't been confirmed](#what-hasnt-been-confirmed) is listed below.

## Setting it up

You connect one of the two, not both. Everything here is under *Settings › Hudu and IT Glue*.

1. **Make an API key for Office Sentry**, and use it for nothing else.
   - **Hudu:** under *Admin › Basic Information › API Keys*. Leave password access, destructive actions and exports **off**,
     and allow only your Office Sentry server's IP address.
   - **IT Glue:** under *Admin › Settings › API Keys*, with **Password Access off**. IT Glue can't narrow a key any further, so
     this one could read and change the rest of your account. Office Sentry doesn't, but keep the key as safe as an
     administrator's password.
2. **Connect it.** Choose the tool, enter Hudu's address or where your IT Glue account is, paste the key and press *Save and
   check*. Office Sentry reads the names of your companies. It writes nothing. Every Administrator gets a security alert that
   it was connected.
3. **Make the record type.** Office Sentry keeps its records in a type of their own, called *Microsoft 365 (Office Sentry)*: an
   asset layout in Hudu, a flexible asset type in IT Glue. Press *Make it*. It changes none of yours. Office Sentry never
   deletes it, and Hudu doesn't let any API key do so.
4. **Choose what each record says**, under *What each record says*. Admins and sign-in protection are off at first, because
   together they tell a reader who to attack and how. Everyone who can open the company there can read the record, and that can
   include the client.
5. **Match clients to companies.** Where one company has the client's name, it's offered: tick it. Otherwise pick one
   from the list. If something looks odd, such as another name or a company another client uses, you're asked again. Matching
   sends nothing.
6. **Switch on one client.** Press *Preview* beside it, or open the client's *Settings › Hudu* (or *IT Glue*) page. It shows
   every row that will be sent. Read it, then press *Switch on*. It's written in the next few minutes.

**Hudu on your own network?** Office Sentry only calls public addresses unless the server's settings name the host:
see [A documentation tool or PSA on your own network](../DEPLOY.md#when-things-run).

## What a record says

| Part | What it has | At first |
|---|---|---|
| Tenant | Its name, tenant ID, default and first domain, country, cloud, directory sync, and what its licences include | On |
| Domains | Each domain, whether it's the default, how it signs in, what it's used for and where its mail goes | On |
| Licences | Each licence with how many are bought, assigned and available, its status, and when it renews or ends | On |
| Mail routing | Mail connectors, and the domains they're for | On |
| Admins | Each account with an admin role, and its roles | Off |
| Sign-in protection | Security defaults, the Conditional Access policies that are on, and the sign-in methods allowed | Off |

Every record also has a link to the client in Office Sentry, and *Last confirmed*: the date the oldest of its parts was
collected from Microsoft.

**Never sent:** passwords, keys, findings and what to do about them, prices, who has no MFA, which accounts are break-glass,
policies that are off or report-only, and that a policy leaves anyone out. A test compares two clients that differ only in
those things, and their records are the same.

**Names are sent as they are.** A policy called "Skip MFA for the CEO" says more than it should wherever it's shown. The
preview asks you to read the names first, and only somebody who can open every part of the record can switch it on.

<!-- since 2.31.0 -->
One client can have its own choice of what its record says. Open the client, then **Settings → Defaults and overrides** ([Defaults and overrides](client-overrides.md)).
<!-- /since -->

## What happens then

- **It's updated after each collection**, if something changed, and once a week to renew *Last confirmed*. A client that's
  paused or archived isn't updated, so its date shows how old the record is.
- **Each part is written as a table**, up to 200 rows. A longer one ends with how many more there are in Office Sentry.
- **If the tool doesn't answer**, nothing is lost: it's tried again later. If it refuses the key, everything stops until
  you've put it right, and the settings page says so.

### It only writes its own records

A record says *Kept by Office Sentry*, and has a reference that ties it to your install and that client. Before each write,
Office Sentry reads the record again. It writes only if the record is still of its own type, in the client's company, with its
reference, and says exactly what Office Sentry left there. It never deletes anything.

If somebody changed it, Office Sentry stops, shows *Needs you* and waits for you to choose:

| What happened there | What you can choose |
|---|---|
| Somebody edited it, or added to it | Replace it with Office Sentry's copy, leave it to them and make a new one, or look again once it's put right |
| It was archived, moved to another company, or its reference was taken out | Make a new one, or look again |
| It was deleted | Make a new one |
| The company has another name now | Say it's still the right one, or match the client to another |
| The company is gone or archived | Match the client to another, or look again |

*Replace it* covers what the record said when Office Sentry stopped. If somebody edits it again before it's replaced, you're
asked again.

Put your own notes in a record of your own, and they're never touched.

One moment can't be guarded: if somebody saves an edit in the second between Office Sentry's read and its write, the edit is
overwritten. Neither tool's API has a way to prevent that. Both keep earlier versions of a record, so it can be brought back.

### A client matched to the wrong company

Correct the match. Office Sentry **empties the record in the wrong company first**, title and link included, and then makes a
new one in the right company. It asks no more about it, because one client's details in another's documentation is the worse
problem. If somebody edited the record in between, it isn't touched: it's listed under *Old records* with a warning that it
still holds a client's details, for you to put right by hand.

It also stays under *Old records* if it can't be found there any more, because the key may just not be allowed to see that
company now. Look in the tool: if the record is there, empty it by hand or let the key see the company again. Then take it off
the list.

From Office Sentry 2.14, matching the client to that company again later uses the record that was emptied there instead of
making another. It only does so for the same client, and only if nobody has changed or archived the record since.

An emptied record's **earlier versions stay in the tool's history**, where anyone who can open the company may read them. To
remove them, delete the record there.

### A client that's unmatched, switched off or removed

- **Not matched to a company:** nothing is sent.
- **Switched off, unmatched or deleted from Office Sentry:** the last copy stays, marked *No longer updated by Office Sentry since*
  and the date. Tick *Empty it* to take the details out instead. [Offboarding a client](offboarding-a-client.md) asks the same.
- **You remove the connection, or move to another address:** the key and every match are forgotten, and the records stay as
  they are. To have them marked or emptied, switch the clients off first. **Then revoke the key in the tool too**: removing it
  here doesn't.

### After a restore

- **You restored because something was lost, or undid a restore:** today's connection, matches and records are kept.
- **You restored after a break-in:** the connection and matches are the backup's. A client that was matched to another company, or
  switched off, just before the restore is off, and its page says what both were. Check the match, then switch it on again.
  Records that were still to be emptied stay under *Old records*, and each waits until you press *Try again*. That's not so if
  the backup has another connection, or none: look through the tool you had connected yourself.

## When it doesn't work

| What you see | What to do |
|---|---|
| *refused the API key (HTTP 401)* or *(HTTP 403)* | Check that the key is active, what it may do, and whether it only works from some IP addresses |
| *resolves to an internal address* | It's on your own network: name its host in the server's settings, as above |
| *has no valid certificate* | Office Sentry only connects over https with a certificate it trusts |
| *answered, but this key sees no companies* | The key is limited to some companies, or to none |
| *already has an asset layout called …, but not as Office Sentry makes it* | Somebody changed the type, or made one with that name. Rename it there, then make a new one here |
| *took the record, but … didn't read back as sent* | The tool works differently from its documentation. Please [report it](getting-help.md) |
| Everything stopped after *Something's wrong* was pressed, or a restore | Nothing is sent during a lockdown, or until you've confirmed a restore |

## What it calls

Only the address you entered, or IT Glue's own for your region, and only these. Anything else is refused before it's sent.

| Hudu | IT Glue | Why |
|---|---|---|
| `GET /api/v1/companies` and `/companies/{id}` | `GET /organizations` and `/organizations/{id}` | Their names, to match clients and to check the name before each write |
| `GET /api/v1/asset_layouts` | `GET /flexible_asset_types` and `/flexible_asset_types/{id}` | Finds Office Sentry's record type |
| `POST /api/v1/asset_layouts` | `POST /flexible_asset_types` | Makes it, once, when you press *Make it* |
| `GET /api/v1/assets` | `GET /flexible_assets` and `/flexible_assets/{id}` | Reads Office Sentry's own records |
| `POST /api/v1/companies/{id}/assets` | `POST /flexible_assets` | Makes a client's record |
| `PUT /api/v1/companies/{id}/assets/{id}` | `PATCH /flexible_assets/{id}` | Updates it |

## What's kept, and who sees it

- **The API key** is encrypted so that only the background worker can open it ([Keys and where they live](keys.md)). It's tied
  to its address: change the address and you enter the key again. It's never shown again and never in the support package.
- **The names and IDs of your companies**, each client's match, and which record is theirs.
- **In the activity log:** every connection, match and switch, each record made, and each one that stopped. A
  [support package](getting-help.md) leaves out the companies' names, the address, and what the tool said when it refused something.

The pages need *Manage settings*, which only counts for someone who sees every client. Changes to the connection, the matches,
what's sent and which clients are on ask for your password again.

## What hasn't been confirmed

Nobody has run this against a real Hudu or IT Glue yet. These are the points their documentation leaves open:

- **Hudu:** the names its API expects for a record's fields. Hudu's API description and its own client library differ, and
  Office Sentry follows the library. It reads each record back after writing, so a wrong guess stops everything with a message
  instead of leaving empty records.
- **Hudu:** whether archived records and companies are listed as its documentation says.
- **Hudu:** whether an update leaves a field that somebody added to the type as it was. Office Sentry stops if such a field
  has anything in it.
- **IT Glue:** how it writes the names of the type's fields. A difference stops it when the type is checked.
- **Both:** how they tidy the HTML of a table, how long a text box may be, and how many requests a minute they allow. Office
  Sentry keeps well under the figures that are quoted.
- **Both:** the menu names above, which can differ between versions.
