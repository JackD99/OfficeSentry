# Auditor links

Give an auditor or insurer one client's evidence pack without making them an account. The link opens that pack, as it was when you shared it, and nothing else. It stops by itself after 30 days at most, and you can revoke it sooner.

## Turn it on

Auditor links are off until an administrator turns them on: open **Settings → Auditor links** and choose **Turn auditor links on**. The same page lists every client's links. Turning them off stops them all at once; ones that haven't expired work again if you turn it back on, so revoke any you no longer trust.

To keep one client out, open that client's **Settings → Defaults and overrides** and leave it out of auditor links. No new link can be made for it, and the ones it has stop until you put it back.

<!-- since 2.32.0 -->
Several clients that need the same can get it from their client group instead: [Settings for a group of clients](client-overrides.md#settings-for-a-group-of-clients).
<!-- /since -->

## Share a pack

1. Open the client's **Reports → Questionnaires and evidence** and the scheme you want, such as Cyber Essentials.
2. Read the pack through first: the person you share it with sees every verdict, gap and answer in it, with the names of accounts and policies behind them and of whoever on your team set an answer.
3. Choose **Share with an auditor**, say who it's for and pick 7, 14 or 30 days.
4. Copy the link and send it to them. It's shown once and isn't kept, so if it gets lost, revoke it and make another. Refreshing the page doesn't make a second link.

You need to be staff who can open the client's security findings and download reports. Client accounts can't make links.

## What they see

The page carries your branding and says who it was shared with and until when. It has the whole pack and buttons to download it as a PDF, Word, Excel, CSV or text file. There's no menu and no way from it into the portal, even for someone who is signed in.

Microsoft's security baseline leaves out who each setting would affect, with their names. The settings Office Sentry can't read are still listed.

It's a copy, not a live page. Collections, answers and branding you change later don't reach it, and it never has the suggestions an answer replaced, "data changed" hints or notes for your team. The same files go in the client's **Report history**, marked *Shared with a link*, so you keep exactly what you gave out. A client's own people see them there only when their portal shows that scheme.

An auditor gets the full pack, even when the client's own copy leaves out answers because nobody has [chosen the reports behind them](client-portal.md) for its portal. The Share page tells you when that's so. Until those reports are chosen, the client's people don't see the auditor's files in Report history, including files you shared before 2.14. Nothing is deleted: your team still sees them and can send one.

## Keep track

The Share page lists the client's links: who each is for, when it ends, and how often, when and from which address it was last opened. The activity log has who made and revoked each one, and its opens, counted by address and hour. Opening it from a mail filter that checks links counts too.

A link also stops when:

- the person who made it is disabled or deleted, or can no longer open or download that client's evidence. The list then says **Stopped**; someone else can make a new one
- the client is archived or deleted
- auditor links are turned off.

Whatever the reason, the page says only that the link doesn't work. An address that opens 20 links that don't work within 15 minutes is refused any more of them for a while. Links that work still open there.

## Good to know

- If you [keep the portal off the internet](deploy/private.md), an auditor can't open the link unless you let these links through. Send them the PDF instead.
- Anyone who has the link can open it. Send it the way you'd send the report itself.
- Revoking stops the link, not files already downloaded.
- The portal's address has to be reachable from where the auditor is. If yours is only on your own network or a VPN, send the PDF instead.
- The link's address is its key. Office Sentry leaves it out of its own logs and the support package, and tells browsers not to pass it on and search engines not to list it. A proxy or firewall in front of it can still log the address. The included Caddy keeps no access log, but when it can't reach the portal, for example while it restarts, it writes the full address of the failed request to its own log. So treat those logs as private until the link ends.
