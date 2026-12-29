# Sending reports to clients

The monthly review, checking it before it goes, and everything Office Sentry emails. What the PDFs look like is in
[Report PDFs, covers and wording](report-covers.md), and reports you design yourself are in [Custom reports](custom-reports.md).

Set up *Settings → Email delivery* first. Office Sentry sends over SMTP, or from a mailbox in your own Microsoft 365 through a
separate app that can only send. Your company's name goes under *Settings → Branding*: a client's first report waits until it's
there.

## The monthly review

The **Monthly Security & Licensing Review** opens with what needs a decision: up to three points in the client's words, each with why
it matters and what you're asking. Then come the key figures with their 4-week change, what was found and fixed, and an appendix with
the detail. The *Summary PDF* is the first two pages on their own.

A client's **first report** is a starting point: where things stand, the three things to do first and when you plan to do them. The second
shows what has improved. The first one waits until the first collection has finished, and then goes by itself, once.

## Send it every month

A **report plan** (*Reviews → Report plans*, for people who manage settings) is one recipe for many clients: which reports, the day
and hour, and the subject and message with `{client}` and `{month}`.

- It sends by itself, or waits for approval.
- It emails the client's contacts, or only publishes to the client portal.
- *To send* and *Report plans* show which clients have no monthly report, or nobody to send it to, with a fix for each.

## Check reviews before they go

*Planning → To send → Reviews* lists every client on a plan for the month as Draft, In review, Approved or Sent. Its first line says
how many still need a look, or when the next one goes. It flags new critical findings, data more than 36 hours old, checks that couldn't run
and nobody to email.

1. **Clear the easy ones.** *Nothing new* filters to the clients with nothing new or worse since their last report, and a button
   ticks them all so you can approve them together. A client's first report is always approved on its own page.
2. **Open the others.** A review is one short page: what's changed, what the client will read, what they won't see, who gets it
   and when. *Next client* opens the next one.
3. **Add your words.** *Evidence and wording* has the commentary, *What we recommend next* and a note on each failing check, for the
   client or for staff only. *What happened* has the month's changes in sentences: *Add* puts one in your commentary, and *Copy for an
   email* copies them all.
4. **Decide what the client won't see.** If a critical or high problem isn't in their copy, choose **Put it in this review**, or
   **Leave it out** and say why. The month can't be approved until you do. The reason is for your team only.
5. **Approve.** The files are made once, kept in the client's report history and emailed. Approving again re-issues them, with a
   reason, as the next version.

**Not sure about something?** Ask a colleague from the review. The question waits on their *My work*, and the answer comes back.

**Nothing goes out that changed after you looked.** If the findings, the plan, who it goes to or your team's notes changed after you
opened the page, approving sends nothing and says so.

**The client is told that something was left out.** Their copy then says: *This copy doesn't list everything we found. Ask us, and
we'll go through the rest with you.* It never says what. The verdict is never *In good shape* if what's left out is more serious than
anything in the copy, and leaving something out doesn't improve their grade.

A check you leave out is also left out of that client's Findings and What changed pages, their lists of people, mailboxes, groups
and sites, and their downloads, for the month. The same facts can still show in detail reports and evidence packs, which follow the
data.

Clients never see the queue, the reviewers or staff-only notes. Every note says *Staff only* or *Visible to client* beside it.

<!-- since 2.32.0 -->
**A client sees the last review you approved.** When a plan waits for approval, the client's home page, their monthly
review and its downloads stay on the last approved review until you approve the next one, whatever has been read since. A
scheduled email that has the review in it waits as well, and *Delivery history* says so. Your team always sees the review
as it is now, with a line saying what the client sees. More in
[When a client sees a review](client-portal.md#when-a-client-sees-a-review).
<!-- /since -->

## Other emails to a client

A client's *Emails* tab sends any mix of reports, weekly, monthly or quarterly, at a time in the schedule's own timezone. Data
that's too old is collected again first.

- **Saved views** too. The email follows the view: save it again under the same name, and the next email sends it as it is then.
- **Only when there's something new**: the email goes when a row is on the list that wasn't there at the last check, such as a new
  guest, and names it. When something couldn't be read, nothing is called new and nothing is lost.
- **Email this**, on every report and on Findings, sends it once. You see the email and open the files first, and exactly
  those are sent. It warns you if it names people, or if the client can't open the report in their portal.
- **Send now** opens a preview: who it goes to, the email and each file.

Every file a client was sent is kept as it was sent, in their **Report history**.

## Emails for your team

- **Digest**: every client in one email, worst first, opening with what's new.
- **Coming up**: the [same list](daily-work.md#coming-up), every week.
- **Today's list**, every weekday morning. Monday's covers the weekend.
- **Alert emails** when a collection finds something new and critical, or high, for one client or all of them. A client's first
  collection never sends one.

## Who gets it

The client's contacts get the email, and your team gets a hidden copy.

**Who may get an email is checked each time it goes.** An address that belongs to a disabled or deleted account, or to one that
can't open everything the email sends, is left out, and the delivery history says who and why. An address with no account, such as a
shared mailbox, still gets it. *To send* and *Today* list who is left out: give them access, remove the address, or keep sending.

**Check for leavers by hand too.** An address with no account can't be checked, so take it off the contacts yourself.

*Planning → To send* lists everything that goes out, for every client and your team. *Stop* holds a client's reports or alerts
until somebody presses *Start*.

## When an email fails

It's tried again after 5 minutes, 30 minutes and 2 hours, and *Delivery history* has a Retry button. No email goes twice by itself.
When Office Sentry stopped, or the mail server didn't answer, just as one was handed over, the history says *Not confirmed*: check
whether it arrived, and press Retry if it didn't. For a monthly review, press **It arrived** or **Send again**.
