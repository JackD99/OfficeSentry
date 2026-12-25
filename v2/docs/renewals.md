<!-- since 2.19.0 -->
# Renewals to prepare

When a client's licences renew, you have a few days to get the number right. After that they pay for it until the next renewal. **Renewals to prepare** gives you one page for each renewal in the next 90 days: what's renewing and when, how many aren't used, who could move to a cheaper licence, who was given or lost one lately, and how many we'd suggest renewing, with what that costs.

It's for your team. Prices, costs and the suggestion never reach a client: not in the client portal, not in a report, an email, the API or an AI assistant. The one thing made for the client is a one-page PDF with the numbers and reasons, and no prices. It needs no new permission from your clients, and it changes nothing at Microsoft or your distributor.

## Every client at once

Press **Prepare renewals** on the Clients page, or search for *Renewals to prepare*. Everything one client has that renews on the same day is one renewal. What has already lapsed comes first, then the soonest.

- **To prepare** and **Prepared** show how far you've got.
- **Date not known** lists licences Microsoft gives no renewal date for, or gives one that has passed.
- **Renewals not known** lists clients whose subscriptions haven't been read or were refused, with the reason.
- Trials and free licences aren't listed, and nor are paused clients.

## Prepare one

1. Open the client. If it has more than one renewal, choose the date at the top.
2. Check **How many to renew**. Each licence shows how many there are, how many aren't used, the number suggested, and what it costs a month now and would cost.
3. Change any number you don't agree with and say why. Your client reads the reason, so anything that looks like an amount of money in it is refused. Not every price can be told from a count of people, so read the page before you send it.
4. Press **Save these numbers**.
5. Press **PDF for the client to approve**, and send it. It has space for a name, a signature and a date.

**Forget these and go back to the suggestion** removes what was saved. If the licences or the suggestion change after you save, the page says what changed, so an old number doesn't go out.

## How the suggestion is worked out

It's the licences in use:

- the ones assigned,
- less those on accounts blocked from sign-in,
- less those on accounts nobody has signed in to for 90 days,
- less what the client's other subscriptions for the same licence cover.

These are the same numbers as **Licence waste**. If a licence renews on two dates, the spare ones come off the first renewal only, so they're never taken off twice. When more are in use than the client has, it suggests more.

**People who could move to a cheaper licence** come from **Licence right-sizing**. The suggestion doesn't count on them moving, because you need to ask them first. **Start from the numbers with those moves** takes them into account, and adds the cheaper licences to buy.

## When something isn't known

- **No price.** A licence without one shows *Not priced*. It's left out of the cost, and the page names it. Add it under **Settings → Licence prices**.
- **No date.** The page says so, and the PDF says *Date to be confirmed*.
- **No count.** If Microsoft doesn't say how many are assigned, there's no suggestion. You can still type a number.
- **No sign-in dates.** They need Entra ID P1. Without it, unused accounts can't be found, so only blocked ones are taken off.
- **Old numbers.** The page says when licences or accounts were last read more than a week ago.

Microsoft doesn't say whether a subscription renews by itself, how long for, or at what price. Check that where you buy it. Licences can be taken off within 7 days of renewing. After that they can only be added until the next renewal.

## Who can use it

It uses the same two capabilities as [Seats to bill](seats-to-bill.md). *Seats to bill*, with the client's tenant and licence reports, opens it. *Agree seats and record months* saves numbers. Administrator, Team leader and Account manager have both to start with, and no client role can be given either. The PDF needs *Download files* too. The activity log says who saved a renewal and which date it was for, not the numbers.
<!-- /since -->
