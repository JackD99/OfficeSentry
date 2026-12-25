# Client sign-in with Microsoft

Let people at your clients see their reports by signing in with their own work account, under their own company's MFA.
You don't give them a password, and there are no guest accounts in your tenant.

> **Each person only sees their own company.** Office Sentry lets them in only from their own company's tenant, and only
> if you've added them.

<!-- since 2.21.0 -->
> **Your clients have to be able to open the portal.** If you [keep it off the internet](deploy/private.md), they can't. Email
> them their reports instead.
<!-- /since -->

## Setting it up

Set up [staff sign-in](staff-sign-in.md) first, because this uses the same app. Then open **Settings → Microsoft
sign-in** and find *Your clients' people*:

1. Press **Sign in to Microsoft** and sign in as a Global Administrator or Application Administrator of your own tenant.
   Office Sentry changes one setting, so the sign-in app accepts accounts from other organisations.
2. Press **Turn on client sign-in**.
3. [Add each client's people](#adding-a-clients-people).

Your team signs in as before. If one of them is ever treated as a client, the sign-in page offers **Sign in with
Microsoft as staff**.

<details><summary>Changing the app by hand, and what step 1 asks for</summary>

Step 1 asks Microsoft for `Application.ReadWrite.All`, uses it once and keeps nothing. To do it yourself in the Entra
admin centre: *App registrations → Office Sentry sign-in → Authentication → Supported account types*, choose *Accounts in
any organizational directory (Any Microsoft Entra ID tenant - Multitenant)*, save, then press **I've changed it** on the
page.

</details>

## Adding a client's people

1. Open the client, then **Settings → Client sign-in**.
2. Under **Add someone**, enter the address they sign in to Microsoft with. The client's report contacts are listed there
   too, to add with one click.
3. Copy the message under **Tell them how to sign in** and email it to them. Each person also has a **Sign-in link** with
   their address filled in.

Good to know:

- **Someone brand new may not be found yet.** Office Sentry looks them up in the client's directory as of the last
  collection. Guests in the client's directory can't be added.
- **Someone with a password account for this client** can use either way after you add them.
- **A change of name or address is fine.** Office Sentry knows people by Microsoft's own ID, so someone who takes over an
  old address doesn't take over the access.
- **They never become staff.** They can't be given a staff role or another company's reports, and roles their own admin
  assigns in Entra don't count here.
- **Their company's MFA applies**, not Office Sentry's own two-step sign-in, whatever `OFFICESENTRY_REQUIRE_MFA` says.

## Their administrator's approval

The first person to sign in may see *Need admin approval*. That's their company's rule about new apps, and their Microsoft
365 administrator can approve once for everyone.

Press **Copy approval link** on the client's **Client sign-in** page and send it to their Global Administrator, Cloud
Application Administrator or Application Administrator. It only lets Office Sentry learn who signed in: their name and
sign-in address.

The page notes the approval once somebody there has signed in. If they later remove the app, the page can't tell, so send
the same link again if people are asked for approval.

## When a client's tenant ID isn't known yet

If you added the client by domain, wait for the first collection. Until Office Sentry knows their tenant ID, nobody there
can sign in with Microsoft, and the page says so.

Two kinds of client can't use this:

- **Clients in another Microsoft cloud** than your sign-in app (GCC High, DoD or China) keep using passwords.
- **Your own tenant**, if you report on it. People there sign in as staff.

## Common errors

| What they see | What to do |
|---|---|
| *Your Microsoft account isn't set up to sign in here* | Add them on the client's Client sign-in page with the address they sign in to Microsoft with, and check the account is granted that client, isn't disabled, and the client isn't archived. Someone whose account in the client's tenant was deleted and made again is a new person to Microsoft: remove the old account here and add them again. |
| *Your organisation hasn't approved signing in to these reports yet* (AADSTS65001, 90094, 90095) | Send their Microsoft 365 administrator the approval link from the Client sign-in page. |
| *You didn't approve the sign-in on Microsoft's page* (AADSTS65004) | They declined Microsoft's consent prompt. They can sign in again and accept. |
| *Your organisation only lets people it has assigned use this sign-in* (AADSTS50105) | Their tenant requires assignment to the app: their administrator assigns them under *Enterprise applications → Office Sentry sign-in → Users and groups*. |
| *Your organisation's Conditional Access policies blocked this sign-in* (AADSTS53003) | A policy in the client's tenant applies to the sign-in app; their IT team can check it. |
| *The sign-in app only accepts accounts from the MSP's own tenant* (AADSTS50194) | Step 1 wasn't done in Entra. Run it from **Settings → Microsoft sign-in**. Meanwhile staff get a *Sign in with Microsoft as staff* link on the sign-in page. |

Every refused sign-in is in **Settings → Activity log**. Sign-ins from organisations with no account here are
counted per address, without their names.

## Turning it off

Press **Turn off client sign-in** under *Settings → Microsoft sign-in*. Client accounts go back to passwords, and anyone
without one can't sign in until you set one on their user page.

The sign-in app still accepts other organisations' accounts until you change that in Entra, but Office Sentry lets none
of them in.

**A client can also end it themselves.** Their administrator deletes the sign-in app under *Enterprise applications* in
their own Entra admin centre. It's called "Office Sentry sign-in" unless you named it something else. Their people can't
sign in with Microsoft until it's approved again with the same link. Anyone with a password here can still use it.

## Why their own tenant, not guests in yours

- **Nothing to clean up.** When a client disables someone, that person can't sign in here either.
- **No strangers in your directory.** Guests would need Conditional Access exceptions and reviews, and could be given
  access to your own Microsoft 365 by mistake.
- **Their security, not yours.** They use the account and MFA their company already manages.
