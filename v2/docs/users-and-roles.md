# Users, roles and sign-in

Who can sign in to Office Sentry, what they can open, and how signing in is protected. How the portal is built to keep
people out is in [SECURITY.md](../../SECURITY.md).

## Roles and clients

Everybody has a **role**, which says what they can open and do, and the **clients** they're given: every client, or the clients and
client groups you tick. Nothing opens until you give it. Add people under *Settings → Users*.

There are seven roles to start with: Administrator, Team leader, Second line, First line, Account manager, Auditor and Client
viewer. *Settings → Roles* changes what a role holds (not Administrator's), puts it back to its default, or adds one of your own,
with a preview of the menu it opens. Changing a role signs out everybody who has it.

- **One person:** *Customise* on their page gives or takes away single permissions, everywhere or at one client. Taking away always
  wins.
- **Letting somebody else manage users:** they give out only what they hold, only at clients they see, and can't change their
  own access or anyone's who holds more.
- **Client groups:** ticking a group on a person's page covers every client in it, including ones added later. Client accounts
  are never given clients through a group.
- There's always at least one Administrator.

A name or report somebody can't open shows as plain text, and a client they aren't given can't be found at all.

## Two-step sign-in

A 6-digit code from an authenticator app is asked of everybody on a new install, clients included. Accounts that sign in with
Microsoft and have no password rely on their organisation's MFA instead. Installs set up before October 2026 keep asking staff only,
until you change it: set `OFFICESENTRY_REQUIRE_MFA` to `all`, `staff` or `off`. *Settings → Users* shows how it's set.

Each person gets ten one-time recovery codes. If somebody loses their phone and their codes, an admin resets their two-step
sign-in from their page. A password an admin sets has to be changed at the next sign-in.

## Sign in with Microsoft

Your team can sign in with their own Microsoft account ([Staff sign-in](staff-sign-in.md)), and so can your clients' people, with
theirs ([Client sign-in](client-sign-in.md)). Both are off until an admin sets them up. Which clients somebody sees is always
granted in Office Sentry.

## Wrong passwords

Wrong passwords slow down the address they come from, and never lock the person out from somewhere else. Five wrong codes lock
that step for 15 minutes. An admin can clear both from the person's page. The limits are in
[Sign-in protection](../DEPLOY.md#sign-in-protection).

## Confirm it's you

Changes an intruder would want, such as accounts, roles, where emails go, app connections and updates, ask for your password and
code again, or for Microsoft sign-in, once every ten minutes. You press the button you were on again after it.

## Sessions

You're signed out after 2 hours without activity or 8 hours in total, and when your password, role or access changes. *My account*
shows where you're signed in and signs out other browsers.

## Activity log

*Settings → Activity log* has sign-ins and every change, with who, when and from which address. Administrators and Team leaders can
open it. It filters and downloads as CSV. How long it's kept is under [How long data is kept](../DEPLOY.md#how-long-data-is-kept).

## Downloads

Office Sentry asks you to confirm when you've downloaded files about more than 25 clients in an hour, and stops you after 300
files. That slows down somebody who gets into an account.

## Appearance

*My account* has light or dark, a colour for the menu and buttons, and a layout. **Compact** has the menu on the left and
smaller text. **Modern** has it across the top, with more room. Both show the same things in the same places. *Row height* makes
every list tighter or roomier. Client reports, PDFs and emails always keep your company's branding.
