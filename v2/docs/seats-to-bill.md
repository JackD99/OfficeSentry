# Seats to bill

If you charge by the person or the computer, **Seats to bill** in the menu says how many each client has this month, beside the number you agreed with them. It names everyone who counts and everyone who doesn't, with the reason, so you can check a number before you bill it and explain it afterwards.

It's for your team. Your clients never see it: not in the client portal, not in a report or an email. It doesn't send bills and it doesn't change anything in Autotask or in Microsoft 365. It needs no new permission from your clients.

## Every client at once

**Seats to bill** in the menu lists your clients, the ones with more than you agreed first. For each it shows the count, the number agreed, how many were added and how many have gone since last month, and what it comes to at the price you agreed.

- Choose a month at the top. This month is as things are now. An earlier one is as things stood at its end.
- **XLSX** and **CSV** have every client with the agreed numbers and prices. They're for your team, not for a client.
- Paused clients are left out.

## One client

Open a client from that list, or **Seats to bill** on the client's Reports tab. Below the figures are:

- **Changed since** last month: who was added, who no longer counts, and why.
- **People counted** and **People left out**, then the same for computers, and for shared mailboxes if you charge for them. Everyone is in one of the two lists.

The **PDF**, **XLSX** and **CSV** on this page have the count and the names without the numbers or prices you agreed, and without your notes. You can send them to the client.

## Say what you agreed

On the client's page, under **What's agreed**, enter the number of people and computers in your contract, the price for each a month if you want amounts, and the month it starts. When the contract changes, enter the new numbers from the month they start. Earlier months keep the numbers they had.

## Choose what counts

**Settings → What counts as a seat** has the rules for all clients. As Office Sentry comes:

| | Counted | Left out |
|---|---|---|
| People | Anyone who can sign in and has a paid licence | Guests and members from another organisation, people blocked from signing in, the accounts behind shared mailboxes, rooms and equipment, service accounts, anyone with no licence or only free ones |
| Computers | Windows, Mac and Linux computers in Entra ID or Intune | Servers, personal computers, disabled ones, and ones not seen for 90 days. Phones and tablets never count |
| Shared mailboxes | Not charged for, unless you turn it on | Rooms and equipment |

You can count anyone who can sign in, licence or not, count only computers in Intune, change the number of days, count any of the kinds that are left out, and list the starts of names that aren't people, such as *scanner* or *reception*. A client's file gives your rules in words, so clients can read those too.

One client can have rules of its own: on its page, **Change the rules for this client**. Anything you leave the same as all clients follows that when it changes.

<!-- since 2.32.0 -->
Several clients that need the same can get it from their client group instead: [Settings for a group of clients](client-overrides.md#settings-for-a-group-of-clients).
<!-- /since -->

**One account or computer:** press **Change** beside it on the client's page to always count it or never count it, whatever the rules say, with a note of why.

Two things to know:

- Service, directory sync and emergency accounts are found by their names, such as *svc-backup* or *breakglass*. Check that nobody under **Service accounts** is a person.
- Microsoft lists some computers more than once, for example after one is set up again. Records with the same Windows name, or the same serial number, count as one computer. The others are listed as *Another record of the same computer*.

## When a number isn't known

A bill shouldn't rest on half an answer. A count shows **Not known**, with the reason, when what it's made of:

- failed to collect, was cut short or came back empty;
- is missing a part Microsoft refused, such as the computers in Intune;
- is more than a week old.

It then says what the last complete count was and when. It never shows a lower number because something is missing. Fix the client's connection or collect again, and the count comes back. The amount for the client waits too, because a total without one of its lines would be too low.

For a month that's over, the last complete collection of its final week is used, and the page says from which day.

## Keep a month as you billed it

Press **Record** on the client's page, or tick clients in the list and press **Record the ticked clients**. The figures, the names, the rules and the agreed numbers are kept as they are then, and nothing that happens later changes them. Next month is compared with what you recorded.

- If the count or the agreed number changed since you opened the page, nothing is recorded and you're asked to look again.
- If a number isn't known, the client's page can still record the month, with that line as *not known*. The list can't.
- If you change what's agreed for a month after recording it, the page says so and compares the recorded count with what's agreed now. The recorded month itself stays as it was.
- To correct a recorded month, press **Count it again**, then record it again and say why. Both versions stay.

The names in recorded months are kept for 25 months, then only the figures. Change that under **Settings → Data retention**, for all clients or one.

## Who can see it

| To | You need | Who has it to start with |
|---|---|---|
| Open Seats to bill | *Seats to bill* on that client | Administrator, Team leader, Account manager |
| Download it | *Seats to bill* and *Download files* | The same |
| Enter what's agreed, record a month, change a client's rules | *Agree seats and record months* on that client | The same |
| Change the rules for all clients | *Settings* | Administrator |

A client role can't be given either. A role you had changed before the update keeps what you chose, so add them under **Settings → Roles** if you want them.

The activity log notes who changed an agreed number, a rule or an account, and who recorded a month. It says what was changed, not the number or the price. Deleting a client clears the names from its lines. API tokens, AI assistants and the support package never include agreed numbers or prices.
