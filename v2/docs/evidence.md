# Evidence for insurers, auditors and certifications

Office Sentry fills in what it can of the forms and schemes your clients are asked about, from their own Microsoft 365. You
write the rest once, and can share a pack with an auditor.

## Packs and schemes

Open a client's **Reports → Questionnaires and evidence**. Each pack downloads as PDF, Word, text, XLSX and CSV.

- **Cyber Essentials** and **CE Plus**: every control, what the assessor tests, and the answers for the IASME portal (Danzell set, by
  question number).
- **Cyber insurance proposal** and **supplier security questionnaire**: the answers in each form's wording, with text to copy and the
  Microsoft 365 data and date behind each.
- **IASME Cyber Assurance**, **ISO/IEC 27001 Annex A**, **UK GDPR**, **CIS Microsoft 365 benchmark**, **NIST CSF 2.0**, **SOC 2**,
  the **Essential Eight** and the **HIPAA Security Rule**. What Microsoft 365 can't show, such as training and incident plans, has text to
  complete.
- **Microsoft's security baseline**, [below](#microsofts-security-baseline).

Packs for other countries are behind a link at the end.

| Verdict | What it means |
|---|---|
| **Pass** | Every check it rests on has passed, on data read in full and in the last 8 days |
| **Partly** | A gap on a few accounts, or a check couldn't run. The page says which |
| **Fail** | There's a gap |
| **Not collected** | For a certification: something it rests on couldn't be read |
| **Your evidence**, or **Your input** | Microsoft 365 can't answer it, so it's yours to complete |

- A service the client doesn't have, such as SharePoint, doesn't count against it. Devices are different: with no company
  computers in Intune, nobody has checked that they're encrypted, so it's never a Pass.
- **Updates:** those still waiting are listed, but 14 days is never judged. Office Sentry can't see when one was installed.
- **In place all year** shows that the Conditional Access policies a scheme rests on were on through the last 12 months, when each was
  off, and how many days were read.
- **An earlier day** is judged with the risks accepted on that day.
- **Change any answer** with a note. It then fills every form and scheme for that client.

### Microsoft's security baseline

The settings Microsoft recommends for every plan, which it calls Baseline Security Mode. Office Sentry reads 16 of the 46 and shows
each as Met, Partly met or Not met. The rest are always listed under **Settings not read**, with where to check each, and never
count as met.

**Who would be affected** says who would notice if you switched a setting on, where the data shows it. Names show only to people who
can open the report they come from, and never in the API or a shared link. Office Sentry can't switch anything on.

## Standard answers

Insurance and supplier forms ask about things Microsoft 365 can't show: backups, remote access, your incident plan. If you
look after those for a client, the answer is usually the same as for the last one. Write it once, choose the clients it's
true for, and their forms open with it already in place.

### Write a standard answer

1. Open **Settings → Standard answers**.
2. Choose a question, such as backups, and pick **Write the answer**. The words to start from have gaps in `[brackets]`: fill in the ones that are the same for everyone. Any you leave are marked on each form.
3. Under **Clients it's true for**, tick the clients. Nobody is ticked for you.
4. If it's true for everyone you take on, tick **Use it for them too** under **Clients you add later**. A new client's forms then open with it.
5. Choose **Save answer**.

Write about your own service and never name a client: every client you tick gets the same words, and so does whoever reads their form.

You need to be staff who see every client, with permission to work on findings and open security reports. Settings lists the page for people who may also change settings; anyone else who can write standard answers reaches it from a client's form.

### When it's different for one client

Open that client's form and choose **Change it for** that client **only**. Their own answer comes before the standard one from then on, and changing the standard answer later doesn't touch it. Choose **Use the standard answer** there to go back to it.

If a standard answer isn't true for a client at all, untick them. The form asks for an answer again.

To see all of one client's answers at once, open the client, then **Settings → Standard answers**. It shows which answers are its own, which are your standard ones, and which nobody has written yet. You can write, change or clear any of them there, or choose **Don't use the standard answer here**. Only someone who can write standard answers can start using one for a client. You don't need to open a form first.

### Which answer a form uses

The first of these it has:

1. The answer saved for that client.
2. What the client's Microsoft 365 data shows.
3. Your standard answer, if the client is ticked.
4. None. The question is marked **Your input**.

When the data argues against a standard answer, the form doesn't use it, and asks for one that explains what was found.

An answer saved for one client is never used for another.

### Who said it, and when

