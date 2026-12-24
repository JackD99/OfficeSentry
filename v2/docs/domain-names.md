<!-- since 2.13.0 -->
# Domain names and renewals

When a client's domain name runs out, their email and website stop. Microsoft doesn't know when that is, but the registry the
name was registered with does, and most publish the date. Office Sentry can look it up for every client and tell you in time.

> **New.** Lookups were tried on real names while they were built, but haven't yet run on a server in everyday use. If a date
> doesn't match what the company the name is registered with says, or a report keeps saying *Couldn't check*, please
> [tell us](getting-help.md).

It's off until you turn it on, because it tells the registries which names you look after. It needs no Microsoft permission.

## Turn it on

1. Open **Settings → Domain lookups** (or go to `/admin/domain-lookups`). You need *Settings*, which only people who see every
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

## Where it shows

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

## What a registry learns

- **The domain name, your server's address and the time.** Never a client's name, or anything from Microsoft 365. The request
  doesn't say it comes from Office Sentry.
- **Which names one server asks about**, so it could work out which ones you look after.
- **Which names belong to the same client**, on the first night, because they're asked about together. After that each name has
  its own day of the week.

Only names Microsoft has verified as the client's are asked about, never a subdomain, and never the `onmicrosoft.com` one.

Each name is asked about once a week, and every night once it has 30 days left or when the last try failed. Contacts in an
answer are thrown away: Office Sentry keeps the dates, the company it's registered with, the name servers and the states that
change what to do.

## If your server's outbound traffic is limited

Allow HTTPS to the addresses listed on **Settings → Domain lookups**. They depend on your clients' names: `rdap.verisign.com`
for `.com` and `.net`, `rdap.nominet.uk` for `.uk`, `rdap.publicinterestregistry.org` for `.org`.

Behind a proxy (`HTTPS_PROXY`), the proxy is asked for the registry's IP address, not its name, so one that only allows named
sites will refuse. The report then says *Couldn't check*.

## Turn it off

Press **Turn domain lookups off** on the same page. Lookups stop at once, including any that are under way, and the report and
its lines in Coming up go away.

They also stop during a [lockdown](if-someone-gets-in.md#lockdown), and after a restore until you've finished the list it
gives you. Restoring a backup never turns on lookups that are off now, and a client you've left out since stays out. On a new,
empty server there's no "now" to go by: lookups are as they were in the backup, so check them before you finish the list.
<!-- /since -->