Each answer your team wrote says who wrote it, when, and who last confirmed it. A standard answer says that it is one. Downloads, and what a client or auditor opens, have the same line with your company's name (under **Settings → Branding**) in place of the person's.

### Answers over a year old

- **A standard answer** stops being used a year after it was written or last confirmed. The form is back to **Your input** until somebody who writes standard answers confirms it.
- **An answer saved for one client** stays on the form, marked as not checked for over a year, on the page and in downloads.

Read it, then choose **It's still right**, or change it. Confirming a standard answer confirms it for every client it's used for.

If someone else changed an answer while you were reading it, yours isn't saved over theirs: the page says so and shows you the new one.

### Good to know about standard answers

- Forms and downloads you already made keep the words they had. A form you open or download now has today's answer, also when you pick an earlier day.
- Deleting a standard answer leaves the answers saved for single clients alone.
- The activity log has who wrote, confirmed or deleted a standard answer and which clients were ticked or unticked, never the words themselves.

## Auditor links

Give an auditor or insurer one client's evidence pack without making them an account. The link opens that pack, as it was when you shared it, and nothing else. It stops by itself after 30 days at most, and you can revoke it sooner.

### Turn auditor links on

Auditor links are off until an administrator turns them on: open **Settings → Auditor links** and choose **Turn auditor links on**. The same page lists every client's links. Turning them off stops them all at once; ones that haven't expired work again if you turn it back on, so revoke any you no longer trust.

To keep one client out, open that client's **Settings → Defaults and overrides** and leave it out of auditor links. No new link can be made for it, and the ones it has stop until you put it back.

Several clients that need the same can get it from their client group instead: [Settings for a group of clients](client-overrides.md#settings-for-a-group-of-clients).

### Share a pack

1. Open the client's **Reports → Questionnaires and evidence** and the scheme you want, such as Cyber Essentials.
2. Read the pack through first: the person you share it with sees every verdict, gap and answer in it, with the names of accounts and policies behind them and of whoever on your team set an answer.
3. Choose **Share with an auditor**, say who it's for and pick 7, 14 or 30 days.
4. Copy the link and send it to them. It's shown once and isn't kept, so if it gets lost, revoke it and make another. Refreshing the page doesn't make a second link.

You need to be staff who can open the client's security findings and download reports. Client accounts can't make links.

### What they see

The page carries your branding and says who it was shared with and until when. It has the whole pack and buttons to download it as a PDF, Word, Excel, CSV or text file. There's no menu and no way from it into the portal, even for someone who is signed in.

Microsoft's security baseline leaves out who each setting would affect, with their names. The settings Office Sentry can't read are still listed.

It's a copy, not a live page. Collections, answers and branding you change later don't reach it, and it never has the suggestions an answer replaced, "data changed" hints or notes for your team. The same files go in the client's **Report history**, marked *Shared with a link*, so you keep exactly what you gave out. A client's own people see them there only when their portal shows that scheme.

An auditor gets the full pack, even when the client's own copy leaves out answers because nobody has [chosen the reports behind them](client-portal.md) for its portal. The Share page tells you when that's so. Until those reports are chosen, the client's people don't see the auditor's files in Report history, including files you shared before 2.14. Nothing is deleted: your team still sees them and can send one.

### Keep track of links

The Share page lists the client's links: who each is for, when it ends, and how often, when and from which address it was last opened. The activity log has who made and revoked each one, and its opens, counted by address and hour. Opening it from a mail filter that checks links counts too.

A link also stops when:

- the person who made it is disabled or deleted, or can no longer open or download that client's evidence. The list then says **Stopped**; someone else can make a new one
- the client is archived or deleted
- auditor links are turned off.

Whatever the reason, the page says only that the link doesn't work. An address that opens 20 links that don't work within 15 minutes is refused any more of them for a while. Links that work still open there.

### Good to know about auditor links

- If you [keep the portal off the internet](deploy/private.md), an auditor can't open the link unless you let these links through. Send them the PDF instead.
- Anyone who has the link can open it. Send it the way you'd send the report itself.
- Revoking stops the link, not files already downloaded.
- The portal's address has to be reachable from where the auditor is. If yours is only on your own network or a VPN, send the PDF instead.
- The link's address is its key. Office Sentry leaves it out of its own logs and the support package, and tells browsers not to pass it on and search engines not to list it. A proxy or firewall in front of it can still log the address. The included Caddy keeps no access log, but when it can't reach the portal, for example while it restarts, it writes the full address of the failed request to its own log. So treat those logs as private until the link ends.
